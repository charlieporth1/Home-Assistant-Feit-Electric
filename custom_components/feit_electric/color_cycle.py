"""Software colour cycling for one or more Feit lights.

Tuya bulbs have their own built-in "scene" modes (exposed as light effects),
but those run on each bulb independently, so several bulbs drift out of step
and bulbs without a rainbow scene cannot cycle at all. This module drives the
cycle from Home Assistant instead: one timer advances a shared hue and pushes
it to every member of a cycle in the same tick, so a group stays in sync.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN, LOGGER

if TYPE_CHECKING:
    from .light import FeitLight

EFFECT_COLOR_CYCLE = "Color Cycle"

DEFAULT_SECONDS = 30.0  # time for one full trip around the colour wheel
MIN_SECONDS = 3.0
MAX_SECONDS = 3600.0
TICK = 1.0  # seconds between colour updates sent to the devices


class _Cycle:
    """One running cycle shared by its members."""

    def __init__(
        self, hass: HomeAssistant, members: list[FeitLight], seconds: float
    ) -> None:
        self.hass = hass
        self.members = list(members)
        self.hue = 0.0
        self.step = 360.0 * TICK / max(seconds, MIN_SECONDS)
        self._unsub: callback | None = None

    @callback
    def start(self) -> None:
        self._unsub = async_track_time_interval(
            self.hass, self._tick, timedelta(seconds=TICK)
        )

    @callback
    def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    async def _tick(self, _now: object = None) -> None:
        self.hue = (self.hue + self.step) % 360.0
        results = await asyncio.gather(
            *(member.async_apply_cycle_color(self.hue) for member in self.members),
            return_exceptions=True,
        )
        for member, result in zip(self.members, results):
            if isinstance(result, Exception):
                LOGGER.debug("Colour cycle for %s failed: %s", member.entity_id, result)


class ColorCycleManager:
    """Tracks the lights that exist and the cycles running over them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.lights: dict[str, FeitLight] = {}
        self._by_light: dict[FeitLight, _Cycle] = {}

    # -- light registry -----------------------------------------------------

    @callback
    def register(self, light: FeitLight) -> None:
        self.lights[light.entity_id] = light

    @callback
    def unregister(self, light: FeitLight) -> None:
        self.lights.pop(light.entity_id, None)
        self.stop([light])

    @callback
    def collect(self, entity_ids: set[str]) -> list[FeitLight]:
        return [self.lights[e] for e in entity_ids if e in self.lights]

    # -- cycle control ------------------------------------------------------

    @callback
    def is_cycling(self, light: FeitLight) -> bool:
        return light in self._by_light

    @callback
    def start(self, members: list[FeitLight], seconds: float) -> None:
        """Start one synced cycle over the colour-capable members."""
        members = [m for m in members if m.supports_color]
        if not members:
            return
        self.stop(members)  # free them from any cycle they are already in
        cycle = _Cycle(self.hass, members, seconds)
        for member in members:
            self._by_light[member] = cycle
        cycle.start()
        for member in members:
            member.async_write_ha_state()

    @callback
    def stop(self, members: list[FeitLight]) -> None:
        """Remove members from their cycles, ending any that empty out."""
        emptied: set[_Cycle] = set()
        touched: list[FeitLight] = []
        for member in members:
            cycle = self._by_light.pop(member, None)
            if cycle is None:
                continue
            cycle.members = [m for m in cycle.members if m is not member]
            touched.append(member)
            if not cycle.members:
                emptied.add(cycle)
        for cycle in emptied:
            cycle.stop()
        for member in touched:
            member.async_write_ha_state()

    @callback
    def stop_all(self) -> None:
        for cycle in set(self._by_light.values()):
            cycle.stop()
        self._by_light.clear()


@callback
def get_manager(hass: HomeAssistant) -> ColorCycleManager:
    """Return the one manager shared by every Feit entry."""
    data = hass.data.setdefault(DOMAIN, {})
    manager = data.get("cycles")
    if manager is None:
        manager = data["cycles"] = ColorCycleManager(hass)
    return manager
