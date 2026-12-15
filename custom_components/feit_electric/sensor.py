"""Measurements, and how each device is currently reached."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import FeitDpEntity, FeitEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import DpSpec

# code: (name, device class, default unit)
SENSORS: dict[str, tuple[str, SensorDeviceClass | None, str | None]] = {
    "cur_power": ("Power", SensorDeviceClass.POWER, "W"),
    "cur_voltage": ("Voltage", SensorDeviceClass.VOLTAGE, "V"),
    "cur_current": ("Current", SensorDeviceClass.CURRENT, "mA"),
    "battery_percentage": ("Battery", SensorDeviceClass.BATTERY, "%"),
    "va_battery": ("Battery", SensorDeviceClass.BATTERY, "%"),
    "temp_current": ("Temperature", SensorDeviceClass.TEMPERATURE, "°C"),
    "va_temperature": ("Temperature", SensorDeviceClass.TEMPERATURE, "°C"),
    "humidity_value": ("Humidity", SensorDeviceClass.HUMIDITY, "%"),
    "va_humidity": ("Humidity", SensorDeviceClass.HUMIDITY, "%"),
    "bright_value": ("Illuminance", SensorDeviceClass.ILLUMINANCE, "lx"),
    "pm25_value": ("PM2.5", SensorDeviceClass.PM25, "µg/m³"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities: list[SensorEntity] = []
    for device in entry.runtime_data.devices.values():
        entities.append(FeitConnectionSensor(device))
        entities += [
            FeitSensor(device, dp)
            for dp in device.spec.dps
            if dp.code in SENSORS and not dp.writable and dp.type == "Integer"
        ]
    async_add_entities(entities)


class FeitSensor(FeitDpEntity, SensorEntity):
    """A measured value."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, device: FeitDevice, dp: DpSpec) -> None:
        super().__init__(device, dp)
        self._attr_name, self._attr_device_class, unit = SENSORS[dp.code]
        if self._attr_device_class == SensorDeviceClass.TEMPERATURE:
            if "f" in str(dp.values.get("unit", "")).lower():
                unit = "°F"
        elif dp.code == "cur_current" and dp.values.get("unit") == "A":
            unit = "A"
        elif dp.code == "cur_power" and str(dp.values.get("unit")).lower() == "kw":
            unit = "kW"
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self) -> float | None:
        value = self.read(self.dp)
        if not isinstance(value, (int, float)):
            return None
        return value / 10**self.dp.scale if self.dp.scale else value


class FeitConnectionSensor(FeitEntity, SensorEntity):
    """Whether the device is reached over the LAN or the cloud."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["local", "cloud", "offline"]
    _attr_translation_key = "connection"

    def __init__(self, device: FeitDevice) -> None:
        super().__init__(device, "connection", None)
        del self._attr_name  # use the translated name

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.device.connection
