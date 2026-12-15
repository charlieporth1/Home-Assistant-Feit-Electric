"""Base entity."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .hub import FeitDevice
from .models import DpSpec, friendly


class FeitEntity(Entity):
    """An entity fed by a FeitDevice."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: FeitDevice, key: str, name: str | None) -> None:
        self.device = device
        self._attr_unique_id = f"{device.spec.id}_{key}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.spec.id)},
            manufacturer="Feit Electric",
            name=device.spec.name,
            model=device.spec.product_name or None,
            model_id=device.spec.product_id or None,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.device.subscribe(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.device.connection != "offline"

    def read(self, dp: DpSpec | None) -> Any:
        return self.device.state.get(dp.code) if dp else None


class FeitDpEntity(FeitEntity):
    """An entity that shows a single data point."""

    def __init__(self, device: FeitDevice, dp: DpSpec) -> None:
        super().__init__(device, dp.code, friendly(dp.code))
        self.dp = dp

    async def async_set(self, value: Any) -> None:
        await self.device.async_send({self.dp.code: value})
