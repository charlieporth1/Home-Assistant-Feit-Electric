# Brand assets

Icon for the Feit Electric integration — a bulb inside a color-cycle ring, matching
the integration's multi-color / color-cycle features.

| File | Size | Use |
| --- | --- | --- |
| `icon.svg` | vector | Source; edit this and re-export the PNGs |
| `icon.png` | 256×256 | Integration icon |
| `icon@2x.png` | 512×512 | High-DPI integration icon |

## Where the integration logo comes from

Home Assistant does **not** read these PNGs from the custom-component folder. The logo
shown in **Settings → Devices & services** is served from the
[`home-assistant/brands`](https://github.com/home-assistant/brands) repository. Until
it's submitted there, the integration shows a generic placeholder; the integration
still works regardless.

To publish the logo, open a PR to `home-assistant/brands` adding:

```
custom_integrations/feit_electric/icon.png     (256×256)
custom_integrations/feit_electric/icon@2x.png  (512×512)
```

using the PNGs in this folder. Follow that repo's rules (square, trimmed transparent
padding, PNG).

Entity and service icons are handled separately and work locally today, via
`custom_components/feit_electric/icons.json`.

## Re-exporting the PNGs

The PNGs were rendered from `icon.svg` on macOS:

```bash
qlmanage -t -s 512 -o . icon.svg      # -> icon.svg.png
mv icon.svg.png icon@2x.png
sips -z 256 256 icon@2x.png --out icon.png
```
