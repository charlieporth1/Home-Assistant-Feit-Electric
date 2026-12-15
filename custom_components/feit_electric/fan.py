"""Fans and ceiling fans."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import (
    DIRECTION_FORWARD,
    DIRECTION_REVERSE,
    FanEntity,
    FanEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import (
    ordered_list_item_to_percentage,
    percentage_to_ordered_list_item,
)

from .entity import FeitEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import FanLayout, fan_layout, light_layouts, remap


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        FeitFan(device, layout)
        for device in entry.runtime_data.devices.values()
        if (layout := fan_layout(device.spec))
    )


class FeitFan(FeitEntity, FanEntity):
    """A fan."""

    def __init__(self, device: FeitDevice, layout: FanLayout) -> None:
        name = "Fan" if light_layouts(device.spec) else None
        super().__init__(device, layout.switch.code, name)
        self.layout = layout
        features = FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        self._speeds: list[str] = []
        if speed := layout.speed:
            features |= FanEntityFeature.SET_SPEED
            if speed.type == "Enum":
                self._speeds = speed.options
                self._attr_speed_count = max(1, len(self._speeds))
            else:
                self._attr_speed_count = min(100, speed.maximum - speed.minimum + 1)
        if layout.direction:
            features |= FanEntityFeature.DIRECTION
        self._attr_supported_features = features

    @property
    def is_on(self) -> bool | None:
        return self.read(self.layout.switch)

    @property
    def percentage(self) -> int | None:
        if self.is_on is False:
            return 0
        speed = self.layout.speed
        value = self.read(speed)
        if value is None:
            return None
        if speed.type == "Enum":
            if value not in self._speeds:
                return None
            return ordered_list_item_to_percentage(self._speeds, value)
        lowest = round(100 / self.speed_count)
        return remap(value, speed.minimum, speed.maximum, lowest, 100)

    @property
    def current_direction(self) -> str | None:
        return self.read(self.layout.direction)

    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.async_turn_off()
        else:
            await self.async_turn_on(percentage)

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        values: dict[str, Any] = {self.layout.switch.code: True}
        if percentage and (speed := self.layout.speed):
            if speed.type == "Enum":
                value = percentage_to_ordered_list_item(self._speeds, percentage)
            else:
                lowest = round(100 / self.speed_count)
                value = remap(percentage, lowest, 100, speed.minimum, speed.maximum)
            values[speed.code] = value
        await self.device.async_send(values)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.device.async_send({self.layout.switch.code: False})

    async def async_set_direction(self, direction: str) -> None:
        if direction in (DIRECTION_FORWARD, DIRECTION_REVERSE):
            await self.device.async_send({self.layout.direction.code: direction})
