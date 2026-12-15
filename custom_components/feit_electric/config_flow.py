"""Config and options flows."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .cloud import Cloud, CloudError, finish_login, request_qr
from .const import (
    CONF_ACCOUNT,
    CONF_CLOUD_DEVICES,
    CONF_DEVICES,
    CONF_MODE,
    CONF_POLL_INTERVAL,
    CONF_USER_CODE,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    LOGGER,
    MODE_LOCAL,
    MODES,
    VERSION_AUTO,
    VERSIONS,
)
from .hub import async_get_discovery, store_token
from .local import PROBE_VERSIONS, LocalError, probe
from .models import TEMPLATES, DeviceSpec, apply_template

TYPE_AUTO = "auto"


def _select(
    options: list[Any], key: str | None = None, multiple: bool = False
) -> selector.SelectSelector:
    config = selector.SelectSelectorConfig(
        options=options,
        multiple=multiple,
        mode=selector.SelectSelectorMode.LIST
        if multiple or len(options) < 5
        else selector.SelectSelectorMode.DROPDOWN,
    )
    if key:
        config["translation_key"] = key
    return selector.SelectSelector(config)


def _device_options(specs: list[DeviceSpec]) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(
            value=spec.id,
            label=f"{spec.name} ({spec.product_name})"
            if spec.product_name
            else spec.name,
        )
        for spec in sorted(specs, key=lambda s: s.name.lower())
    ]


_PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)
_POLL = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=5, max=600, step=1, unit_of_measurement="s", mode="box"
    )
)


class FeitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an account, or a single device by its local key."""

    VERSION = 1

    def __init__(self) -> None:
        self._user_code = ""
        self._qr = ""
        self._account: dict[str, Any] = {}
        self._title = ""
        self._specs: list[DeviceSpec] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FeitOptionsFlow:
        return FeitOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["account", "manual"])

    # --- account ---

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the app's user code and request a QR code."""
        errors = {}
        message = ""
        if user_input is not None:
            self._user_code = user_input[CONF_USER_CODE].strip()
            try:
                self._qr = await self.hass.async_add_executor_job(
                    request_qr, self._user_code
                )
                return await self.async_step_scan()
            except CloudError as err:
                errors["base"] = "login_failed"
                message = str(err)
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema(
                {vol.Required(CONF_USER_CODE, default=self._user_code): str}
            ),
            errors=errors,
            description_placeholders={"message": message},
        )

    async def async_step_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the QR code; the user submits after scanning it."""
        errors = {}
        message = ""
        if user_input is not None:
            try:
                if not self._account:
                    (
                        self._account,
                        uid,
                        self._title,
                    ) = await self.hass.async_add_executor_job(
                        finish_login, self._qr, self._user_code
                    )
                    await self.async_set_unique_id(uid)
                if self.source == SOURCE_REAUTH:
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                    entry = self._get_reauth_entry()
                    return self.async_update_reload_and_abort(
                        entry, data={**entry.data, CONF_ACCOUNT: self._account}
                    )
                self._abort_if_unique_id_configured()
                cloud = Cloud(self._account)
                self._specs = await self.hass.async_add_executor_job(cloud.fetch_specs)
                self._account = cloud.account
                if not self._specs:
                    return self.async_abort(reason="no_devices")
                return await self.async_step_devices()
            except CloudError as err:
                errors["base"] = "login_failed"
                message = str(err)
                if not self._account:
                    try:  # a QR code works once and expires after minutes
                        self._qr = await self.hass.async_add_executor_job(
                            request_qr, self._user_code
                        )
                    except CloudError as qr_err:
                        LOGGER.debug("Could not renew the QR code: %s", qr_err)
        qr = selector.QrCodeSelector(
            selector.QrCodeSelectorConfig(
                data=f"tuyaSmart--qrLogin?token={self._qr}",
                scale=5,
                error_correction_level=selector.QrErrorCorrectionLevel.QUARTILE,
            )
        )
        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema({vol.Optional("qr"): qr}),
            errors=errors,
            description_placeholders={"message": message},
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose devices, and whether to use the LAN or the cloud."""
        errors = {}
        if user_input is not None:
            chosen = set(user_input[CONF_DEVICES])
            if chosen:
                return self.async_create_entry(
                    title=self._title,
                    data={
                        CONF_ACCOUNT: self._account,
                        CONF_DEVICES: {
                            s.id: s.to_dict() for s in self._specs if s.id in chosen
                        },
                    },
                    options={CONF_MODE: user_input[CONF_MODE]},
                )
            errors["base"] = "none_selected"
        feit = [s for s in self._specs if "feit" in f"{s.name} {s.product_name}".lower()]
        return self.async_show_form(
            step_id="devices",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MODE, default=MODE_LOCAL): _select(MODES, "mode"),
                    vol.Required(
                        CONF_DEVICES, default=[s.id for s in feit or self._specs]
                    ): _select(_device_options(self._specs), multiple=True),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        self._user_code = entry_data[CONF_ACCOUNT][CONF_USER_CODE]
        return await self.async_step_account()

    # --- single device ---

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add one device without any cloud login."""
        errors = {}
        message = ""
        discovery = await async_get_discovery(self.hass)
        if user_input is None:
            for _ in range(12):  # devices announce themselves every few seconds
                if discovery.found:
                    break
                await asyncio.sleep(0.5)
        else:
            dev_id = user_input["device_id"].strip()
            key = user_input["local_key"].strip()
            host = user_input.get("host", "").strip()
            version = user_input["version"]
            await self.async_set_unique_id(dev_id)
            self._abort_if_unique_id_configured()

            found = discovery.found.get(dev_id)
            address = host or (found.host if found else "")
            if len(key) != 16:
                errors["local_key"] = "bad_key"
            elif not address:
                errors["host"] = "not_found"
            else:
                versions = [version] if version != VERSION_AUTO else PROBE_VERSIONS
                if version == VERSION_AUTO and found:
                    versions = [found.version]
                spec = DeviceSpec(dev_id, user_input["name"].strip(), key)
                try:
                    spec.version, raw = await self.hass.async_add_executor_job(
                        probe, dev_id, address, key, versions
                    )
                except LocalError as err:
                    errors["base"] = "cannot_connect"
                    message = str(err)
                else:
                    spec.host = host or None
                    kind = user_input["type"]
                    if apply_template(spec, raw, None if kind == TYPE_AUTO else kind):
                        return self.async_create_entry(
                            title=spec.name,
                            data={CONF_DEVICES: {dev_id: spec.to_dict()}},
                        )
                    errors["type"] = "unknown_type"

        seen = ", ".join(
            f"{f.id} ({f.host})" for f in sorted(discovery.found.values(), key=str)
        )
        schema = vol.Schema(
            {
                vol.Required("name"): str,
                vol.Required("device_id"): str,
                vol.Required("local_key"): _PASSWORD,
                vol.Optional("host"): str,
                vol.Required("version", default=VERSION_AUTO): _select(
                    [VERSION_AUTO, *VERSIONS], "version"
                ),
                vol.Required("type", default=TYPE_AUTO): _select(
                    [TYPE_AUTO, *TEMPLATES], "type"
                ),
            }
        )
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"message": message, "seen": seen or "-"},
        )


class FeitOptionsFlow(OptionsFlowWithReload):
    """Change the mode, override an address, or re-read the account."""

    def __init__(self) -> None:
        self._device_id = ""
        self._fresh: dict[str, DeviceSpec] = {}

    @property
    def _specs(self) -> list[DeviceSpec]:
        devices = self.config_entry.data[CONF_DEVICES]
        return [DeviceSpec.from_dict(d) for d in devices.values()]

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        menu = ["settings", "device"]
        if CONF_ACCOUNT in self.config_entry.data:
            menu.append("refresh")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(data={**options, **user_input})
        fields: dict[Any, Any] = {}
        if CONF_ACCOUNT in self.config_entry.data:
            ids = set(self.config_entry.data[CONF_DEVICES])
            forced = [i for i in options.get(CONF_CLOUD_DEVICES, []) if i in ids]
            fields[
                vol.Required(CONF_MODE, default=options.get(CONF_MODE, MODE_LOCAL))
            ] = _select(MODES, "mode")
            fields[vol.Optional(CONF_CLOUD_DEVICES, default=forced)] = _select(
                _device_options(self._specs), multiple=True
            )
        fields[
            vol.Required(
                CONF_POLL_INTERVAL,
                default=options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )
        ] = _POLL
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(fields))

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        specs = self._specs
        if user_input is not None or len(specs) == 1:
            self._device_id = user_input["device"] if user_input else specs[0].id
            return await self.async_step_address()
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {vol.Required("device"): _select(_device_options(specs))}
            ),
        )

    async def async_step_address(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set a device's address, protocol version and local key by hand."""
        spec = next(s for s in self._specs if s.id == self._device_id)
        errors = {}
        if user_input is not None:
            key = user_input.get("local_key", "").strip() or spec.local_key
            if key and len(key) != 16:
                errors["local_key"] = "bad_key"
            else:
                version = user_input["version"]
                spec.local_key = key
                spec.host = user_input.get("host", "").strip() or None
                spec.version = None if version == VERSION_AUTO else version
                return self._save({**self._devices, spec.id: spec.to_dict()})
        schema = vol.Schema(
            {
                vol.Optional("host"): str,
                vol.Required("version", default=VERSION_AUTO): _select(
                    [VERSION_AUTO, *VERSIONS], "version"
                ),
                vol.Optional("local_key"): _PASSWORD,
            }
        )
        return self.async_show_form(
            step_id="address",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                user_input
                or {"host": spec.host or "", "version": spec.version or VERSION_AUTO},
            ),
            errors=errors,
            description_placeholders={"name": spec.name},
        )

    async def async_step_refresh(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Read devices and local keys from the account once."""
        entry = self.config_entry

        def save_token(token: dict[str, Any]) -> None:
            self.hass.loop.call_soon_threadsafe(store_token, self.hass, entry, token)

        try:
            cloud = Cloud(dict(entry.data[CONF_ACCOUNT]), on_token=save_token)
            fresh = await self.hass.async_add_executor_job(cloud.fetch_specs)
        except CloudError as err:
            return self.async_abort(
                reason="refresh_failed", description_placeholders={"message": str(err)}
            )
        self._fresh = {spec.id: spec for spec in fresh}
        if not self._fresh:
            return self.async_abort(reason="no_devices")
        return await self.async_step_choose()

    async def async_step_choose(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which of the account's devices to use."""
        old = {spec.id: spec for spec in self._specs}
        errors = {}
        if user_input is not None:
            chosen = user_input[CONF_DEVICES]
            if chosen:
                devices = {}
                for dev_id in chosen:
                    spec = self._fresh[dev_id]
                    if previous := old.get(dev_id):  # keep the user's overrides
                        spec.host, spec.version = previous.host, previous.version
                        if not any(dp.dp is not None for dp in spec.dps):
                            spec.dps = previous.dps
                    devices[dev_id] = spec.to_dict()
                return self._save(devices)
            errors["base"] = "none_selected"
        return self.async_show_form(
            step_id="choose",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DEVICES, default=[i for i in self._fresh if i in old]
                    ): _select(
                        _device_options(list(self._fresh.values())), multiple=True
                    )
                }
            ),
            errors=errors,
        )

    @property
    def _devices(self) -> dict[str, Any]:
        return dict(self.config_entry.data[CONF_DEVICES])

    def _save(self, devices: dict[str, Any]) -> ConfigFlowResult:
        entry = self.config_entry
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICES: devices}
        )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="saved")
