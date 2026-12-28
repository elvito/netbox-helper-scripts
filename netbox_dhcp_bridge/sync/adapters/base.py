from __future__ import annotations

import builtins
from typing import Protocol

from ..reservation import Reservation


class DhcpAdapter(Protocol):
    """Everything the engine needs to know about a DHCP server.

    Adapters are created with managed_marker and the options from the settings.
    They convert formats, set Reservation.managed when reading, store the marker
    when writing, and raise AdapterError on failure. Comparing, safety limits
    and rollback are handled by the engine.
    """

    def list(self, scope: str) -> builtins.list[Reservation]:
        """Return all reservations in the scope, managed or not."""

    def add(self, scope: str, reservation: Reservation) -> None:
        """Add a reservation. Must fail if the address or MAC is taken."""

    def remove(self, scope: str, reservation: Reservation) -> None:
        """Remove a reservation. Must fail if it differs from the server's entry,
        including managed, because it was changed since it was read."""
