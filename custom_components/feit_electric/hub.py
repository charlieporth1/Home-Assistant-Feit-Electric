"""Connects devices to Home Assistant over the LAN, the cloud, or both."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.event import async_track_time_interval

from .cloud import Cloud, CloudAuthError, CloudError
from .const import (
    CLOUD_POLL_SECONDS,
    CONF_ACCOUNT,
    CONF_CLOUD_DEVICES,
    CONF_DEVICES,
    CONF_MODE,
    CONF_POLL_INTERVAL,
    CONF_TOKEN_INFO,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    LOGGER,
    MODE_CLOUD,
    MODE_LOCAL,
)
from .discovery import Discovery, Found, request_broadcast
from .local import LocalClient, LocalError
from .models import DeviceSpec, apply_template

COMMAND_TIMEOUT = 15

type FeitConfigEntry = ConfigEntry[FeitHub]


async def async_get_discovery(hass: HomeAssistant) -> Discovery:
    """Return the discovery listener shared by all entries."""
    if (task := hass.data.get(DOMAIN)) is None:

        async def _start() -> Discovery:
            discovery = Discovery()
            await discovery.start()
            return discovery

        task = hass.data[DOMAIN] = hass.async_create_task(_start())
    return await asyncio.shield(task)


class FeitDevice:
    """State and control of one device, whichever way it is reached."""

    def __init__(self, hub: FeitHub, spec: DeviceSpec, mode: str) -> None:
        self.hub = hub
        self.spec = spec
        self.mode = mode
        self.state: dict[str, Any] = {}
        self.cloud_online = False
        self.local: LocalClient | None = None
        self._listeners: set[Callable[[], None]] = set()

    @property
    def local_connected(self) -> bool:
        return self.local is not None and self.local.connected

    @property
    def connection(self) -> str:
        """How the device is reached right now: local, cloud or offline."""
        if self.local_connected:
            return "local"
        if self.mode != MODE_LOCAL and self.hub.cloud_ready and self.cloud_online:
            return "cloud"
        return "offline"

    @callback
    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_send(self, values: dict[str, Any]) -> None:
        """Send {code: value} over the best available connection."""
        error: Exception | None = None
        if self.local_connected:
            try:
                future = self.local.send(self.spec.encode_dps(values))
                async with asyncio.timeout(COMMAND_TIMEOUT):
                    await asyncio.wrap_future(future)
                return
            except (LocalError, TimeoutError, ValueError) as err:
                error = err
        if self.mode != MODE_LOCAL and self.hub.cloud_ready:
            try:
                await self.hub.async_cloud_send(self.spec.id, values)
            except CloudError as err:
                error = err
            else:
                self.state.update(values)
                self.notify()
                return
        raise HomeAssistantError(
            f"Could not control {self.spec.name}: {error or 'device is offline'}"
        )

    # Called on the event loop

    @callback
    def handle_local_state(self, raw: dict[str, Any]) -> None:
        if not self.spec.dps:
            if apply_template(self.spec, raw, None):
                # Now the entities are known: store them and set up again
                self.hub.async_store_spec(self.spec, reload=True)
            return
        self.state.update(self.spec.decode_dps(raw))
        self.notify()

    @callback
    def handle_connection(self, connected: bool, error: str | None) -> None:
        if not connected and error:
            LOGGER.debug("%s is not reachable locally: %s", self.spec.name, error)
        self.notify()

    @callback
    def handle_cloud_status(self, status: dict[str, Any], online: bool) -> None:
        self.cloud_online = online
        if self.local_connected:
            # The LAN is fresher; only take what it cannot report
            status = {
                code: value
                for code, value in status.items()
                if (dp := self.spec.get(code)) is None or dp.dp is None
            }
        self.state.update(status)
        self.notify()


class FeitHub:
    """Owns the devices of one config entry."""

    def __init__(self, hass: HomeAssistant, entry: FeitConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cloud: Cloud | None = None
        self.cloud_ready = False
        self._discovery: Discovery | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._stopped = False

        account = entry.data.get(CONF_ACCOUNT)
        self.mode = entry.options.get(CONF_MODE, MODE_LOCAL) if account else MODE_LOCAL
        cloud_only = set(entry.options.get(CONF_CLOUD_DEVICES, [])) if account else ()
        self.devices: dict[str, FeitDevice] = {}
        for data in entry.data[CONF_DEVICES].values():
            spec = DeviceSpec.from_dict(data)
            mode = MODE_CLOUD if spec.id in cloud_only else self.mode
            self.devices[spec.id] = FeitDevice(self, spec, mode)

    @property
    def _cloud_ids(self) -> set[str]:
        return {i for i, d in self.devices.items() if d.mode != MODE_LOCAL}

    async def async_start(self) -> None:
        if self._cloud_ids:
            await self._async_start_cloud()

        local = [d for d in self.devices.values() if d.mode != MODE_CLOUD]
        if local:
            self._discovery = await async_get_discovery(self.hass)
            self._unsubs.append(self._discovery.subscribe(self._on_found))
            for device in local:
                self._start_local(device)
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._async_request_broadcast, timedelta(minutes=1)
                )
            )
            await self._async_request_broadcast()

    async def async_stop(self) -> None:
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        jobs = [
            self.hass.async_add_executor_job(device.local.stop)
            for device in self.devices.values()
            if device.local
        ]
        if self.cloud:
            jobs.append(self.hass.async_add_executor_job(self.cloud.stop))
        self.cloud_ready = False
        await asyncio.gather(*jobs)

    # --- LAN ---

    def _start_local(self, device: FeitDevice) -> None:
        spec = device.spec
        if not spec.local_capable:
            LOGGER.warning(
                "%s cannot be controlled locally (%s)",
                spec.name,
                "it is behind a gateway" if spec.sub else "it has no local key",
            )
            return
        loop = self.hass.loop

        def call(target: Callable[..., None], *args: Any) -> None:
            with suppress(RuntimeError):  # the loop is closed during shutdown
                loop.call_soon_threadsafe(target, *args)

        found = self._discovery.found.get(spec.id) if self._discovery else None
        device.local = LocalClient(
            spec.id,
            spec.local_key,
            lambda dps: call(device.handle_local_state, dps),
            lambda ok, err: call(device.handle_connection, ok, err),
            host=spec.host,
            version=spec.version,
            poll_interval=self.entry.options.get(
                CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
            ),
            metered=spec.get("cur_power") is not None,
        )
        if found:
            self._apply_address(device, found)
        device.local.start()

    def _apply_address(self, device: FeitDevice, found: Found) -> None:
        # An address set by the user wins over the discovered one
        device.local.set_address(device.spec.host or found.host, found.version)

    @callback
    def _on_found(self, found: Found) -> None:
        device = self.devices.get(found.id)
        if device and device.local:
            self._apply_address(device, found)

    async def _async_request_broadcast(self, _now: Any = None) -> None:
        if any(d.local and not d.local.connected for d in self.devices.values()):
            await self.hass.async_add_executor_job(request_broadcast)

    # --- cloud ---

    async def _async_start_cloud(self) -> None:
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_poll_cloud, timedelta(seconds=CLOUD_POLL_SECONDS)
            )
        )
        try:
            await self._async_connect_cloud()
        except CloudAuthError as err:
            if self.mode == MODE_CLOUD:
                raise ConfigEntryAuthFailed(str(err)) from err
            self.entry.async_start_reauth(self.hass)
        except CloudError as err:
            if self.mode == MODE_CLOUD:
                raise ConfigEntryNotReady(f"Tuya cloud: {err}") from err
            LOGGER.warning("Tuya cloud is unreachable, using the LAN only: %s", err)

    async def _async_connect_cloud(self) -> None:
        loop = self.hass.loop

        def call(target: Callable[..., None], *args: Any) -> None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(target, *args)

        cloud = Cloud(
            dict(self.entry.data[CONF_ACCOUNT]),
            on_token=lambda token: call(self._store_token, token),
            on_status=lambda *args: call(self._on_cloud_status, *args),
        )
        await self.hass.async_add_executor_job(cloud.start, self._cloud_ids)
        if self._stopped:
            await self.hass.async_add_executor_job(cloud.stop)
            return
        self.cloud = cloud
        self._set_cloud_ready(True)

    async def _async_poll_cloud(self, _now: Any = None) -> None:
        try:
            if self.cloud is None:
                await self._async_connect_cloud()
            else:
                await self.hass.async_add_executor_job(self.cloud.poll, self._cloud_ids)
                self._set_cloud_ready(True)
        except CloudAuthError:
            self._set_cloud_ready(False)
            self.entry.async_start_reauth(self.hass)
        except CloudError as err:
            LOGGER.debug("Cloud poll failed: %s", err)
            self._set_cloud_ready(False)

    @callback
    def _set_cloud_ready(self, ready: bool) -> None:
        if ready != self.cloud_ready and not self._stopped:
            self.cloud_ready = ready
            for device in self.devices.values():
                device.notify()

    @callback
    def _on_cloud_status(
        self, device_id: str, status: dict[str, Any], online: bool
    ) -> None:
        device = self.devices.get(device_id)
        if device and device.mode != MODE_LOCAL:
            device.handle_cloud_status(status, online)

    async def async_cloud_send(self, device_id: str, values: dict[str, Any]) -> None:
        if self.cloud is None:
            raise CloudError("Not connected to the cloud")
        await self.hass.async_add_executor_job(self.cloud.send, device_id, values)

    # --- storage ---

    @callback
    def _store_token(self, token: dict[str, Any]) -> None:
        store_token(self.hass, self.entry, token)

    @callback
    def async_store_spec(self, spec: DeviceSpec, reload: bool = False) -> None:
        devices = {**self.entry.data[CONF_DEVICES], spec.id: spec.to_dict()}
        self.hass.config_entries.async_update_entry(
            self.entry, data={**self.entry.data, CONF_DEVICES: devices}
        )
        if reload:
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)


@callback
def store_token(hass: HomeAssistant, entry: ConfigEntry, token: dict[str, Any]) -> None:
    """Save a refreshed login token; the previous one stops working."""
    account = {**entry.data[CONF_ACCOUNT], CONF_TOKEN_INFO: token}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_ACCOUNT: account}
    )


