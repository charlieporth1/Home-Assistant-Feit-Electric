"""Tuya cloud access through the device sharing SDK. Everything here blocks."""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from typing import Any

import requests
from tuya_sharing import (
    LoginControl,
    Manager,
    SharingDeviceListener,
    SharingTokenListener,
)

from .const import (
    CONF_ENDPOINT,
    CONF_TERMINAL_ID,
    CONF_TOKEN_INFO,
    CONF_USER_CODE,
    LOGGER,
    TUYA_CLIENT_ID,
    TUYA_SCHEMA,
)
from .models import DeviceSpec, DpSpec

# The SDK logs expected failures as errors, and tokens at debug level
logging.getLogger("tuya_sharing").setLevel(logging.CRITICAL)


class CloudError(Exception):
    """The cloud could not be reached or refused a request."""


class CloudAuthError(CloudError):
    """The login is no longer valid."""


def _translate(err: Exception) -> CloudError:
    if "sign invalid" in str(err):
        return CloudAuthError("Login expired")
    return CloudError(str(err) or type(err).__name__)


def request_qr(user_code: str) -> str:
    """Return the QR login token for a user code from the app."""
    try:
        reply = LoginControl().qr_code(TUYA_CLIENT_ID, TUYA_SCHEMA, user_code)
    except (requests.RequestException, ValueError) as err:
        raise CloudError(str(err)) from err
    if not reply.get("success"):
        raise CloudAuthError(str(reply.get("msg", "Unknown error")))
    return reply["result"]["qrcode"]


def finish_login(qr_token: str, user_code: str) -> tuple[dict[str, Any], str, str]:
    """Return (account data, unique user id, user name) after the scan."""
    try:
        done, info = LoginControl().login_result(qr_token, TUYA_CLIENT_ID, user_code)
    except (requests.RequestException, ValueError) as err:
        raise CloudError(str(err)) from err
    if not done:
        raise CloudAuthError(str(info.get("msg", "Not scanned yet")))
    keys = ("t", "uid", "expire_time", "access_token", "refresh_token")
    account = {
        CONF_USER_CODE: user_code,
        CONF_TERMINAL_ID: info["terminal_id"],
        CONF_ENDPOINT: info["endpoint"],
        CONF_TOKEN_INFO: {key: info[key] for key in keys},
    }
    return account, info["uid"], info.get("username") or "Feit Electric"


