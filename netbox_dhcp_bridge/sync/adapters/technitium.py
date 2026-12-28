from __future__ import annotations

import builtins
import warnings
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import urlsplit

import requests
from urllib3.exceptions import InsecureRequestWarning

from ..errors import AdapterError, ConfigError, InvalidReservation
from ..reservation import Reservation


class TechnitiumAdapter:
    """Technitium DNS Server, using its HTTP API.

    Reading needs the DhcpServer "View" permission, writing needs "Modify".
    """

    def __init__(
        self,
        managed_marker: str,
        *,
        url: str,
        token: str,
        verify: bool | str = True,
        timeout: float = 10,
    ):
        parts = urlsplit(url if isinstance(url, str) else "")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ConfigError("'url' needs a scheme and a host name")
        if not isinstance(token, str) or not token:
            raise ConfigError("'token' must not be empty")
        self._marker = managed_marker
        self._url = url.rstrip("/")
        self._token = token
        self._verify = verify
        self._timeout = timeout

    def list(self, scope: str) -> builtins.list[Reservation]:
        return self._parse(self._get_scope(scope))

    def add(self, scope: str, reservation: Reservation) -> None:
        # Technitium only rejects a duplicate MAC address. It accepts an address
        # that is already reserved or outside the scope, so check both here.
        details = self._get_scope(scope)
        start = IPv4Address(details["startingAddress"])
        end = IPv4Address(details["endingAddress"])
        if not start <= reservation.ip <= end:
            raise AdapterError(f"{reservation} is outside the scope {start} - {end}")
        for entry in self._parse(details):
            if entry.ip == reservation.ip or entry.mac == reservation.mac:
                raise AdapterError(f"{reservation} collides with {entry}")

        params = {
            "name": scope,
            "hardwareAddress": _technitium_mac(reservation.mac),
            "ipAddress": str(reservation.ip),
            "comments": self._marker,
        }
        if reservation.hostname:
            params["hostName"] = reservation.hostname
        self._call("addReservedLease", params)

    def remove(self, scope: str, reservation: Reservation) -> None:
        # Technitium removes by MAC address alone. Make sure the entry is still
        # the expected one and was not edited by hand in the meantime.
        wanted = (reservation, reservation.managed)
        if wanted not in [(r, r.managed) for r in self.list(scope)]:
            raise AdapterError(f"{reservation} not found or changed on the server")
        self._call(
            "removeReservedLease",
            {"name": scope, "hardwareAddress": _technitium_mac(reservation.mac)},
        )

    def _get_scope(self, scope: str) -> dict[str, Any]:
        details = self._call("get", {"name": scope})
        if not {"startingAddress", "endingAddress"} <= details.keys():
            raise AdapterError(f"unexpected answer for scope {scope}")
        return details

    def _parse(self, details: dict[str, Any]) -> builtins.list[Reservation]:
        result = []
        # The list is missing, not empty, if there are no reservations.
        for lease in details.get("reservedLeases") or []:
            try:
                reservation = Reservation(
                    ip=lease["address"],
                    mac=lease["hardwareAddress"],
                    hostname=lease.get("hostName") or "",
                    managed=(lease.get("comments") or "").startswith(self._marker),
                )
            except (InvalidReservation, KeyError) as exc:
                raise AdapterError(f"unsupported reserved lease: {exc}") from exc
            result.append(reservation)
        return result

    def _post(self, url: str, **kwargs) -> requests.Response:
        with warnings.catch_warnings():
            if self._verify is False:
                # Chosen in the settings, no need to repeat it on every request.
                warnings.simplefilter("ignore", InsecureRequestWarning)
            return requests.post(
                url,
                verify=self._verify,
                timeout=self._timeout,
                # A redirect from HTTP to HTTPS would drop the header.
                allow_redirects=False,
                **kwargs,
            )

    def _call(self, action: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._post(
                f"{self._url}/api/dhcp/scopes/{action}",
                # The header is for version 15 and later, the field for older ones.
                headers={"Authorization": f"Bearer {self._token}"},
                data={**params, "token": self._token},
            )
        except (requests.RequestException, OSError) as exc:
            raise AdapterError(f"{action}: cannot reach {self._url}: {exc}") from exc
        if response.is_redirect:
            target = urlsplit(response.headers["Location"])
            raise AdapterError(
                f"{action}: server redirects to {target.scheme}://{target.netloc}, "
                "use that as 'url'"
            )
        try:
            body = response.json()
            status = body["status"]
        except (ValueError, KeyError, TypeError) as exc:
            raise AdapterError(
                f"{action}: unexpected answer, HTTP status {response.status_code}"
            ) from exc
        if status != "ok":
            raise AdapterError(f"{action}: {body.get('errorMessage') or status}")
        return body.get("response") or {}


def _technitium_mac(mac: str) -> str:
    return mac.replace(":", "-").upper()
