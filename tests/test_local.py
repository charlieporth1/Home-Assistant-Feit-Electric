"""LocalClient against a simulated device."""

import itertools
import time

import pytest

from fake_device import FakeDevice
from feit.local import LocalClient, LocalError, probe

KEY = "0123456789abcdef"
hosts = (f"127.0.1.{i}" for i in itertools.count(1))


def wait(condition, timeout=15):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


class Harness:
    def __init__(self, version, client_version="same", **kwargs):
        self.host = next(hosts)
        self.device = FakeDevice(KEY, {"20": False, "22": 10}, version, self.host)
        self.state, self.events = {}, []
        self.client = LocalClient(
            "bf00000000000000test",
            KEY,
            self.state.update,
            lambda ok, err: self.events.append(ok),
            host=self.host,
            version=version if client_version == "same" else client_version,
            **kwargs,
        )
        self.client.start()

    def close(self):
        self.client.stop()
        self.device.close()


@pytest.fixture(params=["3.3", "3.4"])
def harness(request):
    item = Harness(request.param)
    wait(lambda: item.client.connected)
    yield item
    item.close()


def test_state_command_and_push(harness):
    assert harness.state == {"20": False, "22": 10}
    start = time.monotonic()
    harness.client.send({"20": True, "22": 500}).result(5)
    assert time.monotonic() - start < 2
    assert harness.device.commands == [{"20": True, "22": 500}]
    assert harness.state == {"20": True, "22": 500}
    harness.device.push({"20": False})
    wait(lambda: harness.state["20"] is False, 2)


def test_survives_heartbeats_and_reconnects(harness):
    # Long enough for three heartbeats. No command may wait behind one.
    slowest = 0
    for i in range(56):
        start = time.monotonic()
        harness.client.send({"22": i}).result(5)
        slowest = max(slowest, time.monotonic() - start)
        time.sleep(0.5)
    assert slowest < 1
    assert harness.events == [True]
    harness.device.drop()
    wait(lambda: harness.events == [True, False])
    wait(lambda: harness.client.connected)
    harness.client.send({"20": True}).result(5)


def test_polling_finds_missed_changes():
    item = Harness("3.3", poll_interval=1)
    wait(lambda: item.client.connected)
    item.device.dps["22"] = 777
    wait(lambda: item.state["22"] == 777, 4)
    item.close()


def test_detects_version():
    item = Harness("3.4", client_version=None)
    wait(lambda: item.client.connected, 40)
    item.close()


def test_send_while_offline_fails_at_once():
    client = LocalClient("x" * 20, KEY, print, print)
    with pytest.raises(LocalError):
        client.send({"20": True}).result(1)


def test_probe():
    host = next(hosts)
    device = FakeDevice(KEY, {"1": True}, "3.4", host)
    assert probe("b" * 20, host, KEY, ["3.3", "3.4"]) == ("3.4", {"1": True})
    with pytest.raises(LocalError):
        probe("b" * 20, host, "wrongwrongwrong!", ["3.4"])
    device.close()
