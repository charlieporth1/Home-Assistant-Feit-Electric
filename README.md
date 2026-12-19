# Feit Electric for Home Assistant

<img src="brand/icon.png" alt="Feit Electric integration icon" width="128" align="right">

A custom integration for Feit Electric smart bulbs, light strips, dimmers, switches, plugs and sensors. You choose whether devices are controlled over your own network or through the cloud.

Feit Electric's Wi-Fi devices are Tuya hardware, so this integration speaks Tuya's LAN protocol (versions 3.1 to 3.5) and Tuya's cloud API.

> **Status:** local control is confirmed working against real Feit Electric bulbs (LAN discovery, local keys, on/off, brightness and RGB color). See [AI-Changelog.md](AI-Changelog.md).
>
> **Cloud / account login does not work with Feit Electric devices.** The Feit app is a Tuya OEM app, and its QR sign-in cannot approve the Smart Life / Tuya Smart login this integration uses — it fails with *"please use the designated app to scan the code to log in"* — and Feit devices will not pair into a Tuya developer or Smart Life account. Until there is another way to obtain the keys from the cloud, use the **local key** setup below, and expect **Cloud only** and **Automatic** modes to be non-functional for these devices.

## Local or cloud

| Mode | What it does |
| --- | --- |
| **Local only** (default) | Controls devices over the LAN. Does not contact the cloud after setup. |
| **Automatic** | Uses the LAN, and the cloud whenever a device cannot be reached locally. |
| **Cloud only** | Sends everything through the cloud. |

Change the mode at any time under **Configure → Local or cloud control**. There you can also set single devices to always use the cloud. Each device has a *Connection* sensor that shows `local`, `cloud` or `offline`.

Battery-powered sensors sleep, and devices behind a gateway have no connection of their own. Both need the cloud.

## Installation

Needs Home Assistant 2025.8 or newer.

**Manual:** copy `custom_components/feit_electric` into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant.

**HACS:** put this folder in a GitHub repository, add it in HACS under **Custom repositories** (type *Integration*), download it, then restart.

## Setup

Go to **Settings → Devices & services → Add integration → Feit Electric**.

### With an account (not working for Feit devices)

> **This method currently does not work for Feit Electric devices** — the Feit app cannot approve the QR login (*"please use the designated app"*), and Feit devices will not pair into a Smart Life / Tuya Smart or Tuya developer account. Use **With a local key** below instead. The steps are kept here in case a future app or firmware change makes the account login usable.

Local control needs a secret *local key* for each device. Signing in once fetches all of them; you don't need a Tuya developer account.

1. Pair the devices with the **Smart Life** or **Tuya Smart** app. I found no confirmation that the Feit Electric app can approve this kind of login. Moving a device from the Feit app means resetting and pairing it again.
2. In the app, open **Me → Settings (gear) → Account and Security → User Code** and enter that code in Home Assistant.
3. Scan the QR code with the app's own scanner, approve it, then press **Submit**.
4. Choose the mode and the devices.

In local mode the saved keys keep working if the cloud or your internet connection goes down.

### With a local key (no sign-in)

Choose **One device, using its local key** and enter the device ID and the 16-character key. The form lists device IDs seen on your network. Leave the address empty to find the device automatically.

This is the supported path for Feit devices. See the [Local Setup Guide](Local-Setup-Guide.md) for finding devices on the LAN, obtaining each device's local key, and verifying control.

## Entities

| Device | Entities |
| --- | --- |
| Bulbs, strips, dimmers | Light: on/off, brightness, color temperature, full RGB color, the bulb's own scenes, and a software **Color Cycle** effect, as supported |
| Switches, plugs | One switch per outlet; power, voltage and current if metered |
| Fan controllers | Fan: speed and direction |
| Sensors | Motion, door, leak, smoke, temperature, humidity, illuminance, battery |
| Any | Extra settings the device offers (timers, power-on state) and the *Connection* sensor |

## Color and color cycling

Color-capable lights expose full RGB color (the standard color picker) plus any
scenes the bulb itself offers, listed as effects.

For a smooth rainbow that Home Assistant drives — and that stays **in step across
several bulbs** — use the color-cycle services:

- **`feit_electric.color_cycle`** — target one or more lights and they cycle the
  color wheel together. `seconds` sets the time for one full loop (default 30).
  Targeting several lights in a single call keeps them synchronized, because one
  timer drives them all.
- **`feit_electric.stop_color_cycle`** — stop cycling; each light holds its color.

A single light can also be set to the **Color Cycle** effect from the light card;
that runs it on its own. Changing color, brightness, white or another effect, or
turning the light off, ends cycling for that light.

Example — sync three bulbs through a 20-second rainbow:

```yaml
service: feit_electric.color_cycle
target:
  entity_id:
    - light.living_room_lamp
    - light.hallway
    - light.desk
data:
  seconds: 20
```

## Options

- **Local or cloud control:** mode, devices that always use the cloud, and polling interval. Changes normally arrive at once; polling catches missed ones.
- **Set a device's address or local key:** for devices on another subnet, or after pairing a device again.
- **Refresh devices and local keys from the account:** after adding or re-pairing devices. Contacts the cloud once, in any mode.

## Troubleshooting

- **The app says "please use the designated app".** The app refused the QR code. Don't scan with the Feit Electric app. Use Smart Life or Tuya Smart, with the user code from that same app; if one refuses, start again with the other. Home Assistant's own Tuya integration shows the same message. Adding a device by its local key needs no scan.
- **A device stays unavailable in local mode.** Close other programs that connect to it locally (LocalTuya, Tuya Local, the phone app); many Tuya devices accept only one local connection. Check that its address is reachable from Home Assistant on TCP port 6668.
- **A device is not found.** Discovery uses UDP broadcasts on ports 6666, 6667 and 7000, which don't cross subnets and don't reach a container without host networking. Set the address by hand.
- **It stopped working after pairing again.** Pairing changes the local key. Use *Refresh devices*.
- **Reporting a problem.** Download the diagnostics from the integration's menu. Keys, tokens and addresses are removed.

Local keys and the login token are stored unencrypted in Home Assistant's `.storage` folder, as for other integrations. Deleting an account entry also signs out of the cloud.

## Tests

`python -m pytest tests` runs the unit tests (needs `pytest`, `tinytuya` and `cryptography`, on Linux).

For the end-to-end check, in a disposable Home Assistant container whose configuration is in `/work/config`, start `tests/fake_device.py` and `tests/fake_cloud_hass.py`, then run `tests/e2e.py`. It creates a throwaway user, so never run it against a real installation.

## License

MIT. Not affiliated with Feit Electric or Tuya.
