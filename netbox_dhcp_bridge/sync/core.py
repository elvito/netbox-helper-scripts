"""Compare the reservations in NetBox with a DHCP server and apply changes."""

from collections.abc import Container, Iterable
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address, IPv4Network

from .adapters.base import DhcpAdapter
from .errors import AdapterError, InvalidReservation, SafetyStop
from .reservation import Reservation


@dataclass(frozen=True)
class Change:
    """Create (old is None), delete (new is None) or update."""

    old: Reservation | None
    new: Reservation | None

    def __str__(self):
        if self.old is None:
            return f"create {self.new}"
        if self.new is None:
            return f"delete {self.old}"
        if self.old == self.new:
            return f"adopt {self.new}"
        return f"update {self.old} -> {self.new}"


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    # Wanted, but blocked by an entry the bridge does not manage.
    conflicts: list[tuple[Reservation, Reservation]] = field(default_factory=list)
    # Unmanaged entries that match NetBox exactly. They need adopt=True.
    adoptable: list[Reservation] = field(default_factory=list)
    # Unmanaged entries unknown to NetBox. Never touched.
    foreign: list[Reservation] = field(default_factory=list)
    # Managed entries kept because their NetBox data is incomplete.
    kept: list[Reservation] = field(default_factory=list)
    managed: int = 0
    unchanged: int = 0

    @property
    def deletes(self) -> int:
        return sum(change.new is None for change in self.changes)


@dataclass
class Result:
    plan: Plan
    dry_run: bool
    applied: list[Change] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.plan.conflicts


def build_plan(
    desired: Iterable[Reservation],
    actual: Iterable[Reservation],
    network: IPv4Network,
    *,
    adopt: bool = False,
    keep: Container[IPv4Address | str] = (),
) -> Plan:
    """Work out the changes. keep holds addresses and MACs not to delete."""
    desired, actual = list(desired), list(actual)
    _validate(desired, network)

    wanted = set(desired)
    foreign = [r for r in actual if not r.managed and r not in wanted]
    matching = {r for r in actual if not r.managed and r in wanted}
    foreign_by_mac = {r.mac: r for r in foreign}
    foreign_by_ip = {r.ip: r for r in foreign}
    # Lists, because a server may hold several entries for one MAC address.
    managed: dict[str, list[Reservation]] = {}
    for r in actual:
        if r.managed:
            managed.setdefault(r.mac, []).append(r)

    plan = Plan(managed=sum(map(len, managed.values())), foreign=foreign)
    for want in sorted(desired, key=lambda r: r.ip):
        blocker = foreign_by_mac.get(want.mac) or foreign_by_ip.get(want.ip)
        have = managed.pop(want.mac, [])
        if blocker:
            plan.conflicts.append((want, blocker))
            continue
        if want in matching:
            if adopt:
                plan.changes.append(Change(replace(want, managed=False), want))
            else:
                plan.adoptable.append(want)
        elif want in have:
            have.remove(want)
            plan.unchanged += 1
        else:
            plan.changes.append(Change(have.pop(0) if have else None, want))
        plan.changes += [Change(extra, None) for extra in have]
    for leftover in managed.values():
        for r in leftover:
            if r.ip in keep or r.mac in keep:
                plan.kept.append(r)
            else:
                plan.changes.append(Change(r, None))

    # A conflicting reservation keeps its old entry, whose address may be wanted
    # by another device. Such a change fails on its own and is rolled back.
    return plan


def sync_scope(
    adapter: DhcpAdapter,
    scope: str,
    network: IPv4Network,
    desired: Iterable[Reservation],
    *,
    dry_run: bool = True,
    max_deletes: int = 5,
    allow_empty: bool = False,
    adopt: bool = False,
    keep: Container[IPv4Address | str] = (),
) -> Result:
    """Bring one scope in line with the desired reservations.

    Raises InvalidReservation or SafetyStop before anything is changed.
    """
    desired = list(desired)
    plan = build_plan(desired, adapter.list(scope), network, adopt=adopt, keep=keep)

    if plan.managed and not desired and not allow_empty:
        raise SafetyStop(
            f"{scope}: NetBox returned no reservations, "
            f"but the server has {plan.managed} managed ones"
        )
    if plan.deletes > max_deletes:
        raise SafetyStop(
            f"{scope}: {plan.deletes} deletions planned, limit is {max_deletes}"
        )

    result = Result(plan=plan, dry_run=dry_run)
    if dry_run:
        return result

    for group in _group_by_ip(plan.changes):
        try:
            _apply_group(adapter, scope, group)
        except AdapterError as exc:
            result.errors.append(str(exc))
        else:
            result.applied += group

    if result.applied:
        _verify(adapter, scope, result)
    return result


def _validate(desired: list[Reservation], network: IPv4Network) -> None:
    macs: dict[str, Reservation] = {}
    ips: dict = {}
    for r in desired:
        if r.ip not in network:
            raise InvalidReservation(f"{r}: address is not in {network}")
        for seen, key in ((macs, r.mac), (ips, r.ip)):
            if key in seen:
                raise InvalidReservation(f"{key} is used twice: {seen[key]} and {r}")
            seen[key] = r


def _group_by_ip(changes: list[Change]) -> list[list[Change]]:
    """Group changes that share an address, e.g. two devices swapping theirs."""
    groups: list[tuple[set, list[Change]]] = []
    for change in changes:
        ips = {r.ip for r in (change.old, change.new) if r}
        members = [change]
        rest = []
        for other_ips, other in groups:
            if ips & other_ips:
                ips |= other_ips
                members = other + members
            else:
                rest.append((other_ips, other))
        groups = [*rest, (ips, members)]
    return [members for _, members in groups]


def _apply_group(adapter: DhcpAdapter, scope: str, group: list[Change]) -> None:
    """Remove all old entries, then add the new ones. Undo both on failure."""
    removed: list[Reservation] = []
    added: list[Reservation] = []
    try:
        for change in group:
            if change.old:
                # Recorded first: a failed call may still have taken effect.
                removed.append(change.old)
                adapter.remove(scope, change.old)
        for change in group:
            if change.new:
                added.append(change.new)
                adapter.add(scope, change.new)
    except Exception as exc:
        text = "; ".join(map(str, group))
        try:
            _roll_back(adapter, scope, removed, added)
        except Exception as undo:
            raise AdapterError(
                f"{text}: {exc}; ROLLBACK FAILED, check the server: {undo}"
            ) from exc
        raise AdapterError(f"{text}: {exc}; previous state restored") from exc


def _roll_back(adapter, scope, removed, added) -> None:
    present = {r for r in adapter.list(scope) if r.managed}
    for r in added:
        if r in present:
            adapter.remove(scope, r)
    # An adopted entry comes back as managed or not, its content is the same.
    present = set(adapter.list(scope))
    for r in removed:
        if r not in present:
            adapter.add(scope, r)
    present = set(adapter.list(scope))
    if missing := [str(r) for r in removed if r not in present]:
        raise AdapterError(f"missing: {', '.join(missing)}")


def _verify(adapter: DhcpAdapter, scope: str, result: Result) -> None:
    """Read the scope again. A server may accept a request without storing it."""
    try:
        present = {r for r in adapter.list(scope) if r.managed}
    except Exception as exc:
        result.errors.append(f"changes were sent but could not be verified: {exc}")
        return
    for change in result.applied:
        if change.new and change.new not in present:
            result.errors.append(f"not stored by the server: {change.new}")
        if change.old and change.old != change.new and change.old in present:
            result.errors.append(f"still on the server: {change.old}")
