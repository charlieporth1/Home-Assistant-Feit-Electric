"""Device descriptions and data-point conversion. No Home Assistant imports.

Entities only ever see Tuya *codes* ("switch_led") and code values. On the LAN
a device speaks numbered data points (DPs) with raw values. `DeviceSpec` holds
the mapping between the two and is stored in the config entry, so local control
needs nothing from the cloud after setup.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import re
from typing import Any

LIGHT_CATEGORIES = {
    "dj", "dd", "dc", "dsd", "fwd", "gyd", "tgkg", "tgq", "tyndj", "xdd",
}  # fmt: skip
PLUG_CATEGORIES = {"cz", "pc"}
FAN_CATEGORIES = {"fs", "fsd", "fskg"}


@dataclass
class DpSpec:
    """One function or status of a device."""

    code: str
    type: str  # Boolean, Integer, Enum, Json, String, Raw, Bitmap
    dp: int | None = None  # None: not reachable over the LAN
    values: dict[str, Any] = field(default_factory=dict)
    writable: bool = True
    enum_map: dict[str, str] = field(default_factory=dict)  # raw -> code value

    @property
    def minimum(self) -> int:
        return int(self.values.get("min", 0))

    @property
    def maximum(self) -> int:
        return int(self.values.get("max", 1000))

    @property
    def scale(self) -> int:
        return int(self.values.get("scale", 0))

    @property
    def step(self) -> int:
        return int(self.values.get("step", 1)) or 1

    @property
    def options(self) -> list[str]:
        return [str(v) for v in self.values.get("range", [])]

    @property
    def color_max(self) -> int:
        """Upper bound of saturation and value: 255 (old bulbs) or 1000."""
        sat = self.values.get("s")
        if isinstance(sat, dict) and "max" in sat:
            return int(sat["max"])
        if self.dp == 5:
            return 255
        return 1000 if self.code.endswith("_v2") or self.dp == 24 else 255

    def decode(self, raw: Any) -> Any:
        """Convert a raw LAN value to a code value."""
        if self.type == "Enum":
            return self.enum_map.get(str(raw), str(raw))
        return raw

    def encode(self, value: Any) -> Any:
        """Convert a code value to a raw LAN value."""
        if self.type == "Enum":
            for raw, mapped in self.enum_map.items():
                if mapped == value:
                    return raw
        return value


@dataclass
class DeviceSpec:
    """Everything needed to control one device."""

    id: str
    name: str
    local_key: str = ""
    category: str = ""
    product_id: str = ""
    product_name: str = ""
    sub: bool = False  # behind a gateway, so not directly on the LAN
    host: str | None = None  # set by the user; None means discover it
    version: str | None = None  # set by the user; None means detect it
    dps: list[DpSpec] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceSpec:
        data = dict(data)
        dps = [DpSpec(**dp) for dp in data.pop("dps", [])]
        return cls(**data, dps=dps)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def get(self, *codes: str) -> DpSpec | None:
        """Return the first of the given codes that the device has."""
        by_code = {dp.code: dp for dp in self.dps}
        return next((by_code[c] for c in codes if c in by_code), None)

    @property
    def local_capable(self) -> bool:
        return bool(self.local_key) and not self.sub

    def decode_dps(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Convert {"20": True} to {"switch_led": True}."""
        by_id = {str(dp.dp): dp for dp in self.dps if dp.dp is not None}
        return {
            by_id[dp_id].code: by_id[dp_id].decode(value)
            for dp_id, value in raw.items()
            if dp_id in by_id
        }

    def encode_dps(self, values: dict[str, Any]) -> dict[str, Any]:
        """Convert {"switch_led": True} to {"20": True}."""
        result = {}
        for code, value in values.items():
            dp = self.get(code)
            if dp is None or dp.dp is None:
                raise ValueError(f"{self.name}: {code} has no local data point")
            if dp.code.startswith("colour_data") and isinstance(value, dict):
                result[str(dp.dp)] = encode_color(value, dp.color_max)
            else:
                result[str(dp.dp)] = dp.encode(value)
        return result


