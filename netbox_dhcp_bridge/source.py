"""Read the wanted reservations from netbox-plugin-dhcp."""

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network

from django.db.models import Q
from netbox_dhcp.choices import DHCPServerStatusChoices
from netbox_dhcp.models import DHCPServer, HostReservation

from .settings import ServerSettings
from .sync.errors import ConfigError, InvalidReservation
from .sync.reservation import Reservation, normalize_mac


@dataclass
class ScopeSource:
    reservations: list[Reservation] = field(default_factory=list)
    # Addresses and MACs of incomplete reservations. Deleting their entries on
    # the DHCP server would turn a gap in NetBox into an outage.
    keep: set[IPv4Address | str] = field(default_factory=set)


@dataclass
class Source:
    scopes: dict[IPv4Network, ScopeSource]
    problems: list[str] = field(default_factory=list)


def load_reservations(settings: ServerSettings) -> Source:
    server = DHCPServer.objects.filter(name=settings.name).first()
    if server is None:
        names = ", ".join(DHCPServer.objects.values_list("name", flat=True)) or "none"
        raise ConfigError(
            f"no DHCP server named '{settings.name}' in NetBox, available: {names}"
        )
    if server.status != DHCPServerStatusChoices.STATUS_ACTIVE:
        raise ConfigError(f"DHCP server '{settings.name}' is not active in NetBox")

    source = Source({network: ScopeSource() for network in settings.scopes})
    entries = (
        HostReservation.objects.filter(
            Q(dhcp_server=server)
            | Q(subnet__dhcp_server=server)
            | Q(subnet__shared_network__dhcp_server=server)
        )
        .select_related("hw_address", "ipv4_address", "subnet__prefix")
        .order_by("name")
    )
    for entry in entries:
        _add(source, entry)
    return source


def _add(source: Source, entry: HostReservation) -> None:
    ip = entry.ipv4_address and IPv4Address(str(entry.ipv4_address.address.ip))
    mac = entry.hw_address and str(entry.hw_address.mac_address)

    if entry.subnet:
        prefix = entry.subnet.prefix.prefix
        if prefix.version != 4:
            return
        # An address outside its subnet is reported by the engine.
        networks = [n for n in source.scopes if n == IPv4Network(str(prefix))]
    elif ip:
        networks = [n for n in source.scopes if ip in n]
        networks = sorted(networks, key=lambda n: n.prefixlen)[-1:]
    else:
        # Belongs to the server as a whole, so the scope is unknown.
        networks = list(source.scopes) if mac else []

    if ip and mac and networks:
        try:
            reservation = Reservation(ip, mac, entry.hostname or "")
        except InvalidReservation as exc:
            raise InvalidReservation(f"host reservation '{entry}': {exc}") from exc
        source.scopes[networks[0]].reservations.append(reservation)
    elif ip and mac:
        source.problems.append(f"'{entry}' ({ip}) is in no configured scope")
    else:
        missing = "hardware address" if ip else "IPv4 address"
        if not ip and not mac:
            missing = "IPv4 and hardware address"
        source.problems.append(f"'{entry}' has no {missing}, skipped")
        for network in networks:
            keep = source.scopes[network].keep
            if ip:
                keep.add(ip)
            if mac:
                keep.add(normalize_mac(mac))
