"""Adapter lookup by the 'type' given in the settings."""

from importlib.metadata import entry_points
from typing import Any

from ..errors import ConfigError
from .base import DhcpAdapter

GROUP = "netbox_dhcp_bridge.adapters"


def create_adapter(
    type_: str, options: dict[str, Any], managed_marker: str
) -> DhcpAdapter:
    found = {ep.name: ep for ep in entry_points(group=GROUP)}
    if type_ not in found:
        known = ", ".join(sorted(found)) or "none"
        raise ConfigError(f"unknown server type '{type_}', available: {known}")
    try:
        return found[type_].load()(managed_marker=managed_marker, **options)
    except TypeError as exc:
        raise ConfigError(f"invalid options for type '{type_}': {exc}") from exc
