"""A simulated Tuya LAN device that speaks protocol 3.3 or 3.4.

Run it directly to serve devices for a Home Assistant test instance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import struct
import threading
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PREFIX, SUFFIX = 0x55AA, 0xAA55


def ecb(key: bytes, data: bytes, encrypt: bool, pad: bool = True) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    if encrypt:
        if pad:
            fill = 16 - len(data) % 16
            data += bytes([fill]) * fill
        enc = cipher.encryptor()
        return enc.update(data) + enc.finalize()
    dec = cipher.decryptor()
    out = dec.update(data) + dec.finalize()
    return out[: -out[-1]] if pad else out


class FakeDevice:
    """Serves one device on a TCP port."""

    def __init__(self, key: str, dps: dict, version="3.3", host="127.0.0.1", port=6668):
        self.key = key.encode()
        self.dps = dict(dps)
        self.version = version
        self.commands: list[dict] = []
        self.sessions: list[tuple[socket.socket, bytes]] = []
        self.server = socket.create_server((host, port))
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        # shutdown() wakes the blocked accept(); close() alone would not
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()
        self.drop()

    def drop(self) -> None:
        for conn, _ in list(self.sessions):
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def push(self, dps: dict) -> None:
        """Change state at the device, as if a wall button was pressed."""
        self.dps.update(dps)
        for conn, key in list(self.sessions):
            self._send_status(conn, key, dps)

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _send(self, conn, key, cmd, payload: bytes, seq=0) -> None:
        body = b"\0\0\0\0" + payload
        tail = 36 if self.version == "3.4" else 8
        head = struct.pack(">IIII", PREFIX, seq, cmd, len(body) + tail)
        if self.version == "3.4":
            check = hmac.new(key, head + body, hashlib.sha256).digest()
        else:
            import binascii

            check = struct.pack(">I", binascii.crc32(head + body))
        conn.sendall(head + body + check + struct.pack(">I", SUFFIX))

    def _empty(self, key) -> bytes:
        return ecb(key, b"", True) if self.version == "3.4" else b""

    def _send_status(self, conn, key, dps) -> None:
        header = self.version.encode() + b"\0" * 12
        if self.version == "3.4":
            data = header + json.dumps({"protocol": 4, "data": {"dps": dps}}).encode()
            self._send(conn, key, 8, ecb(key, data, True))
        else:
            data = header + ecb(key, json.dumps({"dps": dps}).encode(), True)
            self._send(conn, key, 8, data)

    def _serve(self, conn: socket.socket) -> None:
        stream = conn.makefile("rb")
        key = self.key
        session = None
        nonce = os.urandom(16)
        client_nonce = b""
        if self.version == "3.3":
            session = (conn, key)
            self.sessions.append(session)
        try:
            while len(head := stream.read(16)) == 16:
                _, seq, cmd, length = struct.unpack(">IIII", head)
                body = stream.read(length)
                if self.version == "3.4":
                    good = hmac.new(key, head + body[:-36], hashlib.sha256).digest()
                    if good != body[-36:-4]:
                        return
                    data = ecb(key, body[:-36], False)
                else:
                    data = body[:-8]
                    if data.startswith(b"3.3"):
                        data = data[15:]
                    try:
                        data = ecb(key, data, False) if data else b""
                        if data:
                            json.loads(data)
                    except ValueError:
                        return  # wrong key: real devices hang up as well

                if cmd == 3:
                    client_nonce = data
                    reply = nonce + hmac.new(key, data, hashlib.sha256).digest()
                    self._send(conn, key, 4, ecb(key, reply, True), seq)
                elif cmd == 5:
                    assert data == hmac.new(key, nonce, hashlib.sha256).digest()
                    mixed = bytes(a ^ b for a, b in zip(client_nonce, nonce))
                    key = ecb(key, mixed, True, pad=False)
                    session = (conn, key)
                    self.sessions.append(session)
                elif cmd == 9:
                    self._send(conn, key, 9, self._empty(key), seq)
                elif cmd in (10, 16):
                    state = json.dumps({"dps": self.dps}).encode()
                    self._send(conn, key, cmd, ecb(key, state, True), seq)
                elif cmd in (7, 13):
                    if data.startswith(b"3.4"):
                        data = data[15:]
                    message = json.loads(data)
                    dps = message.get("dps") or message["data"]["dps"]
                    self.commands.append(dps)
                    self.dps.update(dps)
                    self._send(conn, key, cmd, self._empty(key), seq)
                    self._send_status(conn, key, dps)
        except OSError:
            pass
        finally:
            if session in self.sessions:
                self.sessions.remove(session)
            stream.close()
            conn.close()


def announce(devices: dict[str, tuple[str, str, str]]) -> None:
    """Broadcast like real devices do, but on the loopback interface."""
    udp_key = hashlib.md5(b"yGAdlopoPVldABfn").digest()
    while True:
        for host, dev_id, version in devices.values():
            info = {"gwId": dev_id, "ip": host, "version": version}
            body = ecb(udp_key, json.dumps(info).encode(), True)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind((host, 0))
                sock.sendto(b"\0" * 20 + body + b"\0" * 8, ("127.0.0.1", 6667))
        time.sleep(2)


def main() -> None:
    """Serve a bulb, a dimmer and a plug, controlled by lines on stdin."""
    devices = {
        "bulb": FakeDevice(
            "0123456789abcdef",
            {"20": True, "21": "white", "22": 500, "23": 500,
             "24": "007803e803e8", "25": "", "26": 0},
            host="127.0.0.11",
        ),
        "dimmer": FakeDevice(
            "fedcba9876543210", {"1": False, "2": 10}, "3.4", host="127.0.0.12"
        ),
        "plug": FakeDevice(
            "aaaabbbbccccdddd",
            {"1": True, "9": 0, "18": 120, "19": 144, "20": 1203},
            host="127.0.0.13",
        ),
    }  # fmt: skip
    announced = {
        "bulb": ("127.0.0.11", "bf0000000000000bulb1", "3.3"),
        "dimmer": ("127.0.0.12", "bf00000000000dimmer1", "3.4"),
    }
    threading.Thread(target=announce, args=(announced,), daemon=True).start()
    server = socket.create_server(("127.0.0.1", 9900))
    while True:
        conn, _ = server.accept()
        with conn, conn.makefile("rw") as stream:
            request = json.loads(stream.readline())
            device = devices[request["device"]]
            if "push" in request:
                device.push(request["push"])
            if request.get("close"):
                device.close()
            stream.write(
                json.dumps({"dps": device.dps, "commands": device.commands}) + "\n"
            )
            stream.flush()


if __name__ == "__main__":
    main()
