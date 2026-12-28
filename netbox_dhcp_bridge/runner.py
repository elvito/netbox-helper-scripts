"""Sync all scopes of one DHCP server. Used by the command and the jobs."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from django.db import connection

from .settings import ServerSettings
from .source import load_reservations
from .sync.adapters import create_adapter
from .sync.core import Result, sync_scope
from .sync.errors import BridgeError

# Arbitrary, but must never change: identifies the lock in PostgreSQL.
LOCK_ID = 7_301_884_512


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    scopes: dict[str, Result | BridgeError] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems and all(
            isinstance(r, Result) and r.ok for r in self.scopes.values()
        )

    def lines(self, verbose: bool = False) -> Iterator[tuple[int, str]]:
        """Describe the outcome as pairs of log level and text."""
        for problem in self.problems:
            yield logging.WARNING, problem
        for scope, result in self.scopes.items():
            if isinstance(result, BridgeError):
                yield logging.ERROR, str(result)
            else:
                yield from _describe(scope, result, verbose)


def sync_server(
    settings: ServerSettings, *, apply: bool = False, adopt: bool = False
) -> Report:
    """Sync scope by scope. A failing scope does not stop the others.

    Nothing is written unless apply is set and the settings turn off dry_run.
    """
    adapter = create_adapter(
        settings.type, settings.resolved_options(), settings.managed_marker
    )
    with _lock():
        source = load_reservations(settings)
        report = Report(problems=source.problems)
        for network, scope in settings.scopes.items():
            wanted = source.scopes[network]
            try:
                report.scopes[scope] = sync_scope(
                    adapter,
                    scope,
                    network,
                    wanted.reservations,
                    dry_run=settings.dry_run or not apply,
                    max_deletes=settings.max_deletes,
                    allow_empty=settings.allow_empty,
                    adopt=adopt,
                    keep=wanted.keep,
                )
            except BridgeError as exc:
                report.scopes[scope] = exc
    return report


@contextmanager
def _lock():
    """Wait for a running sync, so two never work on a server at once."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [LOCK_ID])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK_ID])


def _describe(scope: str, result: Result, verbose: bool) -> Iterator[tuple[int, str]]:
    plan = result.plan
    mode = "dry run, nothing changed" if result.dry_run else "applied"
    yield logging.INFO, f"{scope} ({mode})"
    for change in plan.changes:
        done = result.dry_run or change in result.applied
        yield logging.INFO, f"  {change}" + ("" if done else " [failed]")
    for want, blocker in plan.conflicts:
        yield logging.WARNING, f"  conflict {want}, unmanaged entry: {blocker}"
    for error in result.errors:
        yield logging.ERROR, f"  error {error}"
    for title, entries in (
        ("adoptable with --adopt", plan.adoptable),
        ("only on the DHCP server, not touched", plan.foreign),
        ("kept, NetBox data incomplete", plan.kept),
    ):
        if entries:
            yield logging.INFO, f"  {len(entries)} {title}"
            if verbose:
                for entry in sorted(entries, key=lambda r: r.ip):
                    yield logging.INFO, f"    {entry}"
    yield (
        logging.INFO,
        f"  {len(plan.changes)} changes, {plan.unchanged} already in sync",
    )
