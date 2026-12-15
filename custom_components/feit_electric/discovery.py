"""Find devices on the LAN from the UDP broadcasts they send."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import socket
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .const import LOGGER

# 6666: plain (3.1), 6667: encrypted (3.2 to 3.4), 7000: protocol 3.5
PORTS = (6666, 6667, 7000)
UDP_KEY = hashlib.md5(b"yGAdlopoPVldABfn").digest()  # fixed, public Tuya key


@dataclass(frozen=True)
class Found:
    """A device seen on the LAN."""

    id: str
    host: str
    version: str


def decode_broadcast(data: bytes) -> dict[str, Any] | None:
    """Decode a broadcast, or return None if it is not one."""
    try:
        if data[:4] == b"\x00\x00\x66\x99":
            length = int.from_bytes(data[14:18], "big")
            body = AESGCM(UDP_KEY).decrypt(
                data[18:30], data[30 : 18 + length], data[4:18]
            )
            body = body[body.index(b"{") :]
        else:
            body = data[20:-8]
            if not body.startswith(b"{"):
                aes = Cipher(algorithms.AES(UDP_KEY), modes.ECB()).decryptor()
                body = aes.update(body) + aes.finalize()
                body = body[: -body[-1]]
        result = json.loads(body)
    except (ValueError, IndexError, InvalidTag):
        return None
    return result if isinstance(result, dict) else None


class Discovery(asyncio.DatagramProtocol):
    """Listens on all discovery ports and remembers what it saw."""

    def __init__(self) -> None:
        self.found: dict[str, Found] = {}
        self._listeners: set[Callable[[Found], None]] = set()
        self._transports: list[asyncio.BaseTransport] = []

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        for port in PORTS:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                # Lets other Tuya integrations listen on the same port
                if hasattr(socket, "SO_REUSEPORT"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                sock.setblocking(False)
                sock.bind(("0.0.0.0", port))
                transport, _ = await loop.create_datagram_endpoint(
                    lambda: self, sock=sock
                )
            except OSError as err:
                sock.close()
                LOGGER.warning("Cannot listen for devices on UDP %s: %s", port, err)
                continue
            self._transports.append(transport)

    def stop(self) -> None:
        for transport in self._transports:
            transport.close()
        self._transports.clear()

    def subscribe(self, listener: Callable[[Found], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def connection_lost(self, exc: Exception | None) -> None:
        """Nothing to do; start() and stop() own the sockets."""

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        info = decode_broadcast(data)
        if not info or not isinstance(info.get("gwId"), str):
            return
        found = Found(info["gwId"], addr[0], str(info.get("version", "3.3")))
        self.found[found.id] = found
        for listener in list(self._listeners):
            listener(found)


def request_broadcast() -> None:
    """Ask protocol 3.5 devices to announce themselves. Blocking."""
    from tinytuya import scanner

    try:
        scanner.send_discovery_request()
    except Exception as err:  # noqa: BLE001 - best effort, library raises anything
        LOGGER.debug("Discovery request failed: %s", err)