# --- colour ---------------------------------------------------------------


def hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    import colorsys

    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h / 360, s, v))


def encode_color(hsv: dict[str, int], color_max: int) -> str:
    """Encode colour for the LAN: hhhhssssvvvv, or rrggbbhhhhssvv on old bulbs."""
    h, s, v = (int(hsv[k]) for k in "hsv")
    if color_max == 1000:
        return f"{h:04x}{s:04x}{v:04x}"
    red, green, blue = hsv_to_rgb(h, s / 255, v / 255)
    return f"{red:02x}{green:02x}{blue:02x}{h:04x}{s:02x}{v:02x}"


def decode_color(value: Any) -> dict[str, int] | None:
    """Decode a colour from the LAN (hex) or the cloud (JSON)."""
    try:
        if isinstance(value, str) and value.startswith("{"):
            value = json.loads(value)
        if isinstance(value, dict):
            return {k: int(value[k]) for k in "hsv"}
        if isinstance(value, str) and len(value) == 12:
            h, s, v = (int(value[i : i + 4], 16) for i in (0, 4, 8))
            return {"h": h, "s": s, "v": v}
        if isinstance(value, str) and len(value) == 14:
            return {
                "h": int(value[6:10], 16),
                "s": int(value[10:12], 16),
                "v": int(value[12:14], 16),
            }
    except (KeyError, TypeError, ValueError):
        pass
    return None


def remap(value: float, in_min: float, in_max: float, lo: float, hi: float) -> int:
    """Scale value from one range to another, clamped."""
    if in_max == in_min:
        return round(hi)
    ratio = min(1.0, max(0.0, (value - in_min) / (in_max - in_min)))
    return round(lo + ratio * (hi - lo))


# --- entity layout --------------------------------------------------------


@dataclass
class LightLayout:
    """Codes that together make up one light."""

    switch: DpSpec
    brightness: DpSpec | None = None
    temp: DpSpec | None = None
    color: DpSpec | None = None
    mode: DpSpec | None = None
    index: int | None = None

    @property
    def codes(self) -> set[str]:
        parts = (self.switch, self.brightness, self.temp, self.color, self.mode)
        return {p.code for p in parts if p}


@dataclass
class FanLayout:
    """Codes that together make up one fan."""

    switch: DpSpec
    speed: DpSpec | None = None
    direction: DpSpec | None = None

    @property
    def codes(self) -> set[str]:
        return {p.code for p in (self.switch, self.speed, self.direction) if p}


def light_layouts(spec: DeviceSpec) -> list[LightLayout]:
    """Find the lights of a device: one bulb, or one per dimmer gang."""
    lights = []
    if switch := spec.get("switch_led", "led_switch", "light"):
        if switch.type == "Boolean":
            lights.append(
                LightLayout(
                    switch,
                    spec.get("bright_value_v2", "bright_value", "bright_value_1"),
                    spec.get("temp_value_v2", "temp_value"),
                    spec.get("colour_data_v2", "colour_data"),
                    spec.get("work_mode"),
                )
            )
            return lights
    for index in range(1, 7):
        brightness = spec.get(f"bright_value_{index}")
        switch = spec.get(f"switch_led_{index}")
        if switch is None and brightness:
            switch = spec.get(f"switch_{index}")
        if switch:
            lights.append(LightLayout(switch, brightness, index=index))
    if not lights and (brightness := spec.get("bright_value_v2", "bright_value")):
        if brightness.writable and (switch := spec.get("switch_1", "switch")):
            lights.append(LightLayout(switch, brightness, mode=spec.get("work_mode")))
    if len(lights) == 1:
        lights[0].index = None
    return lights


