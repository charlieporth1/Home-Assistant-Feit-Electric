"""Bulbs, light strips and dimmers."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.service import async_extract_entity_ids

from .color_cycle import (
    DEFAULT_SECONDS,
    EFFECT_COLOR_CYCLE,
    MAX_SECONDS,
    MIN_SECONDS,
    get_manager,
)
from .const import (
    ATTR_SECONDS,
    DOMAIN,
    SERVICE_COLOR_CYCLE,
    SERVICE_STOP_COLOR_CYCLE,
)
from .entity import FeitEntity
from .hub import FeitConfigEntry, FeitDevice
from .models import LightLayout, decode_color, light_layouts, remap

WARMEST_KELVIN = 2700
COOLEST_KELVIN = 6500


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        FeitLight(device, layout)
        for device in entry.runtime_data.devices.values()
        for layout in light_layouts(device.spec)
    )
    _register_services(hass)


_CYCLE_SCHEMA = cv.make_entity_service_schema(
    {
        vol.Optional(ATTR_SECONDS, default=DEFAULT_SECONDS): vol.All(
            vol.Coerce(float), vol.Range(min=MIN_SECONDS, max=MAX_SECONDS)
        )
    }
)
_STOP_SCHEMA = cv.make_entity_service_schema({})


@callback
def _register_services(hass: HomeAssistant) -> None:
    """Register the colour-cycle services once for the whole domain."""
    if hass.services.has_service(DOMAIN, SERVICE_COLOR_CYCLE):
        return

    async def _start(call: ServiceCall) -> None:
        manager = get_manager(hass)
        lights = manager.collect(await async_extract_entity_ids(hass, call))
        manager.start(lights, call.data[ATTR_SECONDS])

    async def _stop(call: ServiceCall) -> None:
        manager = get_manager(hass)
        manager.stop(manager.collect(await async_extract_entity_ids(hass, call)))

    hass.services.async_register(
        DOMAIN, SERVICE_COLOR_CYCLE, _start, schema=_CYCLE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_STOP_COLOR_CYCLE, _stop, schema=_STOP_SCHEMA
    )


class FeitLight(FeitEntity, LightEntity):
    """A light."""

    _attr_min_color_temp_kelvin = WARMEST_KELVIN
    _attr_max_color_temp_kelvin = COOLEST_KELVIN

    def __init__(self, device: FeitDevice, layout: LightLayout) -> None:
        name = f"Light {layout.index}" if layout.index else None
        super().__init__(device, layout.switch.code, name)
        self.layout = layout
        modes = set()
        if layout.color:
            modes.add(ColorMode.HS)
        if layout.temp:
            modes.add(ColorMode.COLOR_TEMP)
        elif layout.color and layout.brightness:
            modes.add(ColorMode.WHITE)
        if not modes:
            modes = {ColorMode.BRIGHTNESS if layout.brightness else ColorMode.ONOFF}
        self._attr_supported_color_modes = modes
        effects: list[str] = []
        if layout.mode:
            effects = [m for m in layout.mode.options if m not in ("white", "colour")]
        if ColorMode.HS in modes:
            effects = [*effects, EFFECT_COLOR_CYCLE]
        if effects:
            self._attr_effect_list = effects
            self._attr_supported_features = LightEntityFeature.EFFECT

    @property
    def supports_color(self) -> bool:
        return ColorMode.HS in (self.supported_color_modes or ())

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        get_manager(self.hass).register(self)

    async def async_will_remove_from_hass(self) -> None:
        get_manager(self.hass).unregister(self)

    @property
    def is_on(self) -> bool | None:
        return self.read(self.layout.switch)

    @property
    def effect(self) -> str | None:
        if self.hass is not None and get_manager(self.hass).is_cycling(self):
            return EFFECT_COLOR_CYCLE
        mode = self.read(self.layout.mode)
        return mode if mode in (self._attr_effect_list or ()) else None

    @property
    def _in_color(self) -> bool:
        if ColorMode.HS not in self.supported_color_modes:
            return False
        if len(self.supported_color_modes) == 1 or not self.layout.mode:
            return True
        return self.read(self.layout.mode) == "colour"

    @property
    def color_mode(self) -> ColorMode:
        if self._in_color:
            return ColorMode.HS
        return next(m for m in self.supported_color_modes if m != ColorMode.HS)

    @property
    def _color(self) -> dict[str, int] | None:
        return decode_color(self.read(self.layout.color))

    @property
    def brightness(self) -> int | None:
        if self._in_color:
            color = self._color
            top = self.layout.color.color_max
            return remap(color["v"], 0, top, 0, 255) if color else None
        dp = self.layout.brightness
        value = self.read(dp)
        if not isinstance(value, (int, float)):
            return None
        return remap(value, dp.minimum, dp.maximum, 1, 255)

    @property
    def hs_color(self) -> tuple[float, float] | None:
        if not self._in_color or not (color := self._color):
            return None
        return color["h"], color["s"] / self.layout.color.color_max * 100

    @property
    def color_temp_kelvin(self) -> int | None:
        dp = self.layout.temp
        value = self.read(dp)
        if not isinstance(value, (int, float)):
            return None
        return remap(value, dp.minimum, dp.maximum, WARMEST_KELVIN, COOLEST_KELVIN)

    async def async_apply_cycle_color(self, hue: float) -> None:
        """Set one step of a colour cycle: full-saturation hue, keep level."""
        layout = self.layout
        top = layout.color.color_max
        level = self.brightness or 255
        values: dict[str, Any] = {
            layout.color.code: {
                "h": round(hue) % 360,
                "s": top,
                "v": remap(level, 1, 255, top // 100, top),
            }
        }
        if layout.mode and self.read(layout.mode) != "colour":
            values[layout.mode.code] = "colour"
        if not self.is_on:
            values[layout.switch.code] = True
        await self.device.async_send(values)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, sending all changes as one command."""
        manager = get_manager(self.hass)
        if kwargs.get(ATTR_EFFECT) == EFFECT_COLOR_CYCLE:
            if not self.is_on:
                await self.device.async_send({self.layout.switch.code: True})
            manager.start([self], DEFAULT_SECONDS)
            return
        # Any other command (colour, white, temperature, a device scene, off)
        # ends software cycling on this light.
        manager.stop([self])
        layout = self.layout
        values: dict[str, Any] = {}
        new_mode = None
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        # With ColorMode.WHITE the requested brightness comes as "white"
        white = kwargs.get("white")
        if white is not None:
            brightness = white

        to_white = ATTR_COLOR_TEMP_KELVIN in kwargs or white is not None
        hs_color = kwargs.get(ATTR_HS_COLOR)
        in_color = hs_color is not None or (self._in_color and not to_white)

        if ATTR_EFFECT in kwargs:
            new_mode = kwargs[ATTR_EFFECT]
        elif in_color and (hs_color is not None or brightness is not None):
            hue, sat = hs_color or self.hs_color or (0, 0)
            level = brightness if brightness is not None else self.brightness or 255
            top = layout.color.color_max
            values[layout.color.code] = {
                "h": round(hue),
                "s": remap(sat, 0, 100, 0, top),
                "v": remap(level, 1, 255, top // 100, top),
            }
            new_mode = "colour"
        else:
            if ATTR_COLOR_TEMP_KELVIN in kwargs and layout.temp:
                values[layout.temp.code] = remap(
                    kwargs[ATTR_COLOR_TEMP_KELVIN],
                    WARMEST_KELVIN,
                    COOLEST_KELVIN,
                    layout.temp.minimum,
                    layout.temp.maximum,
                )
            if brightness is not None and layout.brightness:
                dp = layout.brightness
                values[dp.code] = remap(brightness, 1, 255, dp.minimum, dp.maximum)
            if to_white:
                new_mode = "white"

        if new_mode and layout.mode and self.read(layout.mode) != new_mode:
            values[layout.mode.code] = new_mode
        if not self.is_on or not values:
            values[layout.switch.code] = True
        await self.device.async_send(values)

    async def async_turn_off(self, **kwargs: Any) -> None:
        get_manager(self.hass).stop([self])
        await self.device.async_send({self.layout.switch.code: False})
