# Local Setup Guide (Feit Electric for Home Assistant)

This guide covers setting up the integration in **local (LAN) mode**, which is the
working path for Feit Electric devices. The cloud / account sign-in does **not**
work with Feit hardware (see [Why cloud login fails](#why-cloud-login-fails)), so
everything here is built around supplying each device's **local key** directly.

Local control is confirmed working against real Feit bulbs: LAN discovery, local
keys, on/off, brightness, white temperature, and RGB color (including the
**Color Cycle** effect) all function without any cloud connection.

---

## What you need per device

| Item | Example | Notes |
| --- | --- | --- |
| Device ID | `ebf1f5166380c854a8kcrq` | Tuya device/gateway ID (22 chars) |
| Local key | 16-character string | The per-device secret used for LAN control |
| Protocol version | `3.3`, `3.4`, `3.5` | Reported by the device during discovery |
| IP address | `192.168.14.176` | Optional — discovery can find it |

The device ID, version, and IP can all be read from the network with discovery.
Only the **local key** is secret and has to be obtained.

---

## Step 1 — Find your devices on the LAN

Feit/Tuya devices broadcast their ID and protocol version on UDP 6666/6667. You can
list them without any key. **Run this on a machine on the same subnet as the bulbs**
— broadcasts don't cross subnets or VLANs, so the Home Assistant host is usually the
right place:

```bash
python3 -m pip install tinytuya
python3 -c "import tinytuya, json; print(json.dumps(tinytuya.deviceScan(False, 6), indent=2))"
```

If Home Assistant runs in Docker, run it inside the container so it uses the same
network view the integration has:

```bash
docker exec home-assistant python3 -c "import tinytuya, json; print(json.dumps(tinytuya.deviceScan(False, 6), indent=2))"
```

Each entry shows the device's IP, its `gwId`/`id`, and its `version`:

```json
"192.168.14.176": { "ip": "192.168.14.176", "gwId": "ebf1f5166380c854a8kcrq", "version": "3.4" }
```

Write down, for every bulb you want to add, its **ID** (`gwId`), its **version**, and
its **IP**. Tips:

- If a device is missing, it may be on a different VLAN, asleep (battery sensors), or
  behind a gateway — those need the cloud and won't appear here.
- The IP is only needed if auto-discovery later fails; the integration can find most
  devices on its own, so recording it is optional but handy.
- A device still paired to the Feit app will show up here; you do **not** need to
  unpair it to read its ID and version.

---

## Step 2 — Get each device's local key

Feit Electric devices do **not** support the usual cloud key-retrieval methods:

- **`tinytuya wizard` does not work** for Feit devices. The wizard pulls keys from the
  Tuya IoT cloud, which requires a Smart Life / Tuya Smart account with the devices
  linked to it. Feit devices will not pair into such an account, and the Feit app's
  QR sign-in cannot authorize the Home Assistant / Smart Life login (it fails with
  *"please use the designated app to scan the code to log in"*). So the cloud API
  route is a dead end for this hardware.

- **Obtaining the key therefore requires capturing it from the device's own traffic.**
  The keys are exchanged between the Feit app and the Tuya backend over HTTPS. This
  guide does **not** document how to intercept or decrypt that traffic — that involves
  defeating the app's transport security, which is out of scope here. If you already
  have, or can produce on your own, a capture of that exchange (for example a Charles
  Proxy session or a `.pcap`/flow export), the `local_key` values appear in the decoded
  request/response bodies, and they can be loaded into the integration as described
  below.

- **If you have a key from another source** (a device you previously extracted, a key a
  tool already produced, or a capture you made), skip straight to Step 3.

> If you capture the traffic yourself and save the decoded flow (for example a HAR or
> Charles `.chlsj`/JSON export), the repo includes a parser that pulls the `local_key`
> for each device ID out of the bodies — see below. Keep that file private; it contains
> the secrets for your devices.

### Parsing a capture you produced

`tools/extract_local_keys.py` reads a file **you already have** that contains the
decoded request/response bodies (HAR, Charles session saved as JSON/`.chlsj`, or any
text/JSON dump). It does not capture or intercept anything itself — it just scans the
bodies for device records and prints the `id → local_key` pairs:

```bash
python3 -I tools/extract_local_keys.py my-capture.har
# or JSON output you can save:
python3 -I tools/extract_local_keys.py my-capture.chlsj --json > keys.json
```

Example output:

```
DEVICE ID               LOCAL KEY         VERSION  NAME
eb5e07da2e855551e4z160  <16-char key>     3.4      Rack #3
ebf1f5166380c854a8kcrq  <16-char key>     3.4      Rack #1 Part 2
```

Run it with `python3 -I` so the interpreter doesn't load anything from the capture
file's directory. If it prints "No device id / local_key pairs found", the file holds
only raw encrypted TLS, not the decoded bodies — the keys aren't recoverable from that.

Take each `DEVICE ID` / `LOCAL KEY` pair into [Step 3](#step-3--add-the-device-in-home-assistant).

---

## Step 3 — Add the device in Home Assistant

1. Go to **Settings → Devices & services → Add integration → Feit Electric**.
2. Choose **One device, using its local key**.
3. Enter:
   - the **device ID** from Step 1,
   - the **16-character local key** from Step 2,
   - (optional) the **IP address** — leave it empty to let discovery find the device.
4. Submit. The device ID dropdown is prefilled with IDs seen on your network, so you
   can usually pick rather than type the ID.
5. Repeat for each device.

The saved key is stored in Home Assistant's `.storage` folder (unencrypted, as with
other integrations). It keeps working even if the internet or cloud is down.

---

## Step 4 — Verify

1. **Connection sensor:** each device gets a **Connection** sensor. In local mode it
   should read `local`. If it reads `offline`, the key or version is wrong, the device
   is on another subnet, or discovery couldn't find its IP — set the IP explicitly
   (Step 3) and recheck.
2. **Basic control:** toggle the light/switch from the dashboard and confirm the
   device reacts. Try brightness and, on a tunable bulb, white temperature.
3. **Color (color bulbs only):** set a color from the light card. Only bulbs that
   expose a color data point support this; tunable-white bulbs won't show a color
   wheel.
4. **Color Cycle effect:** set a color bulb to the **Color Cycle** effect, or call the
   service:

   ```yaml
   action: feit_electric.color_cycle
   target:
     entity_id: light.your_color_bulb
   data:
     seconds: 20
   ```

   Stop it with `feit_electric.stop_color_cycle` or by turning the light off. Pointing
   the service at several color bulbs in one call cycles them **in sync** off one
   shared timer.

### If a device won't come online

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Connection shows `offline` | Wrong local key | Re-check the 16-char key from Step 2 |
| Works then drops out | Wrong protocol version | Try the version from the scan (3.3 / 3.4 / 3.5) |
| Never discovered | Different subnet/VLAN | Set the IP explicitly, or move it onto the HA subnet |
| Control is erratic | Two apps connected at once | Tuya bulbs allow one LAN session; close other tools |

---

## Why cloud login fails

Feit Electric's Wi-Fi devices are Tuya OEM hardware, but the **Feit app** is a Tuya
OEM app with its own branding and backend scope. The integration's account setup uses
the same QR sign-in that Home Assistant's built-in Tuya integration uses, which is
served by the **Smart Life / Tuya Smart** apps. The Feit app cannot approve that login,
and Feit devices cannot be moved into a Smart Life / Tuya Smart or Tuya developer
account (re-pairing a device to another app means resetting it). As a result:

- **Cloud only** and **Automatic** modes are non-functional for Feit devices.
- The **account-based** setup ("sign in once, fetch all keys") does not complete.
- **Local mode with per-device keys is the supported path**, and the one this guide
  describes.

If a future Feit app or firmware change makes the account login usable, the
account-based setup in the main README would become an easier alternative.
