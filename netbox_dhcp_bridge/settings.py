"""Parse and validate the plugin settings. Independent of NetBox and Django."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Network
from pathlib import Path
from typing import Any

from .sync.errors import ConfigError

DEFAULTS = {
    "dry_run": True,
    "max_deletes": 5,
    "allow_empty": False,
    "managed_marker": "Managed by NetBox DHCP Bridge",
}
AUTOMATION_DEFAULTS = {
    "interval": 0,
    "sync_on_change": False,
    "notify": None,
}


@dataclass(frozen=True)
class Notify:
    url: Any = field(repr=False)
    headers: Mapping[str, Any] = field(repr=False, default_factory=dict)
    verify: bool | str = True

    def resolved(self) -> tuple[str, dict[str, str]]:
        """Return URL and headers with {"env": ...} and {"file": ...} looked up."""
        headers = {k: _resolve(f"notify.{k}", v) for k, v in self.headers.items()}
        return _resolve("notify.url", self.url), headers


@dataclass(frozen=True)
class Automation:
    interval: int = 0
    sync_on_change: bool = False
    notify: Notify | None = None


@dataclass(frozen=True)
class ServerSettings:
    name: str
    type: str
    scopes: dict[IPv4Network, str]
    dry_run: bool
    max_deletes: int
    allow_empty: bool
    managed_marker: str
    # May contain references to secrets, so keep it out of logs.
    options: dict[str, Any] = field(repr=False, default_factory=dict)

    def resolved_options(self) -> dict[str, Any]:
        """Return the options with {"env": ...} and {"file": ...} looked up."""
        return {k: _resolve(f"{self.name}.{k}", v) for k, v in self.options.items()}


def parse_settings(raw: Mapping[str, Any]) -> dict[str, ServerSettings]:
    _reject_unknown("settings", raw, {*DEFAULTS, *AUTOMATION_DEFAULTS, "servers"})
    defaults = {**DEFAULTS, **{k: raw[k] for k in DEFAULTS if k in raw}}
    servers = raw.get("servers", {})
    if not isinstance(servers, Mapping):
        raise ConfigError("'servers' must be a dictionary")
    return {name: _parse_server(name, s, defaults) for name, s in servers.items()}


def parse_automation(raw: Mapping[str, Any]) -> Automation:
    values = {
        **AUTOMATION_DEFAULTS,
        **{k: raw[k] for k in AUTOMATION_DEFAULTS if k in raw},
    }
    interval = values["interval"]
    if isinstance(interval, bool) or not isinstance(interval, int) or interval < 0:
        raise ConfigError("'interval' must be a number of minutes, or 0 for off")
    if not isinstance(values["sync_on_change"], bool):
        raise ConfigError("'sync_on_change' must be True or False")
    values["notify"] = _parse_notify(values["notify"])
    return Automation(**values)


def _parse_notify(raw: Any) -> Notify | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ConfigError("'notify' must be a dictionary")
    _reject_unknown("notify", raw, {"url", "headers", "verify"})
    if not raw.get("url"):
        raise ConfigError("notify: 'url' is required")
    if not isinstance(raw.get("headers", {}), Mapping):
        raise ConfigError("notify: 'headers' must be a dictionary")
    return Notify(**raw)


def _parse_server(name: str, raw: Any, defaults: dict) -> ServerSettings:
    if not isinstance(raw, Mapping):
        raise ConfigError(f"server '{name}' must be a dictionary")
    _reject_unknown(f"server '{name}'", raw, {*DEFAULTS, "type", "scopes", "options"})
    if not isinstance(raw.get("type"), str) or not raw["type"]:
        raise ConfigError(f"server '{name}': 'type' is required")

    values = {**defaults, **{k: raw[k] for k in DEFAULTS if k in raw}}
    for key in ("dry_run", "allow_empty"):
        if not isinstance(values[key], bool):
            raise ConfigError(f"server '{name}': '{key}' must be True or False")
    limit = values["max_deletes"]
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ConfigError(f"server '{name}': 'max_deletes' must be 0 or greater")
    if not isinstance(values["managed_marker"], str) or not values["managed_marker"]:
        raise ConfigError(f"server '{name}': 'managed_marker' must not be empty")

    options = raw.get("options", {})
    if not isinstance(options, Mapping):
        raise ConfigError(f"server '{name}': 'options' must be a dictionary")
    return ServerSettings(
        name=name,
        type=raw["type"],
        scopes=_parse_scopes(name, raw.get("scopes")),
        options=dict(options),
        **values,
    )


def _parse_scopes(name: str, raw: Any) -> dict[IPv4Network, str]:
    if not isinstance(raw, Mapping) or not raw:
        raise ConfigError(f"server '{name}': at least one scope is required")
    scopes: dict[IPv4Network, str] = {}
    for prefix, scope in raw.items():
        try:
            network = IPv4Network(prefix)
        except ValueError as exc:
            raise ConfigError(f"server '{name}': invalid prefix: {exc}") from exc
        if not isinstance(scope, str) or not scope:
            raise ConfigError(f"server '{name}': scope for {prefix} needs a name")
        scopes[network] = scope
    if len(set(scopes.values())) != len(scopes):
        raise ConfigError(f"server '{name}': a scope is mapped more than once")
    return scopes


def _reject_unknown(where: str, raw: Mapping, known: set[str]) -> None:
    if unknown := sorted(set(raw) - known):
        raise ConfigError(f"{where}: unknown setting(s): {', '.join(unknown)}")


def _resolve(where: str, value: Any) -> Any:
    if not isinstance(value, Mapping):
        return value
    if set(value) == {"env"}:
        if not (secret := os.environ.get(value["env"])):
            raise ConfigError(f"{where}: environment variable {value['env']} not set")
        return secret
    if set(value) == {"file"}:
        try:
            secret = Path(value["file"]).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"{where}: cannot read {value['file']}") from exc
        if not secret:
            raise ConfigError(f"{where}: {value['file']} is empty")
        return secret
    return value
