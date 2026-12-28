"""Run against a fake server, or a real one if TECHNITIUM_URL is set.

The real scope must cover 192.0.2.10 - 192.0.2.200 and must be a throwaway:
all its reservations are deleted. Also set TECHNITIUM_TOKEN and
TECHNITIUM_SCOPE. TECHNITIUM_VERIFY=0 accepts a self-signed certificate.
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Network
from urllib.parse import parse_qs

import pytest

from netbox_dhcp_bridge.sync.adapters.technitium import TechnitiumAdapter
from netbox_dhcp_bridge.sync.core import sync_scope
from netbox_dhcp_bridge.sync.errors import AdapterError, ConfigError
from netbox_dhcp_bridge.sync.reservation import Reservation

NET = IPv4Network("192.0.2.0/24")
MARKER = "Managed by test & more"


def res(ip, mac, name="", managed=True):
    return Reservation(f"192.0.2.{ip}", f"02:00:00:00:00:{mac:02x}", name, managed)


class FakeTechnitium(BaseHTTPRequestHandler):
    """Copies the observed behaviour of 15.6.2, including the missing checks."""

    leases = {}

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode()).items()}
        body = {"status": "ok", "response": {}}
        action = self.path.rsplit("/", 1)[1]
        mac = form.get("hardwareAddress")
        if self.headers["Authorization"] != "Bearer secret":
            body = {"status": "invalid-token", "errorMessage": "Invalid token"}
        elif form["name"] != "lan":
            body = {"status": "error", "errorMessage": "DHCP scope was not found"}
        elif action == "get":
            body["response"] = {
                "startingAddress": "192.0.2.10",
                "endingAddress": "192.0.2.200",
            }
            if self.leases:
                body["response"]["reservedLeases"] = [*self.leases.values()]
        elif action == "addReservedLease" and mac not in self.leases:
            self.leases[mac] = {
                "hostName": form.get("hostName"),
                "hardwareAddress": mac,
                "address": form["ipAddress"],
                "comments": form.get("comments"),
            }
        elif action == "removeReservedLease" and mac in self.leases:
            del self.leases[mac]
        else:
            body = {"status": "error", "errorMessage": "rejected"}
        self.reply(200, body)

    def reply(self, status, body, **headers):
        data = json.dumps(body).encode()
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def serve(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def options(monkeypatch):
    if url := os.environ.get("TECHNITIUM_URL"):
        verify = os.environ.get("TECHNITIUM_VERIFY") != "0"
        yield {"url": url, "token": os.environ["TECHNITIUM_TOKEN"], "verify": verify}
        return
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    FakeTechnitium.leases = {}
    server, url = serve(FakeTechnitium)
    yield {"url": url, "token": "secret"}
    server.shutdown()
    server.server_close()


@pytest.fixture
def scope(options):
    name = os.environ.get("TECHNITIUM_SCOPE", "lan")
    cleaner = TechnitiumAdapter("", **options)
    for r in cleaner.list(name):
        cleaner.remove(name, r)
    return name


@pytest.fixture
def adapter(options, scope):
    return TechnitiumAdapter(MARKER, **options)


def test_round_trip(adapter, scope):
    assert adapter.list(scope) == []
    adapter.add(scope, res(11, 0xAB, "host1"))
    adapter.add(scope, res(12, 2))
    found = adapter.list(scope)
    assert set(found) == {res(11, 0xAB, "host1"), res(12, 2)}
    assert all(r.managed for r in found)
    adapter.remove(scope, res(12, 2))
    assert adapter.list(scope) == [res(11, 0xAB, "host1")]


@pytest.mark.parametrize("bad", [res(11, 2), res(12, 1), res(9, 3), res(201, 3)])
def test_add_rejects_what_technitium_accepts(adapter, scope, bad):
    adapter.add(scope, res(11, 1))
    with pytest.raises(AdapterError):
        adapter.add(scope, bad)
    assert adapter.list(scope) == [res(11, 1)]


def test_foreign_or_edited_entries_are_not_removed(adapter, scope, options):
    TechnitiumAdapter("made by hand", **options).add(scope, res(11, 1))
    assert not adapter.list(scope)[0].managed
    with pytest.raises(AdapterError):
        adapter.remove(scope, res(11, 1))
    adapter.add(scope, res(12, 2, "new"))
    with pytest.raises(AdapterError):
        adapter.remove(scope, res(12, 2, "old"))
    assert len(adapter.list(scope)) == 2


def test_full_sync(adapter, scope, options):
    TechnitiumAdapter("made by hand", **options).add(scope, res(50, 50, "manual"))

    def run(*desired):
        return sync_scope(adapter, scope, NET, desired, dry_run=False)

    assert run(res(11, 1, "a"), res(12, 2, "b"), res(13, 3)).ok
    # Swap two addresses, rename nothing, delete one, add one.
    assert run(res(12, 1, "a"), res(11, 2, "b"), res(14, 4)).ok
    expected = {res(12, 1, "a"), res(11, 2, "b"), res(14, 4), res(50, 50, "manual")}
    assert set(adapter.list(scope)) == expected
    assert run(res(12, 1, "a"), res(11, 2, "b"), res(14, 4)).plan.changes == []

    # An address outside the scope range fails, and the old one is restored.
    assert run(res(9, 1, "a"), res(11, 2, "b"), res(14, 4)).errors
    assert set(adapter.list(scope)) == expected


def test_server_errors(adapter, scope, options):
    with pytest.raises(AdapterError, match="(?i)not found"):
        adapter.list("no-such-scope")
    wrong = TechnitiumAdapter(MARKER, **{**options, "token": "wrong-token"})
    with pytest.raises(AdapterError, match="(?i)invalid token") as caught:
        wrong.list(scope)
    assert "wrong-token" not in str(caught.value)


def test_redirect_and_garbage(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")

    class Redirect(FakeTechnitium):
        def do_POST(self):
            self.reply(307, {}, Location="https://dhcp1.example.com:53443/api")

    class Garbage(FakeTechnitium):
        def do_POST(self):
            self.reply(502, "bad gateway")

    for handler, text in ((Redirect, "dhcp1.example.com:53443"), (Garbage, "502")):
        server, url = serve(handler)
        with pytest.raises(AdapterError, match=text):
            TechnitiumAdapter(MARKER, url=url, token="x").list("lan")
        server.shutdown()
        server.server_close()
        with pytest.raises(AdapterError, match="cannot reach"):
            TechnitiumAdapter(MARKER, url=url, token="x", timeout=2).list("lan")


@pytest.mark.parametrize(
    "bad", [{"url": "dhcp1:53443", "token": "x"}, {"url": "https://h", "token": ""}]
)
def test_invalid_options(bad):
    with pytest.raises(ConfigError):
        TechnitiumAdapter(MARKER, **bad)
