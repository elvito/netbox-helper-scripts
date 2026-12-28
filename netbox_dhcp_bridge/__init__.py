from .settings import AUTOMATION_DEFAULTS, DEFAULTS
from .version import __version__

try:
    from netbox.plugins import PluginConfig
except ModuleNotFoundError as exc:
    # The sync package is usable and testable without NetBox.
    if exc.name not in ("netbox", "netbox.plugins"):
        raise
else:

    class DHCPBridgeConfig(PluginConfig):
        name = "netbox_dhcp_bridge"
        verbose_name = "DHCP Bridge"
        description = "Sync DHCP reservations from NetBox to DHCP servers"
        version = __version__
        author = "elvito"
        base_url = "dhcp-bridge"
        min_version = "4.7.0"
        default_settings = {**DEFAULTS, **AUTOMATION_DEFAULTS, "servers": {}}

        def ready(self):
            super().ready()
            from . import checks  # noqa: F401
            from .automation import set_up

            set_up()

    config = DHCPBridgeConfig
