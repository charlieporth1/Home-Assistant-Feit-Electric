"""Plugs, wall switches and on/off settings."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import FeitDpEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import PLUG_CATEGORIES, DpSpec, consumed_codes

RELAY = re.compile(r"^switch(_usb)?(_?\d+)?$")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities = []
    for device in entry.runtime_data.devices.values():
        used = consumed_codes(device.spec)
        dps = [
            dp
            for dp in device.spec.dps
            if dp.type == "Boolean" and dp.writable and dp.code not in used
        ]
        relays = sum(1 for dp in dps if RELAY.match(dp.code))
        entities += [FeitSwitch(device, dp, relays == 1) for dp in dps]
    async_add_entities(entities)


class FeitSwitch(FeitDpEntity, SwitchEntity):
    """An on/off data point."""

    def __init__(self, device: FeitDevice, dp: DpSpec, only_relay: bool) -> None:
        super().__init__(device, dp)
        if RELAY.match(dp.code):
            plug = device.spec.category in PLUG_CATEGORIES
            self._attr_device_class = (
                SwitchDeviceClass.OUTLET if plug else SwitchDeviceClass.SWITCH
            )
            if only_relay:
                self._attr_name = None
        else:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        return self.read(self.dp)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_set(False)
