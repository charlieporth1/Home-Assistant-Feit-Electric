"""End-to-end check against a running test instance (see README, "Tests")."""

import json
from pathlib import Path
import socket
import time

import requests

URL = "http://127.0.0.1:8123"
BULB, DIMMER, PLUG = "light.feit_bulb", "light.feit_dimmer", "switch.desk_plug"
session = requests.Session()


def login():
    reply = session.post(f"{URL}/api/onboarding/users", json={
        "client_id": URL + "/", "name": "t", "username": "t", "password": "test-only",
        "language": "en"}).json()  # fmt: skip
    token = session.post(f"{URL}/auth/token", data={
        "client_id": URL + "/", "grant_type": "authorization_code",
        "code": reply["auth_code"]}).json()["access_token"]  # fmt: skip
    session.headers["Authorization"] = f"Bearer {token}"


def call(method, path, body=None, ok=True):
    reply = session.request(method, URL + path, json=body)
    assert not ok or reply.ok, f"{path}: {reply.status_code} {reply.text}"
    return reply.json()


def flow(path, *steps):
    result = call("POST", path, steps[0])
    for step in steps[1:]:
        result = call("POST", f"{path}/{result['flow_id']}", step)
    return result


def device(name, **request):
    with socket.create_connection(("127.0.0.1", 9900)) as conn:
        conn.sendall(json.dumps({"device": name, **request}).encode() + b"\n")
        return json.loads(conn.makefile().readline())


def state(entity):
    return call("GET", f"/api/states/{entity}")


def wait(check, what, timeout=25):
    end = time.monotonic() + timeout
    while True:
        try:
            if check():
                print("ok  ", what, flush=True)
                return
        except (AssertionError, KeyError):
            pass
        if time.monotonic() > end:
            raise SystemExit(f"FAIL {what}")
        time.sleep(0.2)


def expect(condition, what):
    if not condition:
        raise SystemExit(f"FAIL {what}")
    print("ok  ", what, flush=True)


def service(domain, name, ok=True, **data):
    return call("POST", f"/api/services/{domain}/{name}", data, ok)


def cloud(mode):
    Path("/tmp/cloud.json").write_text(json.dumps({"mode": mode}))


def cloud_commands():
    log = Path("/tmp/cloud_commands.jsonl")
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def set_mode(entry, mode, cloud_devices=()):
    result = flow("/api/config/config_entries/options/flow", {"handler": entry},
                  {"next_step_id": "settings"},
                  {"mode": mode, "cloud_devices": list(cloud_devices), "poll_interval": 30})  # fmt: skip
    expect(result["type"] == "create_entry", f"options: mode {mode}")
    time.sleep(2)


