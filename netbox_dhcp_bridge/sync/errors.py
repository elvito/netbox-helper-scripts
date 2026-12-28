class BridgeError(Exception):
    """Base class for all errors raised by the bridge."""


class ConfigError(BridgeError):
    """The plugin settings are invalid."""


class InvalidReservation(BridgeError):
    """The source data is invalid, so nothing was changed."""


class SafetyStop(BridgeError):
    """The planned changes look wrong, so nothing was changed."""


class AdapterError(BridgeError):
    """A DHCP server rejected a request or could not be reached."""
