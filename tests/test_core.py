from ipaddress import IPv4Network

import pytest

from netbox_dhcp_bridge.sync.adapters.memory import MemoryAdapter
from netbox_dhcp_bridge.sync.core import sync_scope
from netbox_dhcp_bridge.sync.errors import (
    AdapterError,
    InvalidReservation,
    SafetyStop,
)
from netbox_dhcp_bridge.sync.reservation import Reservation

NET = IPv4Network("192.0.2.0/24")  # RFC 5737 documentation range


def res(ip, mac, name="", managed=True):
    return Reservation(f"192.0.2.{ip}", f"02:00:00:00:00:{mac:02x}", name, managed)


def server(*entries, cls=MemoryAdapter):
    adapter = cls()
    adapter.scopes["lan"] = list(entries)
    return adapter


def run(adapter, *desired, **kwargs):
    kwargs.setdefault("dry_run", False)
    return sync_scope(adapter, "lan", NET, desired, **kwargs)


def test_dry_run_is_the_default_and_changes_nothing():
    adapter = server()
    result = sync_scope(adapter, "lan", NET, [res(1, 1)])
    assert result.dry_run and len(result.plan.changes) == 1
    assert adapter.list("lan") == []


def test_create_update_delete():
    adapter = server(res(1, 1, "old"), res(2, 2), res(3, 3))
    result = run(adapter, res(1, 1, "new"), res(2, 2), res(4, 4))
    assert result.ok and len(result.applied) == 3
    assert set(adapter.list("lan")) == {res(1, 1, "new"), res(2, 2), res(4, 4)}
    assert run(adapter, *adapter.list("lan")).plan.changes == []


def test_formatting_differences_are_not_changes():
    a = Reservation("192.0.2.1", "02-00-00-AA-BB-CC", "Host.")
    assert a == Reservation("192.0.2.1", "02:00:00:aa:bb:cc", "host")


def test_unmanaged_entries_are_never_touched():
    foreign = [res(1, 1, "mine", False), res(2, 2, "mine", False)]
    adapter = server(*foreign)
    result = run(adapter, res(1, 9), res(5, 2))
    assert len(result.plan.conflicts) == 2 and not result.ok
    assert adapter.list("lan") == foreign


def test_matching_entries_are_only_adopted_on_request():
    adapter = server(res(1, 1, "a", False), res(2, 2, "b", False), res(9, 9, "", False))
    desired = [res(1, 1, "a"), res(2, 2, "other"), res(3, 3)]
    result = run(adapter, *desired)
    assert result.plan.adoptable == [res(1, 1, "a")]
    assert [str(c).split()[0] for c in result.applied] == ["create"]
    assert len(result.plan.conflicts) == 1 and len(result.plan.foreign) == 2

    result = run(adapter, *desired, adopt=True)
    assert [str(c).split()[0] for c in result.applied] == ["adopt"]
    assert {r.ip.packed[3] for r in adapter.list("lan") if r.managed} == {1, 3}
    assert run(adapter, *desired).plan.unchanged == 2


def test_failed_adoption_keeps_the_entry():
    class FailsOnce(MemoryAdapter):
        fail = True

        def add(self, scope, reservation):
            if self.fail:
                self.fail = False
                raise AdapterError("rejected")
            super().add(scope, reservation)

    adapter = server(res(1, 1, "a", False), cls=FailsOnce)
    assert "restored" in run(adapter, res(1, 1, "a"), adopt=True).errors[0]
    assert adapter.list("lan") == [res(1, 1, "a")]


def test_failed_removal_during_adoption_leaves_the_entry_alone():
    class ReadOnly(MemoryAdapter):
        def remove(self, scope, reservation):
            raise AdapterError("access denied")

    adapter = server(res(1, 1, "a", False), cls=ReadOnly)
    assert "restored" in run(adapter, res(1, 1, "a"), adopt=True).errors[0]
    assert [r.managed for r in adapter.list("lan")] == [False]


def test_incomplete_source_data_does_not_delete():
    adapter = server(res(1, 1), res(2, 2), res(3, 3))
    keep = {res(1, 1).ip, res(2, 2).mac}
    result = run(adapter, res(4, 4), keep=keep)
    assert set(result.plan.kept) == {res(1, 1), res(2, 2)}
    assert set(adapter.list("lan")) == {res(1, 1), res(2, 2), res(4, 4)}


def test_address_swap_and_handover():
    adapter = server(res(1, 1), res(2, 2), res(3, 3))
    result = run(adapter, res(2, 1), res(1, 2), res(3, 4))
    assert result.ok
    assert set(adapter.list("lan")) == {res(2, 1), res(1, 2), res(3, 4)}


def test_empty_source_stops():
    adapter = server(res(1, 1))
    with pytest.raises(SafetyStop):
        run(adapter)
    assert adapter.list("lan") == [res(1, 1)]
    assert run(adapter, allow_empty=True).ok


def test_too_many_deletes_stop():
    adapter = server(*(res(i, i) for i in range(1, 6)))
    with pytest.raises(SafetyStop):
        run(adapter, res(1, 1), max_deletes=3)
    assert len(adapter.list("lan")) == 5


@pytest.mark.parametrize(
    "bad",
    [
        [res(1, 1), res(1, 2)],
        [res(1, 1), res(2, 1)],
        [Reservation("198.51.100.1", "02:00:00:00:00:01")],
    ],
)
def test_invalid_source_stops(bad):
    adapter = server(res(9, 9))
    with pytest.raises(InvalidReservation):
        run(adapter, *bad)
    assert adapter.list("lan") == [res(9, 9)]


class RejectsBad(MemoryAdapter):
    def add(self, scope, reservation):
        if reservation.hostname == "bad":
            raise AdapterError("rejected")
        super().add(scope, reservation)


def test_failed_update_is_rolled_back_and_others_continue():
    adapter = server(res(1, 1, "old"), res(2, 2), cls=RejectsBad)
    result = run(adapter, res(1, 1, "bad"), res(2, 2), res(3, 3))
    assert len(result.errors) == 1 and len(result.applied) == 1
    assert set(adapter.list("lan")) == {res(1, 1, "old"), res(2, 2), res(3, 3)}


def test_failed_swap_restores_both():
    adapter = server(res(1, 1), res(2, 2), cls=RejectsBad)
    assert run(adapter, res(2, 1), res(1, 2, "bad")).errors
    assert set(adapter.list("lan")) == {res(1, 1), res(2, 2)}


def test_lost_response_is_rolled_back():
    class Timeout(MemoryAdapter):
        fail = True

        def remove(self, scope, reservation):
            super().remove(scope, reservation)
            if self.fail:
                self.fail = False
                raise TimeoutError("no answer")

    adapter = server(res(1, 1, "old"), cls=Timeout)
    assert "restored" in run(adapter, res(1, 1, "new")).errors[0]
    assert adapter.list("lan") == [res(1, 1, "old")]


def test_silently_dropped_entry_is_reported():
    class Drops(MemoryAdapter):
        def add(self, scope, reservation):
            pass

    assert "not stored" in run(server(cls=Drops), res(1, 1)).errors[0]
