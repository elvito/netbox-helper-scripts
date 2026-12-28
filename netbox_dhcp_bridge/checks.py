"""Report configuration mistakes without preventing NetBox from starting."""

from django.conf import settings
from django.core.checks import Warning, register

from .settings import parse_automation, parse_settings
from .sync.errors import BridgeError


@register()
def check_settings(app_configs, **kwargs):
    try:
        config = settings.PLUGINS_CONFIG.get("netbox_dhcp_bridge", {})
        parse_settings(config)
        parse_automation(config)
    except BridgeError as exc:
        return [Warning(f"DHCP Bridge: {exc}", id="netbox_dhcp_bridge.W001")]
    return []
