from feit import models
from feit.models import DeviceSpec, DpSpec


def make(raw, kind=None):
    spec = DeviceSpec("id", "Test")
    assert models.apply_template(spec, raw, kind)
    return spec


def test_detects_device_types():
    detect = models.detect_template
    assert detect({"20": True, "21": "white", "22": 10}) == "bulb"
    assert detect({"1": True, "2": "colour", "3": 25}) == "bulb_legacy"
    assert detect({"1": True, "2": 500}) == "dimmer"
    assert detect({"1": True, "19": 0, "20": 1200}) == "plug"
    assert detect({"1": True, "9": 0}) == "switch"
    assert detect({"101": 3}) is None


def test_template_keeps_only_reported_dps():
    spec = make({"20": True, "21": "white", "22": 10})
    light = models.light_layouts(spec)[0]
    assert light.brightness and not light.temp and not light.color


def test_spec_round_trip():
    spec = make({"1": True, "19": 5, "20": 1200})
    assert DeviceSpec.from_dict(spec.to_dict()) == spec


def test_color_formats():
    hsv = {"h": 120, "s": 1000, "v": 500}
    assert models.encode_color(hsv, 1000) == "007803e801f4"
    assert models.decode_color("007803e801f4") == hsv
    old = {"h": 120, "s": 255, "v": 255}
    assert models.encode_color(old, 255) == "00ff000078ffff"
    assert models.decode_color("00ff000078ffff") == old
    assert models.decode_color('{"h":1,"s":2,"v":3}') == {"h": 1, "s": 2, "v": 3}
    for bad in (None, "", "zz" * 6, {"h": 1}):
        assert models.decode_color(bad) is None


def test_enum_mapping_both_ways():
    spec = DeviceSpec("id", "T", dps=[DpSpec("m", "Enum", 4, {}, True, {"0": "low"})])
    assert spec.decode_dps({"4": "0", "99": 1}) == {"m": "low"}
    assert spec.encode_dps({"m": "low"}) == {"4": "0"}


def test_multi_gang_dimmer_and_plug_layouts():
    dps = [DpSpec(f"{c}_{i}", t, 0) for i in (1, 2)
           for c, t in (("switch_led", "Boolean"), ("bright_value", "Integer"))]  # fmt: skip
    lights = models.light_layouts(DeviceSpec("id", "T", dps=dps))
    assert [light.index for light in lights] == [1, 2]
    assert not models.light_layouts(make({"1": True, "2": True, "19": 1}))


def test_motion_sensor_lux_is_not_a_light():
    dps = [DpSpec("bright_value", "Integer", 1, writable=False), DpSpec("switch", "Boolean", 2)]
    assert not models.light_layouts(DeviceSpec("id", "T", dps=dps))