def fan_layout(spec: DeviceSpec) -> FanLayout | None:
    """Find the fan of a device, if it has one."""
    switch = spec.get("switch_fan", "fan_switch")
    if switch is None and spec.category in FAN_CATEGORIES:
        switch = spec.get("switch")
    if switch is None or not switch.writable:
        return None
    speed = spec.get("fan_speed_percent", "fan_speed", "fan_speed_enum")
    if speed and (not speed.writable or speed.type not in ("Integer", "Enum")):
        speed = None
    return FanLayout(switch, speed, spec.get("fan_direction"))


def consumed_codes(spec: DeviceSpec) -> set[str]:
    """Codes already covered by a light or fan entity."""
    codes: set[str] = set()
    for light in light_layouts(spec):
        codes |= light.codes
    if fan := fan_layout(spec):
        codes |= fan.codes
    return codes


# --- fallback maps for devices without a cloud description ----------------


def _switches(prefix: str = "switch") -> list[DpSpec]:
    return [DpSpec(f"{prefix}_{i}", "Boolean", i) for i in range(1, 7)]


def _int(code: str, dp: int, lo: int, hi: int, **extra: Any) -> DpSpec:
    writable = extra.pop("writable", True)
    return DpSpec(code, "Integer", dp, {"min": lo, "max": hi, **extra}, writable)


_WORK_MODES = {"range": ["white", "colour", "scene", "music"]}

TEMPLATES: dict[str, tuple[str, list[DpSpec]]] = {
    "bulb": (
        "dj",
        [
            DpSpec("switch_led", "Boolean", 20),
            DpSpec("work_mode", "Enum", 21, _WORK_MODES),
            _int("bright_value_v2", 22, 10, 1000),
            _int("temp_value_v2", 23, 0, 1000),
            DpSpec("colour_data_v2", "Json", 24),
        ],
    ),
    "bulb_legacy": (
        "dj",
        [
            DpSpec("switch_led", "Boolean", 1),
            DpSpec("work_mode", "Enum", 2, _WORK_MODES),
            _int("bright_value", 3, 25, 255),
            _int("temp_value", 4, 0, 255),
            DpSpec("colour_data", "Json", 5),
        ],
    ),
    "dimmer": (
        "tgkg",
        [DpSpec("switch_led_1", "Boolean", 1), _int("bright_value_1", 2, 10, 1000)],
    ),
    "plug": (
        "cz",
        [
            *_switches(),
            _int("cur_current", 18, 0, 30000, unit="mA", writable=False),
            _int("cur_power", 19, 0, 50000, unit="W", scale=1, writable=False),
            _int("cur_voltage", 20, 0, 5000, unit="V", scale=1, writable=False),
        ],
    ),
    "switch": ("kg", _switches()),
}


def detect_template(raw: dict[str, Any]) -> str | None:
    """Guess the device type from the data points it reports."""
    if isinstance(raw.get("20"), bool):
        return "bulb"
    if isinstance(raw.get("1"), bool):
        if isinstance(raw.get("2"), str):
            return "bulb_legacy"
        if isinstance(raw.get("2"), int) and not isinstance(raw.get("2"), bool):
            return "dimmer"
        return "plug" if "19" in raw or "18" in raw else "switch"
    return None


def apply_template(spec: DeviceSpec, raw: dict[str, Any], kind: str | None) -> bool:
    """Fill in spec.dps from a template, keeping only reported data points."""
    kind = kind or detect_template(raw)
    if kind not in TEMPLATES:
        return False
    category, dps = TEMPLATES[kind]
    spec.dps = [DpSpec(**asdict(dp)) for dp in dps if str(dp.dp) in raw]
    spec.category = spec.category or category
    return bool(spec.dps)


def friendly(code: str) -> str:
    """Turn a code into a readable name: "child_lock" -> "Child lock"."""
    return re.sub(r"_+", " ", re.sub(r"_v2$", "", code)).strip().capitalize()
