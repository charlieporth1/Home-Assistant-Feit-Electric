"""Motion, door, leak and fault sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import FeitDpEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import DpSpec

# code: (name, device class, values that mean "on" besides True)
SENSORS: dict[str, tuple[str, BinarySensorDeviceClass, set[str]]] = {
    "pir": ("Motion", BinarySensorDeviceClass.MOTION, {"pir"}),
    "presence_state": ("Presence", BinarySensorDeviceClass.OCCUPANCY, {"presence"}),
    "doorcontact_state": ("Door", BinarySensorDeviceClass.DOOR, set()),
    "watersensor_state": ("Leak", BinarySensorDeviceClass.MOISTURE, {"alarm", "1"}),
    "smoke_sensor_status": ("Smoke", BinarySensorDeviceClass.SMOKE, {"alarm", "1"}),
    "temper_alarm": ("Tamper", BinarySensorDeviceClass.TAMPER, set()),
    "fault": ("Problem", BinarySensorDeviceClass.PROBLEM, set()),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        FeitBinarySensor(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in device.spec.dps
        if dp.code in SENSORS and not dp.writable
    )


class FeitBinarySensor(FeitDpEntity, BinarySensorEntity):
    """A detected condition."""

    def __init__(self, device: FeitDevice, dp: DpSpec) -> None:
        super().__init__(device, dp)
        self._attr_name, self._attr_device_class, self._on = SENSORS[dp.code]
        if dp.code in ("fault", "temper_alarm"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        value = self.read(self.dp)
        if value is None:
            return None
        if isinstance(value, str):
            return value in self._on
        return bool(value)
