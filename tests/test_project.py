"""Keep the package free of site-specific values and the engine NetBox-free."""

import re
from pathlib import Path

import pytest

from netbox_dhcp_bridge.sync.adapters import create_adapter
from netbox_dhcp_bridge.sync.errors import ConfigError

PACKAGE = Path(__file__).parent.parent / "netbox_dhcp_bridge"


def test_no_hardcoded_addresses():
    pattern = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|https?://")
    hits = [
        f"{path.name}:{number}: {line}"
        for path in PACKAGE.rglob("*.py")
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []


def test_engine_does_not_import_netbox_or_django():
    pattern = re.compile(r"^\s*(?:from|import)\s+(?:netbox|django)\b", re.M)
    for path in (PACKAGE / "sync").rglob("*.py"):
        assert not pattern.search(path.read_text()), path


def test_adapter_lookup():
    assert create_adapter("memory", {}, "marker").managed_marker == "marker"
    with pytest.raises(ConfigError):
        create_adapter("missing", {}, "marker")
    with pytest.raises(ConfigError):
        create_adapter("memory", {"typo": 1}, "marker")
