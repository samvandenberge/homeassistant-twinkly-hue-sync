# Twinkly ↔ Philips Hue Multi-Color Sync (Home Assistant App)

A lightweight, zero-dependency Home Assistant Local App that mirrors **all active colors** from a Philips Hue room scene onto joined **Twinkly Gen II RGBW** Christmas tree strings using Twinkly's local Real-Time UDP v3 protocol (`port 7777`).

## Features

- **Full Multi-Color Scene Mirroring:** Reads every active (`on`) colored light in your Hue room group and distributes their exact colors proportionally across all Twinkly LEDs (e.g., 650 LEDs across joined `TWS400SPP` + `TWS250SPP` strings).
- **Zero Flash Wear & Safe for Saved Effects:** Streams frames purely in RAM (`rt` mode) — never overwrites or deletes your saved Twinkly app movies/playlists.
- **Stutter-Free Single-Session Management:** Twinkly controllers only allow a single active `auth_token` at a time. By disabling Home Assistant's 30-second background polling on the Twinkly integration and letting this App monitor hardware power directly (`/xled/v1/led/mode`), there is **zero token ping-pong** and **zero periodic animation hiccups** — while the App automatically triggers a one-shot `homeassistant.update_entity` refresh whenever you turn the tree on/off in the Twinkly mobile app!
- **Smart White-Tone / Natural Light Handling:**
  - **Fixed Complementary Color mode:** Uses a configurable RGBW warm golden yellow (`W=90, R=255, G=85, B=0`) whenever the Hue room is in `color_temp` (natural/white light) or `off`.
  - **Adaptive White Kelvin mode (`input_boolean` toggle):** Smoothly adapts the tree's RGBW tone to Hue's live `color_temp_kelvin` (`2200 K` warm gold → `4000 K` neutral soft white → `6500 K` crisp frosty daylight).
- **Subtle Starlight Twinkle (Live Toggle):** Smooth per-LED shimmer + gentle starlight glints, toggleable live in Home Assistant for a completely steady palette whenever preferred.
- **Silky Crossfades & Per-Channel RGBW Calibration:** ~1.5-second smooth color transitions on scene changes, with per-channel gamma (`R/B = 1.5`, `G = 2.1`) tuned for Twinkly RGBW diodes so reds stay deep red rather than shifting orange.
- **Instant Manual Twinkly App Override:** Flipping the sync toggle `off` immediately stops UDP streaming and releases `rt` mode so anyone can use the Twinkly mobile app freely.
- **Independent Power & Brightness:** Never forces a powered-off string back on and never overrides hardware brightness — existing dimming/schedule/switch automations (e.g., TV dimming, sunrise/sunset, wall switches) keep working seamlessly.
- **LAN Auto-Discovery:** Discovers Twinkly controllers automatically via UDP broadcast (`port 5555`, no hardcoded IPs required).

---

## Requirements

- Home Assistant OS or Supervised (for Local App installation)
- Philips Hue integration with a Hue room light entity (e.g., `light.woonkamer`)
- One or more Twinkly Gen II RGBW strings (firmware `2.4.14+`, tested on `TWS250SPP` & `TWS400SPP` firmware `2.11.0`) with **Compatibility Mode** enabled in the Twinkly app

---

## Installation (Home Assistant Local App)

1. Copy the `twinkly_hue_sync` folder (`config.yaml`, `Dockerfile`, `twinkly_hue_sync.py`, `DOCS.md`) into `/addons/twinkly_hue_sync/` on your Home Assistant host (e.g., via **Studio Code Server** or Samba).
2. Create three **Toggle (`input_boolean`)** helpers in **Settings → Devices & Services → Helpers** (omit `initial` so their states survive restarts):
   - `input_boolean.kerstboom_hue_sync` — Master Hue color sync toggle
   - `input_boolean.kerstboom_hue_twinkle` — Enable/disable subtle starlight twinkle
   - `input_boolean.kerstboom_hue_adapt_white` — Adapt white-tone light to Hue Kelvin (`on`) vs. fixed warm gold (`off`)
3. **Disable 30s background polling on your Twinkly integration entries** *(prevents periodic 15–30s token-rotation pauses)*:
   - Go to **Settings → Devices & Services → Twinkly** → click **⋮** next to each Twinkly entry → **System options** → turn **Enable polling for changes** **Off**.
   - *(All Home Assistant automations and Twinkly app on/off controls continue working — this App detects hardware power changes directly and pushes one-shot entity updates to Home Assistant automatically.)*
4. In Home Assistant, open **Settings → Apps → App Store** → **⋮** → **Check for updates** → scroll to **Local apps** → open **Twinkly Hue Multi-Color Sync** → **Install** → **Start**.
5. *(Optional)* Customize entity IDs, framerate, twinkle depth, or warm-gold RGBW values in the App's **Configuration** tab.

---

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `hue_room_entity` | `light.woonkamer` | Philips Hue room group entity to mirror |
| `twinkly_entities` | `["light.kerstboom", "light.kerstboom_400"]` | Twinkly light entities refreshed via `homeassistant.update_entity` when hardware power flips |
| `sync_toggle_entity` | `input_boolean.kerstboom_hue_sync` | Master toggle; turning `off` releases Twinkly for manual app use |
| `twinkle_toggle_entity` | `input_boolean.kerstboom_hue_twinkle` | Live toggle for subtle starlight twinkle vs. steady colors |
| `adapt_white_toggle_entity` | `input_boolean.kerstboom_hue_adapt_white` | Adapt white light to Hue Kelvin (`on`) or keep fixed warm gold (`off`) |
| `fps` | `15` | Animation framerate (`5`–`30`) |
| `twinkle_depth` | `0.75` | Twinkle contrast depth (`0.0`–`0.95`) |
| `white_tone_w/r/g/b` | `90, 255, 85, 0` | Fixed warm golden yellow WRGB values (`0`–`255`) |
| `hosts` | `[]` | Optional list of static Twinkly IPs (leave empty for automatic LAN UDP discovery) |

---

## Standalone Usage (Optional)

The script uses only the Python 3 standard library (`zero pip dependencies`):

```bash
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<long_lived_access_token> \
  python3 twinkly_hue_sync.py
```

For a quick 30-second live test without connecting to Home Assistant:

```bash
python3 twinkly_hue_sync.py --demo-tv --duration 30
```
