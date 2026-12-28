import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from netbox_dhcp_bridge.notify import NotifyError, send
from netbox_dhcp_bridge.settings import parse_automation


def target(url, **kwargs):
    return parse_automation({"notify": {"url": url, **kwargs}}).notify


def test_send(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.headers["X-Gotify-Key"], json.loads(body)))
            self.send_response(200 if self.headers["X-Gotify-Key"] == "key" else 401)
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("KEY", "key")
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/message"

    send(target(url, headers={"X-Gotify-Key": {"env": "KEY"}}), "t", "m", priority=8)
    assert seen == [("key", {"title": "t", "message": "m", "priority": 8})]
    with pytest.raises(NotifyError, match="401"):
        send(target(url, headers={"X-Gotify-Key": "wrong"}), "t", "m")
    server.shutdown()
    server.server_close()
    with pytest.raises(NotifyError) as caught:
        send(target(url + "?token=secret"), "t", "m")
    assert "secret" not in str(caught.value)
