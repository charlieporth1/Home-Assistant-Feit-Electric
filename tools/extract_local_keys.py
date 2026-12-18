#!/usr/bin/env python3
"""Extract Tuya/Feit device local keys from a capture file you have already produced.

This does NOT capture or intercept any traffic. It only reads a file you supply
that already contains decoded request/response bodies -- for example a HAR export,
a Charles session saved as JSON (.chlsj), or any text/JSON dump of the decoded
exchange between the app and the Tuya backend. The device records in those bodies
carry each device's id and its local key under keys such as "localKey" / "local_key".

Usage:
    python3 -I tools/extract_local_keys.py <capture-file> [<capture-file> ...]
    python3 -I tools/extract_local_keys.py session.har --json

Run with -I so the interpreter does not import anything from the capture's
directory. The capture file stays on your machine; nothing is sent anywhere.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

# Keys that hold the device id, in rough order of preference.
ID_KEYS = ("devId", "deviceId", "gwId", "id", "uuid")
# Keys that hold the 16-char local key.
KEY_KEYS = ("localKey", "local_key", "localkey")
NAME_KEYS = ("name", "deviceName", "productName")
VERSION_KEYS = ("version", "protocolVer", "pv", "bv")

LOCAL_KEY_RE = re.compile(r'^[A-Za-z0-9]{16}$')


def _walk(obj):
    """Yield every dict found anywhere in a nested JSON structure.

    HAR/Charles exports store each response body as a JSON *string*, so when a
    string looks like it carries a key we also parse it and walk the result.
    """
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)
    elif isinstance(obj, str):
        s = obj.strip()
        if s[:1] in ("{", "[") and ("localKey" in s or "local_key" in s):
            try:
                yield from _walk(json.loads(s))
            except (ValueError, RecursionError):
                pass


def _first(d: dict, keys) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    return None


def _records_from_json(data, found: dict) -> None:
    for d in _walk(data):
        key = _first(d, KEY_KEYS)
        if not key or not LOCAL_KEY_RE.match(key):
            continue
        dev_id = _first(d, ID_KEYS)
        if not dev_id:
            continue
        rec = found.setdefault(dev_id, {})
        rec["local_key"] = key
        name = _first(d, NAME_KEYS)
        if name:
            rec.setdefault("name", name)
        ver = _first(d, VERSION_KEYS)
        if ver:
            rec.setdefault("version", ver)


def _records_from_text(text: str, found: dict) -> None:
    """Fallback for files that are not valid JSON as a whole.

    HAR/Charles exports often embed the real JSON bodies as escaped strings. We
    (1) try to decode any embedded JSON strings, and (2) regex-scan for id/key
    pairs that sit close together in the raw text.
    """
    # (1) Pull out embedded JSON objects/arrays and parse each.
    for match in re.finditer(r'(\{.*?\}|\[.*?\])', text):
        chunk = match.group(0)
        if "localKey" not in chunk and "local_key" not in chunk:
            continue
        try:
            _records_from_json(json.loads(chunk), found)
        except (ValueError, RecursionError):
            continue

    # (2) Direct regex pairing within a short window.
    for m in re.finditer(
        r'"(?:devId|deviceId|gwId|id|uuid)"\s*:\s*"([A-Za-z0-9]{10,30})"'
        r'(?:(?!"local[_]?[Kk]ey").){0,400}?'
        r'"local[_]?[Kk]ey"\s*:\s*"([A-Za-z0-9]{16})"',
        text,
        re.DOTALL,
    ):
        dev_id, key = m.group(1), m.group(2)
        rec = found.setdefault(dev_id, {})
        rec.setdefault("local_key", key)


def extract(paths: list[str]) -> dict:
    found: dict[str, dict] = {}
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            print(f"! could not read {path}: {exc}", file=sys.stderr)
            continue
        try:
            _records_from_json(json.loads(text), found)
        except ValueError:
            pass  # not whole-file JSON; fall through to text scan
        _records_from_text(text, found)
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="capture file(s) you produced (HAR, .chlsj, JSON, text)")
    ap.add_argument("--json", action="store_true", help="print results as JSON")
    args = ap.parse_args()

    found = extract(args.files)
    if not found:
        print("No device id / local_key pairs found in the given file(s).",
              file=sys.stderr)
        print("The file must contain the decoded bodies (not raw encrypted TLS).",
              file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(found, indent=2, sort_keys=True))
    else:
        width = max(len(k) for k in found)
        print(f"{'DEVICE ID'.ljust(width)}  LOCAL KEY         VERSION  NAME")
        for dev_id in sorted(found):
            rec = found[dev_id]
            print(f"{dev_id.ljust(width)}  {rec.get('local_key','?'):<16}  "
                  f"{str(rec.get('version','')):<7}  {rec.get('name','')}")
    print(f"\n{len(found)} device(s). Keep these secret.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
