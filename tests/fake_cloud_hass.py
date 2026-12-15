"""Start Home Assistant with a simulated Tuya cloud below the SDK's API layer.

/tmp/cloud.json holds {"mode": "ok" | "down" | "auth"}; commands that reach the
cloud are appended to /tmp/cloud_commands.jsonl.
"""

import json
from pathlib import Path
import sys

import tuya_sharing.customerapi as api
import tuya_sharing.manager as manager
import tuya_sharing.user as user

CONTROL = Path("/tmp/cloud.json")
COMMANDS = Path("/tmp/cloud_commands.jsonl")


def dp(code, kind, dp_id, values=None, enum=None, ro=False):
    return code, kind, dp_id, json.dumps(values or {}), enum or {}, ro


def scale(low, high, **extra):
    return {"min": low, "max": high, "scale": 0, "step": 1, **extra}


DEVICES = {
    "bf0000000000000bulb1": (
        "Feit Bulb", "0123456789abcdef", "dj",
        [
            dp("switch_led", "Boolean", 20),
            dp("work_mode", "Enum", 21, {"range": ["white", "colour", "scene"]}),
            dp("bright_value_v2", "Integer", 22, scale(10, 1000)),
            dp("temp_value_v2", "Integer", 23, scale(0, 1000)),
            dp("colour_data_v2", "Json", 24, {"h": scale(0, 360), "s": scale(0, 1000), "v": scale(0, 1000)}),
            dp("countdown_1", "Integer", 26, scale(0, 86400, unit="s")),
        ],
        {"switch_led": True, "work_mode": "white", "bright_value_v2": 1000,
         "temp_value_v2": 0, "colour_data_v2": '{"h":0,"s":1000,"v":1000}'},
    ),
    "bf00000000000dimmer1": (
        "Feit Dimmer", "fedcba9876543210", "tgq",
        [
            dp("switch_led_1", "Boolean", 1),
            dp("bright_value_1", "Integer", 2, scale(10, 1000)),
        ],
        {"switch_led_1": True, "bright_value_1": 1000},
    ),
    "bf000000000gatewaysub": (
        "Sub Sensor", "", "mcs",
        [dp("doorcontact_state", "Boolean", 1, ro=True), dp("battery_percentage", "Integer", 2, scale(0, 100, unit="%"), ro=True)],
        {"doorcontact_state": True, "battery_percentage": 77},
    ),
}  # fmt: skip


def check():
    mode = json.loads(CONTROL.read_text())["mode"] if CONTROL.exists() else "ok"
    if mode == "down":
        raise OSError("network unreachable")
    if mode == "auth":
        raise Exception("network error:(-9999999) sign invalid")


def describe(dev_id):
    name, key, category, _, status = DEVICES[dev_id]
    return {
        "id": dev_id, "name": name, "local_key": key, "category": category,
        "product_id": "pid", "product_name": name + " product", "sub": not key,
        "online": True, "status": [{"code": c, "value": v} for c, v in status.items()],
    }  # fmt: skip


def get(self, path, params=None):
    check()
    result = None
    if path.endswith("/homes"):
        result = [{"ownerId": 1, "name": "Home"}]
    elif path.endswith("/home/devices"):
        result = [describe(i) for i in DEVICES]
    elif path.endswith("/devices/detail"):
        result = [describe(i) for i in params["devIds"].split(",")]
    elif path.endswith("/specifications"):
        dps = DEVICES[path.split("/")[-2]][3]
        items = [{"code": c, "type": t, "values": v, "ro": ro} for c, t, _, v, _, ro in dps]
        for item in items:
            item["name"] = item["desc"] = ""
        result = {
            "functions": [{k: v for k, v in i.items() if k != "ro"} for i in items if not i["ro"]],
            "status": [{k: v for k, v in i.items() if k != "ro"} for i in items],
        }
    elif path.endswith("/status"):
        dps = DEVICES[path.split("/")[-2]][3]
        result = {
            "productKey": "pid",
            "dpStatusRelationDTOS": [
                {"dpId": i, "dpCode": c, "statusCode": c, "supportLocal": True,
                 "valueConvert": "default", "statusFormat": "", "valueDesc": v,
                 "valueType": t, "enumMappingMap": e}
                for c, t, i, v, e, _ in dps
            ],
        }  # fmt: skip
    return {"success": result is not None, "result": result}


def post(self, path, params=None, body=None):
    check()
    if path.endswith("/commands"):
        dev_id = path.split("/")[-2]
        with COMMANDS.open("a") as log:
            log.write(json.dumps({"id": dev_id, **body}) + "\n")
        for command in body["commands"]:
            DEVICES[dev_id][4][command["code"]] = command["value"]
    return {"success": True}


class FakeMQ:
    def __init__(self, *args):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def add_message_listener(self, listener):
        pass


def login_result(self, token, client_id, user_code):
    marker = Path("/tmp/scanned")
    if not marker.exists():
        return False, {"success": False, "msg": "not scanned"}
    return True, {
        "t": 1, "uid": "uid1", "expire_time": 7200, "access_token": "a",
        "refresh_token": "r", "terminal_id": "t", "endpoint": "https://invalid.invalid",
        "username": "test user",
    }  # fmt: skip


api.CustomerApi.get = get
api.CustomerApi.post = post
manager.SharingMQ = FakeMQ
user.LoginControl.qr_code = lambda *args: {"success": True, "result": {"qrcode": "Q"}}
user.LoginControl.login_result = login_result
api.CustomerApi.refresh_access_token_if_need = lambda self: None

if __name__ == "__main__":
    from homeassistant.__main__ import main

    sys.argv = ["hass", "-c", "/work/config"]
    sys.exit(main())
