from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from netbox_dhcp_bridge.settings import parse_settings
from netbox_dhcp_bridge.sync.adapters import create_adapter
from netbox_dhcp_bridge.sync.errors import BridgeError


class Command(BaseCommand):
    help = "Read the reservations from all configured DHCP servers. Changes nothing."

    def handle(self, *args, **options):
        try:
            servers = parse_settings(settings.PLUGINS_CONFIG["netbox_dhcp_bridge"])
        except BridgeError as exc:
            raise CommandError(str(exc)) from exc
        if not servers:
            raise CommandError("no servers configured")

        failed = False
        for server in servers.values():
            for network, scope in server.scopes.items():
                label = f"{server.name} / {scope} ({network})"
                try:
                    adapter = create_adapter(
                        server.type, server.resolved_options(), server.managed_marker
                    )
                    found = adapter.list(scope)
                except BridgeError as exc:
                    self.stderr.write(self.style.ERROR(f"{label}: {exc}"))
                    failed = True
                    continue
                managed = sum(r.managed for r in found)
                self.stdout.write(
                    f"{label}: {len(found)} reservations, {managed} managed"
                )
                if options["verbosity"] > 1:
                    for r in sorted(found, key=lambda r: r.ip):
                        self.stdout.write(f"  {'*' if r.managed else ' '} {r}")
        if failed:
            raise CommandError("not all scopes could be read")
