# Twinkly Hue Multi-Color Sync

Streams a smooth, multi-color palette from your Philips Hue room onto your Twinkly Gen II RGBW light strings over local UDP (`rt` mode, port `7777`) — with zero flash wear and no impact on your saved Twinkly app effects.

## Live Home Assistant Controls

Add these three toggle helpers to your dashboard for instant control:

- **`input_boolean.kerstboom_hue_sync`** — Turn **off** to immediately release the Twinkly controllers so you can select manual effects/colors in the Twinkly mobile app.
- **`input_boolean.kerstboom_hue_twinkle`** — Turn **on** for a subtle starlight twinkle, or **off** for completely steady colors.
- **`input_boolean.kerstboom_hue_adapt_white`** — Turn **on** to smoothly adapt white light to Hue's live Kelvin (`2200 K` warm gold → `6500 K` frosty daylight), or **off** to always use your fixed warm golden yellow.

## Configuration

- **`hue_room_entity` / `twinkly_reference_entity` / toggle entities:** Customize to match your own Home Assistant entity IDs.
- **`fps` & `twinkle_depth`:** Adjust animation smoothness (`15` recommended) and shimmer depth (`0.75` default).
- **`white_tone_w/r/g/b`:** Tune the fixed warm-white complementary color (`90, 255, 85, 0` = warm golden yellow).
- **`hosts`:** Leave empty (`[]`) for automatic LAN UDP discovery, or list explicit Twinkly IP addresses if UDP broadcast is blocked across VLANs.

## Seasonal Use

When you pack away the Christmas tree after the holidays, simply click **Stop** on this App (or leave it stopped until next December).
