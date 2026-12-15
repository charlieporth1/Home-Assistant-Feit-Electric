"""Settings with a fixed list of choices, such as power-on behaviour."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
            FeitSelect(device, dp)
            for dp in device.spec.dps
            if dp.type == "Enum" and dp.writable and dp.options and dp.code not in used
        ]
    async_add_entities(entities)


class FeitSelect(FeitDpEntity, SelectEntity):
    """A setting with fixed choices."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, device: FeitDevice, dp: DpSpec) -> None:
        super().__init__(device, dp)
        self._attr_options = dp.options

    @property
    def current_option(self) -> str | None:
        value = self.read(self.dp)
        return value if value in self.options else None

    async def async_select_option(self, option: str) -> None:
        await self.async_set(option)