def main():
    login()
    flows = "/api/config/config_entries/flow"
    start = {"handler": "feit_electric"}

    # One device, no account
    form = {"name": "Desk Plug", "device_id": "bf000000000000plug1", "version": "auto",
            "type": "auto", "host": "127.0.0.13"}  # fmt: skip
    manual = {"next_step_id": "manual"}
    bad = flow(flows, start, manual, {**form, "local_key": "short"})
    expect(bad["errors"] == {"local_key": "bad_key"}, "manual: short key is refused")
    again = f"{flows}/{bad['flow_id']}"
    wrong = call("POST", again, {**form, "local_key": "x" * 16, "version": "3.3"})
    expect(wrong["errors"] == {"base": "cannot_connect"}, "manual: wrong key is refused")
    made = call("POST", again, {**form, "local_key": "aaaabbbbccccdddd"})
    expect(made["type"] == "create_entry", "manual: entry created")
    wait(lambda: state(PLUG)["state"] == "on", "plug: state read")
    readings = [state(f"sensor.desk_plug_{x}")["state"] for x in ("power", "voltage", "current")]
    expect([float(x) for x in readings] == [14.4, 120.3, 120], f"plug: meter {readings}")
    service("switch", "turn_off", entity_id=PLUG)
    expect(device("plug")["dps"]["1"] is False, "plug: turned off")
    expect(not cloud_commands(), "plug: no cloud traffic")

    # Account
    account = {"next_step_id": "account"}
    form = flow(flows, start, account, {"user_code": "abc"}, {})
    expect(form["errors"] == {"base": "login_failed"}, "account: submit before scanning")
    Path("/tmp/scanned").touch()
    form = call("POST", f"{flows}/{form['flow_id']}", {})
    expect(form["step_id"] == "devices", "account: devices listed after scanning")
    ids = ["bf0000000000000bulb1", "bf00000000000dimmer1", "bf000000000gatewaysub"]
    made = call("POST", f"{flows}/{form['flow_id']}", {"mode": "local", "devices": ids})
    expect(made["type"] == "create_entry", "account: entry created")
    entry = made["result"]["entry_id"]

    # Local, with the cloud gone
    cloud("down")
    call("POST", f"/api/config/config_entries/entry/{entry}/reload")
    wait(lambda: state(BULB)["state"] == "on", "local: bulb found by discovery, cloud down")
    wait(lambda: state(DIMMER)["state"] == "off", "local: 3.4 dimmer")
    expect(state("sensor.feit_bulb_connection")["state"] == "local", "local: connection sensor")
    service("light", "turn_on", entity_id=BULB, hs_color=[120, 100], brightness=128)
    dps = device("bulb")["dps"]
    expect(dps["21"] == "colour" and dps["24"].startswith("007803e8"), f"local: color {dps}")
    now = state(BULB)["attributes"]
    expect(now["color_mode"] == "hs" and abs(now["brightness"] - 128) < 2, "local: color state")
    service("light", "turn_on", entity_id=BULB, color_temp_kelvin=6500, brightness=255)
    dps = device("bulb")["dps"]
    expect((dps["21"], dps["22"], dps["23"]) == ("white", 1000, 1000), "local: white")
    service("light", "turn_on", entity_id=DIMMER, brightness=255)
    expect(device("dimmer")["dps"] == {"1": True, "2": 1000}, "local: dimmer level")
    device("bulb", push={"20": False})
    wait(lambda: state(BULB)["state"] == "off", "local: change at the device is pushed", 2)
    expect(not cloud_commands(), "local: no cloud traffic")

    # Cloud
    cloud("ok")
    set_mode(entry, "cloud")
    wait(lambda: state("sensor.feit_bulb_connection")["state"] == "cloud", "cloud: connected")
    wait(lambda: state("binary_sensor.sub_sensor_door")["state"] == "on", "cloud: gateway device")
    before = len(device("bulb")["commands"])
    for _ in range(2):
        service("light", "turn_on", entity_id=BULB, hs_color=[240, 100], brightness=255)
    sent = cloud_commands()
    expect(len(sent) == 2 and len(device("bulb")["commands"]) == before, f"cloud: sent {sent[0]}")

    # Local for all but one device
    set_mode(entry, "local", [ids[1]])
    wait(lambda: state("sensor.feit_dimmer_connection")["state"] == "cloud", "mixed: dimmer by cloud")
    wait(lambda: state("sensor.feit_bulb_connection")["state"] == "local", "mixed: bulb by LAN")

    # Automatic
    set_mode(entry, "auto")
    wait(lambda: state("sensor.feit_bulb_connection")["state"] == "local", "auto: prefers LAN")
    device("bulb", close=True)
    wait(lambda: state("sensor.feit_bulb_connection")["state"] == "cloud", "auto: falls back")
    count = len(cloud_commands())
    service("light", "turn_off", entity_id=BULB)
    expect(len(cloud_commands()) == count + 1, "auto: command sent by cloud")
    set_mode(entry, "local")
    wait(lambda: state(BULB)["state"] == "unavailable", "local: unreachable is unavailable")

    # Refresh, login expiry, diagnostics, removal
    options = "/api/config/config_entries/options/flow"
    form = flow(options, {"handler": entry}, {"next_step_id": "refresh"})
    expect(form["step_id"] == "choose", "refresh: devices listed")
    done = call("POST", f"{options}/{form['flow_id']}", {"devices": ids[:2]})
    expect(done["reason"] == "saved", "refresh: saved")
    wait(lambda: session.get(f"{URL}/api/states/binary_sensor.sub_sensor_door").status_code == 404,
         "refresh: deselected device removed")  # fmt: skip
    form = flow(options, {"handler": entry}, {"next_step_id": "device"}, {"device": ids[1]})
    done = call("POST", f"{options}/{form['flow_id']}", {"host": "127.0.0.12", "version": "3.4"})
    expect(done["reason"] == "saved", "address: saved")
    wait(lambda: state(DIMMER)["state"] == "on", "address: dimmer works at a fixed address")
    text = json.dumps(call("GET", f"/api/diagnostics/config_entry/{entry}"))
    secrets = ("fedcba9876543210", "0123456789abcdef", "refresh_token\": \"r\"")
    expect(not any(s in text for s in secrets), "diagnostics: no secrets")
    cloud("auth")
    set_mode(entry, "cloud")

    def reauth():
        entries = call("GET", "/api/config/config_entries/entry")
        return next(e for e in entries if e["entry_id"] == entry)["state"] == "setup_error"

    wait(reauth, "cloud: expired login is reported")
    cloud("ok")
    call("DELETE", f"/api/config/config_entries/entry/{entry}")
    print("all passed")


if __name__ == "__main__":
    main()