def _values(raw: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _enum_map(raw: Any) -> dict[str, str]:
    """Normalise {"1": {"value": "low"}} or {"1": "low"} to {"1": "low"}."""
    result = {}
    for key, item in _values(raw).items():
        value = item.get("value") if isinstance(item, dict) else item
        if value is not None:
            result[str(key)] = str(value)
    return result


def build_spec(device: Any, relations: list[dict[str, Any]]) -> DeviceSpec:
    """Build the stored description of a device from SDK data."""
    by_code = {rel.get("statusCode"): rel for rel in relations}
    functions = getattr(device, "function", None) or {}
    statuses = getattr(device, "status_range", None) or {}
    dps = []
    for code in [*functions, *(c for c in statuses if c not in functions)]:
        source = functions.get(code) or statuses[code]
        relation = by_code.get(code, {})
        dp_id = relation.get("dpId")
        dps.append(
            DpSpec(
                code=code,
                type=source.type,
                dp=int(dp_id) if dp_id is not None else None,
                values=_values(source.values),
                writable=code in functions,
                enum_map=_enum_map(relation.get("enumMappingMap")),
            )
        )
    return DeviceSpec(
        id=device.id,
        name=device.name,
        local_key=getattr(device, "local_key", "") or "",
        category=getattr(device, "category", "") or "",
        product_id=getattr(device, "product_id", "") or "",
        product_name=getattr(device, "product_name", "") or "",
        sub=bool(getattr(device, "sub", False)),
        dps=dps,
    )


class Cloud(SharingDeviceListener, SharingTokenListener):
    """A logged-in account. Callbacks run in SDK threads."""

    def __init__(
        self,
        account: dict[str, Any],
        on_token: Callable[[dict[str, Any]], None] | None = None,
        on_status: Callable[[str, dict[str, Any], bool], None] | None = None,
    ) -> None:
        self._on_token = on_token
        self._on_status = on_status
        self.account = account
        self._manager = Manager(
            TUYA_CLIENT_ID,
            account[CONF_USER_CODE],
            account[CONF_TERMINAL_ID],
            account[CONF_ENDPOINT],
            account[CONF_TOKEN_INFO],
            self,
        )

    def fetch_specs(self) -> list[DeviceSpec]:
        """Return every device in the account with its key and DP map."""
        try:
            self._manager.update_device_cache()
        except Exception as err:
            raise _translate(err) from err
        return [
            build_spec(device, self._relations(device.id))
            for device in self._manager.device_map.values()
        ]

    def _relations(self, device_id: str) -> list[dict[str, Any]]:
        # The SDK drops the whole map if a single DP is cloud-only
        try:
            reply = self._manager.customer_api.get(
                f"/v1.0/m/life/devices/{device_id}/status"
            )
            return list(reply["result"]["dpStatusRelationDTOS"])
        except Exception as err:  # noqa: BLE001 - the device still works via cloud
            LOGGER.debug("No data point map for %s: %s", device_id, err)
            return []

    def start(self, device_ids: set[str]) -> None:
        """Load state and subscribe to pushed changes."""
        try:
            self._manager.update_device_cache()
            for device in self._manager.device_map.values():
                device.set_up = device.id in device_ids
            self._manager.add_device_listener(self)
            self._manager.refresh_mq()
        except Exception as err:
            self.stop()
            raise _translate(err) from err
        for device_id in device_ids:
            if device := self._manager.device_map.get(device_id):
                self.update_device(device)

    def stop(self) -> None:
        self._manager.device_listeners.discard(self)
        if self._manager.mq is not None:
            self._manager.mq.stop()
            self._manager.mq = None

    def poll(self, device_ids: set[str]) -> None:
        """Fetch state again, in case pushed changes were missed."""
        ids = [i for i in device_ids if i in self._manager.device_map]
        for start in range(0, len(ids), 20):
            try:
                reply = self._manager.customer_api.get(
                    "/v1.0/m/life/ha/devices/detail",
                    {"devIds": ",".join(ids[start : start + 20])},
                )
                items = reply["result"]
            except Exception as err:
                raise _translate(err) from err
            for item in items:
                device = self._manager.device_map[item["id"]]
                device.online = item.get("online", device.online)
                for status in item.get("status", []):
                    if "code" in status and "value" in status:
                        device.status[status["code"]] = status["value"]
                self.update_device(device)

    def send(self, device_id: str, values: dict[str, Any]) -> None:
        commands = [
            # The API wants structured values as a JSON string
            {"code": c, "value": json.dumps(v) if isinstance(v, dict) else v}
            for c, v in values.items()
        ]
        try:
            # Not Manager.send_commands(): it silently drops a command that equals
            # the one before it when both come within 10 seconds
            self._manager.customer_api.post(
                f"/v1.1/m/thing/{device_id}/commands", None, {"commands": commands}
            )
        except Exception as err:
            raise _translate(err) from err

    def revoke(self) -> None:
        """Log out."""
        try:
            self._manager.unload()
        except Exception as err:
            raise _translate(err) from err

    # SDK listener interface

    def update_device(
        self, device: Any, updated_status_properties: Any = None, dp_timestamps=None
    ) -> None:
        if self._on_status:
            self._on_status(device.id, dict(device.status), bool(device.online))

    def add_device(self, device: Any) -> None:
        """New devices are picked up by "Refresh devices"."""

    def remove_device(self, device_id: str) -> None:
        if self._on_status:
            self._on_status(device_id, {}, False)

    def update_token(self, token_info: dict[str, Any]) -> None:
        self.account = {**self.account, CONF_TOKEN_INFO: token_info}
        if self._on_token:
            self._on_token(token_info)
