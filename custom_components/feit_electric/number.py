"""Numeric settings such as countdown timers and dimming limits."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import FeitDpEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import DpSpec, consumed_codes


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities = []
    for device in entry.runtime_data.devices.values():
        used = consumed_codes(device.spec)
        entities += [
            FeitNumber(device, dp)
            for dp in device.spec.dps
            if dp.type == "Integer" and dp.writable and dp.code not in used
        ]
    async_add_entities(entities)


class FeitNumber(FeitDpEntity, NumberEntity):
    """A numeric setting."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, device: FeitDevice, dp: DpSpec) -> None:
        super().__init__(device, dp)
        self._factor = 10**dp.scale
        self._attr_native_min_value = dp.minimum / self._factor
        self._attr_native_max_value = dp.maximum / self._factor
        self._attr_native_step = dp.step / self._factor
        self._attr_native_unit_of_measurement = dp.values.get("unit") or None

    @property
    def native_value(self) -> float | None:
        value = self.read(self.dp)
        return value / self._factor if isinstance(value, (int, float)) else None

    async def async_set_native_value(self, value: float) -> None:
        await self.async_set(round(value * self._factor))
