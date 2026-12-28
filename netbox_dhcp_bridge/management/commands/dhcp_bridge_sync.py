import logging
from dataclasses import replace

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from netbox_dhcp_bridge.runner import sync_server
from netbox_dhcp_bridge.settings import parse_settings
from netbox_dhcp_bridge.sync.errors import BridgeError


class Command(BaseCommand):
    help = "Sync host reservations to the DHCP servers. Only shows changes by default."

    def add_arguments(self, parser):
        parser.add_argument("--server", help="only this server")
        parser.add_argument("--apply", action="store_true", help="write the changes")
        parser.add_argument(
            "--adopt",
            action="store_true",
            help="take over unmanaged entries that match NetBox exactly",
        )
        parser.add_argument(
            "--max-deletes",
            type=int,
            metavar="N",
            help="allow N deletions per scope in this run",
        )

    def handle(self, *args, **options):
        try:
            servers = parse_settings(settings.PLUGINS_CONFIG["netbox_dhcp_bridge"])
        except BridgeError as exc:
            raise CommandError(str(exc)) from exc
        if name := options["server"]:
            if name not in servers:
                raise CommandError(f"no server '{name}' in the settings")
            servers = {name: servers[name]}
        if not servers:
            raise CommandError("no servers configured")
        if options["apply"] and (
            locked := [s.name for s in servers.values() if s.dry_run]
        ):
            raise CommandError(
                f"dry_run is on in the settings for: {', '.join(locked)}. "
                "Nothing was changed."
            )

        results = [self._sync(server, options) for server in servers.values()]
        if not all(results):
            raise CommandError("finished with problems, see above")

    def _sync(self, server, options) -> bool:
        if options["max_deletes"] is not None:
            server = replace(server, max_deletes=options["max_deletes"])
        try:
            report = sync_server(server, apply=options["apply"], adopt=options["adopt"])
        except BridgeError as exc:
            self.stderr.write(self.style.ERROR(f"{server.name}: {exc}"))
            return False
        self.stdout.write(f"{server.name}:")
        for level, text in report.lines(verbose=options["verbosity"] > 1):
            if level >= logging.ERROR:
                self.stderr.write(self.style.ERROR(text))
            elif level >= logging.WARNING:
                self.stderr.write(self.style.WARNING(text))
            else:
                self.stdout.write(text)
        return report.ok
