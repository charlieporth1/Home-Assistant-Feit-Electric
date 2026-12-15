"""LAN connection to one device. No Home Assistant imports.

tinytuya is blocking, so each device gets one thread that owns its socket. The
thread sleeps in select() until the device pushes a change, a command is
queued, or a heartbeat or poll is due.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
import logging
import queue
import select
import socket
import threading
import time
from typing import Any

import tinytuya

_LOGGER = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 9
DEAD_SECONDS = 30
MAX_BACKOFF = 60
PROBE_VERSIONS = ["3.3", "3.4", "3.5", "3.1"]
ERR_JSON = "900"
ERR_PAYLOAD = "904"
METER_DPS = [18, 19, 20]


class LocalError(Exception):
    """The device could not be reached or refused a command."""


def _check(result: Any) -> dict[str, Any]:
    """Return reported data points, raising on a tinytuya error."""
    if not isinstance(result, dict):
        return {}
    if "Err" in result:
        if result["Err"] == ERR_JSON and not result.get("Payload"):
            return {}  # how tinytuya reports a 3.4/3.5 acknowledgement without data
        raise LocalError(f"{result.get('Error')} (code {result['Err']})")
    dps = result.get("dps")
    if not isinstance(dps, dict) and isinstance(result.get("data"), dict):
        dps = result["data"].get("dps")
    return dps if isinstance(dps, dict) else {}


def open_device(dev_id: str, host: str, key: str, version: str) -> Any:
    """Create a tinytuya device with a persistent connection."""
    device = tinytuya.Device(
        dev_id,
        address=host,
        local_key=key,
        version=float(version),
        persist=True,
        connection_timeout=4,
        connection_retry_limit=1,
        connection_retry_delay=1,
    )
    # Never send a command twice: a late repeat could undo a newer one. Set as an
    # attribute because older tinytuya releases do not take it as an argument.
    device.sendRetryLimit = 0
    return device


def probe(
    dev_id: str, host: str, key: str, versions: list[str]
) -> tuple[str, dict[str, Any]]:
    """Return the protocol version that works and the current data points."""
    error: Exception = LocalError("No protocol version worked")
    for version in versions:
        device = open_device(dev_id, host, key, version)
        try:
            if dps := _check(device.status()):
                return version, dps
        except (LocalError, OSError, ValueError) as err:
            error = err
        finally:
            device.close()
    raise LocalError(str(error))


class LocalClient:
    """Keeps one device connected and passes on its state.

    Callbacks run in the worker thread.
    """

    def __init__(
        self,
        dev_id: str,
        key: str,
        on_state: Callable[[dict[str, Any]], None],
        on_connection: Callable[[bool, str | None], None],
        *,
        host: str | None = None,
        version: str | None = None,
        poll_interval: float = 30,
        metered: bool = False,
    ) -> None:
        self.dev_id = dev_id
        self.connected = False
        self.last_error: str | None = None
        self.host = host
        self.version = version
        self._key = key
        self._fixed_version = version is not None
        self._on_state = on_state
        self._on_connection = on_connection
        self._poll_interval = poll_interval
        self._metered = metered
        self._probe_index = 0
        self._commands: queue.SimpleQueue[tuple[dict[str, Any], Future]] = (
            queue.SimpleQueue()
        )
        self._stopping = threading.Event()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._thread = threading.Thread(
            target=self._run, name=f"feit_electric {dev_id}", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread. Blocking."""
        self._stopping.set()
        self._wake()
        if self._thread.is_alive():
            self._thread.join(15)
        if not self._thread.is_alive():
            self._wake_r.close()
            self._wake_w.close()

    def set_address(self, host: str, version: str | None) -> None:
        """Use a newly discovered address. Ignored while connected."""
        if self.connected:
            return
        changed = host != self.host
        self.host = host
        if version and not self._fixed_version:
            changed = changed or version != self.version
            self.version = version
        if changed:
            self._wake()

    def send(self, dps: dict[str, Any]) -> Future:
        """Queue a command. The future completes once the device accepted it."""
        future: Future = Future()
        if not self.connected or self._stopping.is_set():
            future.set_exception(LocalError("Not connected"))
            return future
        self._commands.put((dps, future))
        self._wake()
        return future

    def _wake(self) -> None:
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass

    def _drain_wake(self) -> None:
        try:
            while self._wake_r.recv(64):
                pass
        except OSError:
            pass

    def _set_connected(self, connected: bool, error: str | None = None) -> None:
        if connected != self.connected or error != self.last_error:
            self.connected = connected
            self.last_error = error
            self._on_connection(connected, error)

    def _run(self) -> None:
        backoff = 2
        while not self._stopping.is_set():
            if not self.host:
                self._wait(MAX_BACKOFF)
                continue
            was_connected = False
            device = None
            version = self.version or PROBE_VERSIONS[self._probe_index]
            try:
                device = open_device(self.dev_id, self.host, self._key, version)
                self._session(device)
            except Exception as err:  # noqa: BLE001 - the thread must survive
                was_connected = self.connected
                _LOGGER.debug("%s: connection lost: %s", self.dev_id, err)
                self._set_connected(False, str(err))
                if self.version is None:
                    self._probe_index = (self._probe_index + 1) % len(PROBE_VERSIONS)
            finally:
                self._fail_pending()
                if device is not None:
                    device.close()
            if not self._stopping.is_set():
                backoff = 2 if was_connected else min(backoff * 2, MAX_BACKOFF)
                self._wait(backoff)
        self._set_connected(False, None)
        self._fail_pending()

    def _wait(self, seconds: float) -> None:
        select.select([self._wake_r], [], [], seconds)
        self._drain_wake()

    def _fail_pending(self) -> None:
        while True:
            try:
                _, future = self._commands.get_nowait()
            except queue.Empty:
                return
            if not future.done():
                future.set_exception(LocalError("Connection lost"))

    def _session(self, device: Any) -> None:
        """Serve one connection until it fails or the client stops."""
        dps = _check(device.status())
        if not dps:
            raise LocalError("Device reported no state")
        # Otherwise tinytuya answers every empty reply (such as a heartbeat's) by
        # blocking until another message arrives, which would delay commands
        device.set_retry(False)
        self._set_connected(True)
        self._on_state(dps)
        last_rx = last_beat = last_poll = time.monotonic()

        while not self._stopping.is_set():
            sock = device.socket
            if sock is None:
                raise LocalError("Connection closed")
            now = time.monotonic()
            due = min(last_beat + HEARTBEAT_SECONDS, last_poll + self._poll_interval)
            readable, _, _ = select.select(
                [sock, self._wake_r], [], [], max(0.0, due - now)
            )
            now = time.monotonic()

            if self._wake_r in readable:
                self._drain_wake()
                if self._run_commands(device):
                    last_rx = time.monotonic()
                continue  # the socket may have been read by the command
            if sock in readable:
                if not sock.recv(1, socket.MSG_PEEK):
                    raise LocalError("Closed by device")
                message = device.receive()
                if isinstance(message, dict) and message.get("Err") == ERR_PAYLOAD:
                    _LOGGER.debug("%s: skipped an unreadable message", self.dev_id)
                elif dps := _check(message):
                    self._on_state(dps)
                last_rx = now
            if now - last_rx > DEAD_SECONDS:
                raise LocalError("No answer to heartbeats")
            if now - last_beat >= HEARTBEAT_SECONDS:
                device.heartbeat(nowait=True)
                last_beat = now
            if now - last_poll >= self._poll_interval:
                if self._metered:  # plugs only measure when asked to
                    device.updatedps(METER_DPS, nowait=True)
                device.status(nowait=True)
                last_poll = now

    def _run_commands(self, device: Any) -> bool:
        sent = False
        while True:
            try:
                dps, future = self._commands.get_nowait()
            except queue.Empty:
                return sent
            try:
                reported = _check(device.set_multiple_values(dps))
            except Exception as err:
                future.set_exception(LocalError(str(err)))
                raise
            # Report what was set: not every device echoes a command
            self._on_state({**dps, **reported})
            future.set_result(None)
            sent = True
