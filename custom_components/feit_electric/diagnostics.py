"""Diagnostics, without keys, tokens or addresses."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .hub import FeitConfigEntry

REDACT = {"account", "local_key", "host", "id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FeitConfigEntry
) -> dict[str, Any]:
    hub = entry.runtime_data
    return {
        "mode": hub.mode,
        "cloud_ready": hub.cloud_ready,
        "devices": [
            {
                "spec": async_redact_data(device.spec.to_dict(), REDACT),
                "mode": device.mode,
                "connection": device.connection,
                "local_version": device.local.version if device.local else None,
                "local_error": device.local.last_error if device.local else None,
                "state": device.state,
            }
            for device in hub.devices.values()
        ],
    }
