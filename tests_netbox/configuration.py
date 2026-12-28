"""NetBox configuration for the automated tests only."""

ALLOWED_HOSTS = ["*"]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "netbox",
        "USER": "netbox",
        "PASSWORD": "netbox",
        "HOST": "localhost",
    }
}
REDIS = {
    "tasks": {"HOST": "localhost", "PORT": 6379, "DATABASE": 0, "SSL": False},
    "caching": {"HOST": "localhost", "PORT": 6379, "DATABASE": 1, "SSL": False},
}
SECRET_KEY = "only-for-tests-" * 4
API_TOKEN_PEPPERS = {1: "only-for-tests-" * 4}
PLUGINS = ["netbox_dhcp", "netbox_dhcp_bridge"]
