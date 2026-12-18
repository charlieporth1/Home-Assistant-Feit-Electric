# AI Changelog

Written by Claude (Anthropic). All notable changes to the Feit Electric integration.

## Unreleased

- `color_cycle.py`: software color cycling for lights. One timer steps a shared
  hue and pushes it to every member of a cycle in the same tick, so a group of
  bulbs stays synchronized — something the bulbs' own scene modes cannot do.
- `light.py`: color-capable lights gain a **Color Cycle** effect (runs on one
  light), and two new services — `feit_electric.color_cycle` (target several
  lights to cycle them in sync, with a `seconds`-per-loop speed) and
  `feit_electric.stop_color_cycle`. Setting color, white, temperature, another
  effect, or turning off ends cycling for that light. Full RGB color was already
  supported; this adds the cycling and the cross-device sync.
- `services.yaml`, `strings.json`, `translations/en.json`: definitions and UI
  text for the two services.
- Setup and README explain the app's "please use the designated app" message. The app refuses the QR code; the code itself has the same format as Home Assistant's own Tuya integration. Not deployed yet.

## [1.0.0] - 2026-12-14

### Summary

First version of `feit_electric`, with control over the LAN, the cloud, or the LAN with the cloud as backup.

### Added

- `local.py`: one persistent LAN connection per device (Tuya protocol 3.1–3.5 through `tinytuya`), with pushed updates, heartbeats, polling, reconnecting and protocol detection.
- `cloud.py`: QR-code login, device list, local keys and control through `tuya-device-sharing-sdk`, the library Home Assistant's own Tuya integration uses.
- `discovery.py`: finds device addresses from their UDP broadcasts.
- `hub.py`: picks LAN or cloud per device, and stores keys so local mode works without the cloud.
- `models.py`: data point mappings, color formats, and built-in layouts for devices added without an account.
- `config_flow.py`: setup by account or by local key, signing in again, and options.
- Platforms: light, switch, fan, sensor, binary sensor, number, select. Diagnostics with secrets removed.
- `tests/`: unit tests, a simulated Tuya device, a simulated cloud and an end-to-end check.

### Decisions

- "Local if the user dicies or the cloud" was read as "if the user *decides*": the mode is the user's choice, and defaults to local.
- Setup offers a one-time sign-in because local control needs each device's key, which only the cloud hands out. Entering a key by hand avoids the sign-in.

### Bugs found by testing, and fixed

- The device picker failed for every account (`translation_key` was `None`).
- Number entities recursed until the stack overflowed (a helper named `value` hid Home Assistant's own).
- Commands could wait seconds behind a heartbeat reply.
- On protocol 3.4, an empty acknowledgement was taken for an error, and the command was sent again piece by piece.
- The cloud SDK silently drops a command repeated within 10 seconds. Commands now bypass that filter.
- Replaced a device registry call that stops working in Home Assistant 2027.8.

### Verification on `max-ubuntu-server`

Run in a separate container, `feit-test`, made from the production image (Home Assistant 2026.12.0, Python 3.14):

- 17 unit tests passed.
- The end-to-end check passed in a real Home Assistant: both setup paths, local control of a simulated 3.3 bulb, 3.4 dimmer and metered plug with the cloud down, cloud control, a per-device cloud override, automatic fallback, options, expired login, diagnostics and removal.
- Listening on the real network, discovery found 7 Tuya devices (protocols 3.3 and 3.4). Whether any is a Feit Electric device is not known.

### Deployment

Copied to `/mnt/HDD/var/lib/docker/volumes/ha-config/_data/custom_components/feit_electric` on `max-ubuntu-server`. All files match this folder, and production's integration loader finds it. Home Assistant was then restarted with the owner's approval, and came back up. No devices have been added yet. The first setup also installs `tinytuya`. The test container was removed afterwards.

### Not verified

- Control of a real Feit Electric device. This needs the owner's sign-in or a local key.
- The real Tuya cloud, including pushed updates.
- Protocols 3.1 and 3.5, and real fans, gateways and battery sensors.
