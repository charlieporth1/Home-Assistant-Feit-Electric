"""Feit Electric devices over the LAN or the Tuya cloud."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .cloud import Cloud, CloudError
from .const import CONF_ACCOUNT, DOMAIN, LOGGER, PLATFORMS
from .hub import FeitConfigEntry, FeitHub


async def async_setup_entry(hass: HomeAssistant, entry: FeitConfigEntry) -> bool:
    """Set up an account or a single device."""
    hub = FeitHub(hass, entry)
    try:
        await hub.async_start()
        entry.runtime_data = hub
        _remove_stale_devices(hass, entry, hub)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await hub.async_stop()
        raise
    return True


def _remove_stale_devices(
    hass: HomeAssistant, entry: FeitConfigEntry, hub: FeitHub
) -> None:
    registry = dr.async_get(hass)
    known = {(DOMAIN, device_id) for device_id in hub.devices}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not known & device.identifiers:
            registry.async_remove_device(device.id)


async def async_unload_entry(hass: HomeAssistant, entry: FeitConfigEntry) -> bool:
    """Unload an entry."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Log out of the account when the entry is deleted."""
    if account := entry.data.get(CONF_ACCOUNT):
        try:
            await hass.async_add_executor_job(Cloud(dict(account)).revoke)
        except CloudError as err:
            LOGGER.warning("Could not log out of the Tuya cloud: %s", err)
