# Add this to NetBox's configuration.py and replace every value.
# All addresses and names are placeholders.

PLUGINS = [
    "netbox_dhcp",
    "netbox_dhcp_bridge",
]

PLUGINS_CONFIG = {
    "netbox_dhcp_bridge": {
        # Defaults for all servers. Each can be overridden per server.
        "dry_run": True,
        "max_deletes": 5,
        "allow_empty": False,
        "managed_marker": "Managed by NetBox DHCP Bridge",
        # Automatic sync, needs the netbox-rq service. Off by default.
        "interval": 0,  # minutes, e.g. 30
        "sync_on_change": False,
        # Tell a web service such as Gotify when an automatic sync fails
        # "notify": {
        #     "url": "https://gotify.example.com/message",
        #     "headers": {"X-Gotify-Key": {"file": "/etc/netbox/secrets/gotify"}},
        # },
        "servers": {
            # Name of the DHCP server object in NetBox
            "dhcp1": {
                "type": "technitium",
                "scopes": {
                    # Prefix in NetBox -> scope name on the DHCP server
                    "192.0.2.0/24": "lan",
                },
                "options": {
                    # Passed to the adapter
                    "url": "https://dhcp1.example.com:53443",
                    # Read secrets from a file or an environment variable
                    "token": {"file": "/etc/netbox/secrets/dhcp1-token"},
                    # "token": {"env": "DHCP1_TOKEN"},
                    # Self-signed certificate: path to the certificate, or
                    # False to accept any (not recommended)
                    # "verify": "/etc/netbox/dhcp1.pem",
                },
            },
        },
    },
}
