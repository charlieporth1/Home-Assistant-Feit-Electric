import json

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fake_device import ecb
from feit.discovery import UDP_KEY, Discovery, decode_broadcast

INFO = {"gwId": "bf1", "ip": "1.2.3.4", "version": "3.4"}


def test_decodes_all_broadcast_kinds():
    raw = json.dumps(INFO).encode()
    wrap = lambda body: b"\0" * 20 + body + b"\0" * 8
    assert decode_broadcast(wrap(raw)) == INFO
    assert decode_broadcast(wrap(ecb(UDP_KEY, raw, True))) == INFO
    head = b"\0\0" + b"\0" * 4 + b"\0\0\0\x13"
    length = 12 + 4 + len(raw) + 16
    aad = head + length.to_bytes(4, "big")
    iv = b"i" * 12
    sealed = AESGCM(UDP_KEY).encrypt(iv, b"\0" * 4 + raw, aad)
    packet = b"\0\0\x66\x99" + aad + iv + sealed + b"\0\0\x99\x66"
    assert decode_broadcast(packet) == INFO


def test_ignores_junk():
    discovery = Discovery()
    for junk in (b"", b"x", b"\0" * 64, b"\0\0\x66\x99" + b"\1" * 80, b"x" * 999):
        discovery.datagram_received(junk, ("1.2.3.4", 1))
    assert not discovery.found
