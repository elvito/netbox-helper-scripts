import re
from dataclasses import dataclass, field
from ipaddress import IPv4Address

from .errors import InvalidReservation


def normalize_mac(mac: str) -> str:
    digits = re.sub(r"[:.\-]", "", mac or "").lower()
    if not re.fullmatch(r"[0-9a-f]{12}", digits):
        raise InvalidReservation(f"invalid MAC address: {mac}")
    return ":".join(re.findall("..", digits))


@dataclass(frozen=True)
class Reservation:
    """A DHCPv4 reservation in a vendor-neutral form."""

    ip: IPv4Address
    mac: str
    hostname: str = ""
    # Whether the entry on the server belongs to the bridge. Set by adapters.
    managed: bool = field(default=True, compare=False)

    def __post_init__(self):
        try:
            object.__setattr__(self, "ip", IPv4Address(self.ip))
        except ValueError as exc:
            raise InvalidReservation(f"invalid IPv4 address: {self.ip}") from exc
        try:
            object.__setattr__(self, "mac", normalize_mac(self.mac))
        except InvalidReservation as exc:
            raise InvalidReservation(f"{self.ip}: {exc}") from exc
        name = (self.hostname or "").strip().rstrip(".").lower()
        object.__setattr__(self, "hostname", name)

    def __str__(self):
        return f"{self.ip} {self.mac} {self.hostname or '-'}"
