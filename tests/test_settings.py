import pytest

from netbox_dhcp_bridge.settings import Automation, parse_automation, parse_settings
from netbox_dhcp_bridge.sync.errors import ConfigError


def server(**kwargs):
    base = {"type": "memory", "scopes": {"192.0.2.0/24": "lan"}}
    return {"servers": {"dhcp1": {**base, **kwargs}}}


def test_defaults_and_override():
    raw = {"max_deletes": 9, **server(dry_run=False)}
    parsed = parse_settings(raw)["dhcp1"]
    assert parsed.max_deletes == 9 and parsed.dry_run is False
    assert parse_settings(server())["dhcp1"].dry_run is True


def test_secrets_from_env_and_file(monkeypatch, tmp_path):
    (tmp_path / "token").write_text("from-file\n")
    monkeypatch.setenv("BRIDGE_TOKEN", "from-env")
    options = {
        "a": {"env": "BRIDGE_TOKEN"},
        "b": {"file": str(tmp_path / "token")},
        "c": "plain-value",
    }
    parsed = parse_settings(server(options=options))["dhcp1"]
    assert list(parsed.resolved_options().values()) == [
        "from-env",
        "from-file",
        "plain-value",
    ]
    assert "plain-value" not in repr(parsed)


def test_missing_secret(monkeypatch):
    monkeypatch.delenv("BRIDGE_TOKEN", raising=False)
    parsed = parse_settings(server(options={"token": {"env": "BRIDGE_TOKEN"}}))
    with pytest.raises(ConfigError):
        parsed["dhcp1"].resolved_options()


@pytest.mark.parametrize(
    "raw",
    [
        {"max_delets": 1},
        {"servers": []},
        server(type=""),
        server(scopes={}),
        server(scopes={"192.0.2.1/24": "lan"}),
        server(max_deletes=-1),
        server(dry_run="no"),
        server(managed_marker=""),
    ],
)
def test_mistakes_are_rejected(raw):
    with pytest.raises(ConfigError):
        parse_settings(raw)


def test_automation():
    assert parse_automation({}) == Automation(0, False)
    assert parse_automation({"interval": 30, "sync_on_change": True}) == Automation(
        30, True
    )
    for bad in (
        {"interval": -1},
        {"interval": True},
        {"sync_on_change": 1},
        {"notify": "https://example.com"},
        {"notify": {"headers": {}}},
        {"notify": {"url": "https://example.com", "typo": 1}},
    ):
        with pytest.raises(ConfigError):
            parse_automation(bad)
