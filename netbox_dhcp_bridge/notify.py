"""Send a message to a web service. The format suits Gotify."""

import requests

from .settings import Notify
from .sync.errors import BridgeError


class NotifyError(BridgeError):
    pass


def send(target: Notify, title: str, message: str, priority: int = 5) -> None:
    url, headers = target.resolved()
    try:
        response = requests.post(
            url,
            json={"title": title, "message": message, "priority": priority},
            headers=headers,
            verify=target.verify,
            timeout=10,
        )
    except (requests.RequestException, OSError, ValueError) as exc:
        # The URL can contain a token, so do not repeat it.
        raise NotifyError(type(exc).__name__) from None
    if not response.ok:
        raise NotifyError(f"HTTP status {response.status_code}")
