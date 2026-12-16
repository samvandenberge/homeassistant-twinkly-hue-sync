#!/usr/bin/env python3
"""
Twinkly <-> Philips Hue Multi-Color Twinkling Sync (Zero-Dependency Python 3)

Runs as a Home Assistant Local App (uses SUPERVISOR_TOKEN + /data/options.json)
or standalone from the command line.

Features:
  - Streams via Twinkly local Real-Time UDP v3 protocol (port 7777):
    ZERO flash wear and NEVER touches your saved Twinkly app movies.
  - Uses EVERY active color in your Philips Hue 'Woonkamer' scene, weighted by
    how many Hue lights display each color, with a subtle starlight twinkle.
  - Switches to Warm Golden Yellow (default WRGB: 90, 255, 85, 0) when
    Woonkamer is in white-tone / natural light or off.
  - Immediately releases control whenever input_boolean.kerstboom_hue_sync or
    light.kerstboom is turned off, so you can use the Twinkly app manually.
  - Resilient startup: retries discovery/login if strings are unplugged/offline.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import random
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# Default Warm Golden Yellow for blue Christmas ornaments (W, R, G, B)
DEFAULT_WHITE_TONE_WRGB: Tuple[int, int, int, int] = (90, 255, 85, 0)
# Midpoint (~4000K) and cool daylight (~6500K) anchors for adaptive white Kelvin mode
NEUTRAL_WHITE_WRGB: Tuple[int, int, int, int] = (190, 185, 125, 60)
COOL_WHITE_WRGB: Tuple[int, int, int, int] = (140, 95, 135, 255)


def kelvin_to_wrgb(
    kelvin: float,
    warm_wrgb: Tuple[int, int, int, int] = DEFAULT_WHITE_TONE_WRGB,
) -> Tuple[int, int, int, int]:
    """Map Hue color_temp_kelvin (2200K..6500K) smoothly to Twinkly RGBW (W, R, G, B)."""
    k = max(2200.0, min(6500.0, float(kelvin)))
    if k <= 4000.0:
        t = (k - 2200.0) / (4000.0 - 2200.0)
        a, b = warm_wrgb, NEUTRAL_WHITE_WRGB
    else:
        t = (k - 4000.0) / (6500.0 - 4000.0)
        a, b = NEUTRAL_WHITE_WRGB, COOL_WHITE_WRGB
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(4))

# Gentle gamma for R/B (1.5) and steeper green gamma (2.1) because Twinkly RGBW
# green diodes are perceptually brighter than red, which otherwise shifts red toward orange.
COLOR_GAMMA_RB = 1.5
COLOR_GAMMA_G = 2.1
SATURATION_THRESHOLD = 20.0
UDP_PORT = 7777
DISCOVERY_PORT = 5555
MAX_UDP_PAYLOAD = 900  # bytes per v3 fragment (225 RGBW LEDs)
TOKEN_REFRESH_SECONDS = 3 * 3600  # refresh before 4h Twinkly expiry
OPTIONS_FILE = "/data/options.json"


def load_addon_options() -> dict:
    if os.path.exists(OPTIONS_FILE):
        try:
            with open(OPTIONS_FILE, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception as exc:
            print(f"Warning: could not read {OPTIONS_FILE}: {exc}", file=sys.stderr)
    return {}


def gamma_rgb(rgb: Sequence[int]) -> Tuple[int, int, int]:
    r_in, g_in, b_in = (max(0, min(255, int(c))) / 255.0 for c in rgb[:3])
    r = int(round((r_in ** COLOR_GAMMA_RB) * 255.0))
    g = int(round((g_in ** COLOR_GAMMA_G) * 255.0))
    b = int(round((b_in ** COLOR_GAMMA_RB) * 255.0))
    return (r, g, b)


def discover_twinkly_devices(timeout: float = 2.0) -> Dict[str, str]:
    """Discover Twinkly devices on the local LAN via UDP port 5555."""
    found: Dict[str, str] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.3)
    try:
        sock.sendto(b"\x01discover", ("255.255.255.255", DISCOVERY_PORT))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, (addr, _) = sock.recvfrom(1024)
            except socket.timeout:
                continue
            if len(data) > 6 and data[4:6] == b"OK":
                raw_name = data[6:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
                found[raw_name or addr] = addr
    finally:
        sock.close()
    return found


@dataclass
class TwinklyController:
    host: str
    name: str = ""
    num_leds: int = 0
    bytes_per_led: int = 4
    auth_token_b64: str = ""
    auth_token_raw: bytes = b""
    token_time: float = 0.0
    in_rt_mode: bool = False
    # Per-LED animation state
    led_slot: List[float] = field(default_factory=list)
    led_phase: List[float] = field(default_factory=list)
    led_speed: List[float] = field(default_factory=list)
    led_sparkle_phase: List[float] = field(default_factory=list)
    led_sparkle_speed: List[float] = field(default_factory=list)
    # Smoothed per-LED base color [w, r, g, b] for silky crossfades
    led_w: List[float] = field(default_factory=list)
    led_r: List[float] = field(default_factory=list)
    led_g: List[float] = field(default_factory=list)
    led_b: List[float] = field(default_factory=list)
    colors_initialized: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def _http(
        self,
        method: str,
        path: str,
        payload: Optional[dict] = None,
        auth: bool = True,
    ) -> dict:
        url = f"http://{self.host}/xled/v1/{path.lstrip('/')}"
        headers = {}
        data = None
        if auth and self.auth_token_b64:
            headers["X-Auth-Token"] = self.auth_token_b64
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def login(self) -> None:
        challenge = base64.b64encode(os.urandom(32)).decode("ascii")
        res = self._http("POST", "login", {"challenge": challenge}, auth=False)
        if res.get("code") != 1000:
            raise RuntimeError(f"Twinkly {self.host} login failed: {res}")
        new_b64 = res["authentication_token"]
        new_raw = base64.b64decode(new_b64)
        req = urllib.request.Request(
            f"http://{self.host}/xled/v1/verify",
            data=json.dumps({"challenge-response": res["challenge-response"]}).encode("utf-8"),
            headers={"X-Auth-Token": new_b64, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            ver = json.loads(resp.read().decode("utf-8"))
        if ver.get("code") != 1000:
            raise RuntimeError(f"Twinkly {self.host} verify failed: {ver}")
        with self._lock:
            self.auth_token_b64 = new_b64
            self.auth_token_raw = new_raw
            self.token_time = time.monotonic()

        if self.num_leds == 0:
            gestalt = self._http("GET", "gestalt", auth=False)
            self.name = gestalt.get("device_name", self.name or self.host)
            self.num_leds = int(gestalt.get("number_of_led", 250))
            self.bytes_per_led = int(gestalt.get("bytes_per_led", 4))
            self._init_led_state()

    def _init_led_state(self) -> None:
        rng = random.Random(hash(self.name or self.host) & 0xFFFFFFFF)
        self.led_slot = [rng.random() for _ in range(self.num_leds)]
        self.led_phase = [rng.uniform(0.0, 2.0 * math.pi) for _ in range(self.num_leds)]
        self.led_speed = [rng.uniform(1.2, 2.8) for _ in range(self.num_leds)]
        self.led_sparkle_phase = [rng.uniform(0.0, 2.0 * math.pi) for _ in range(self.num_leds)]
        self.led_sparkle_speed = [rng.uniform(0.7, 1.6) for _ in range(self.num_leds)]
        self.led_w = [0.0] * self.num_leds
        self.led_r = [0.0] * self.num_leds
        self.led_g = [0.0] * self.num_leds
        self.led_b = [0.0] * self.num_leds
        self.colors_initialized = False

    def ensure_auth(self) -> None:
        if not self.auth_token_raw or (time.monotonic() - self.token_time) > TOKEN_REFRESH_SECONDS:
            self.login()
            self.in_rt_mode = False

    def check_session(self) -> None:
        """Detect if another client (e.g. HA's 30s Twinkly poll) rotated the single session token."""
        if not self.auth_token_b64:
            self.login()
            self.set_mode("rt")
            return
        try:
            res = self._http("GET", "led/mode", auth=True)
            if res.get("code") == 1000:
                if res.get("mode") != "rt":
                    self.set_mode("rt")
                else:
                    self.in_rt_mode = True
                return
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                raise
        # Single-session token was rotated — re-authenticate immediately and ensure RT mode
        self.login()
        res = self._http("GET", "led/mode", auth=True)
        if res.get("mode") != "rt":
            self.set_mode("rt")
        else:
            self.in_rt_mode = True

    def set_mode(self, mode: str) -> None:
        self.ensure_auth()
        try:
            self._http("POST", "led/mode", {"mode": mode}, auth=True)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                self.login()
                self._http("POST", "led/mode", {"mode": mode}, auth=True)
            else:
                raise
        self.in_rt_mode = mode == "rt"

    def ensure_rt_mode(self) -> None:
        self.ensure_auth()
        if not self.in_rt_mode:
            self.set_mode("rt")

    def build_twinkle_frame(
        self,
        palette_wrgb: List[Tuple[int, int, int, int]],
        t: float,
        dt: float = 0.067,
        twinkle_depth: float = 0.75,
        twinkle_enabled: bool = True,
        order: str = "wrgb",
    ) -> bytes:
        """Render one multi-color frame with silky ~1.5s color crossfades and optional starlight twinkle."""
        n_colors = len(palette_wrgb)
        buf = bytearray(self.num_leds * self.bytes_per_led)
        bpl = self.bytes_per_led
        # Smoothly blend each LED toward its target palette color (~1.5s transition)
        blend = 1.0 if not self.colors_initialized else min(1.0, max(0.02, dt / 0.6))
        self.colors_initialized = True

        low = max(0.10, 0.80 - 0.82 * twinkle_depth)
        high = 0.78
        span = max(0.0, high - low)
        do_twinkle = twinkle_enabled and twinkle_depth > 0.0
        sp_gain = min(1.0, twinkle_depth / 0.6) if do_twinkle else 0.0

        for i in range(self.num_leds):
            idx = int(self.led_slot[i] * n_colors)
            if idx >= n_colors:
                idx = n_colors - 1
            tw, tr, tg, tb = palette_wrgb[idx]
            if blend >= 1.0:
                w, r, g, b = float(tw), float(tr), float(tg), float(tb)
            else:
                w = self.led_w[i] + (tw - self.led_w[i]) * blend
                r = self.led_r[i] + (tr - self.led_r[i]) * blend
                g = self.led_g[i] + (tg - self.led_g[i]) * blend
                b = self.led_b[i] + (tb - self.led_b[i]) * blend
            self.led_w[i], self.led_r[i], self.led_g[i], self.led_b[i] = w, r, g, b

            if do_twinkle:
                wave = 0.5 + 0.5 * math.sin(t * self.led_speed[i] + self.led_phase[i])
                base_scale = low + span * (wave ** 2.2)
                sp_raw = 0.5 + 0.5 * math.sin(t * self.led_sparkle_speed[i] + self.led_sparkle_phase[i])
                sparkle = (sp_raw ** 14) * sp_gain
                scale = min(1.0, base_scale + 0.45 * sparkle)
                wi = min(255, int(w * scale + 85 * sparkle))
                ri = min(255, int(r * scale + 45 * sparkle))
                gi = min(255, int(g * scale + 15 * sparkle))
                bi = min(255, int(b * scale + 25 * sparkle))
            else:
                wi, ri, gi, bi = int(w), int(r), int(g), int(b)

            off = i * bpl
            if bpl == 4:
                if order == "wrgb":
                    buf[off], buf[off + 1], buf[off + 2], buf[off + 3] = wi, ri, gi, bi
                else:
                    buf[off], buf[off + 1], buf[off + 2], buf[off + 3] = ri, gi, bi, wi
            else:
                buf[off], buf[off + 1], buf[off + 2] = ri, gi, bi
        return bytes(buf)

    def send_rt_frame(self, sock: socket.socket, frame_bytes: bytes) -> None:
        """Send a full LED frame via Twinkly UDP v3 (max 900 payload bytes/fragment)."""
        with self._lock:
            token_raw = self.auth_token_raw
            in_rt = self.in_rt_mode
        if not token_raw or not in_rt:
            self.ensure_rt_mode()
            with self._lock:
                token_raw = self.auth_token_raw
        frag_idx = 0
        for offset in range(0, len(frame_bytes), MAX_UDP_PAYLOAD):
            chunk = frame_bytes[offset : offset + MAX_UDP_PAYLOAD]
            header = struct.pack(">B8sHB", 0x03, token_raw[:8], 0x0000, frag_idx)
            sock.sendto(header + chunk, (self.host, UDP_PORT))
            frag_idx += 1


class HomeAssistantClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def get_states(self) -> Dict[str, dict]:
        req = urllib.request.Request(f"{self.base_url}/api/states", headers=self.headers)
        with urllib.request.urlopen(req, timeout=4) as resp:
            items = json.loads(resp.read().decode("utf-8"))
        return {item["entity_id"]: item for item in items}


def extract_hue_palette(
    states: Dict[str, dict],
    white_tone_wrgb: Tuple[int, int, int, int],
    hue_room_entity: str = "light.woonkamer",
    twinkly_ref_entity: str = "light.kerstboom",
    sync_toggle_entity: str = "input_boolean.kerstboom_hue_sync",
    twinkle_toggle_entity: str = "input_boolean.kerstboom_hue_twinkle",
    adapt_white_toggle_entity: str = "input_boolean.kerstboom_hue_adapt_white",
) -> Tuple[bool, bool, List[Tuple[int, int, int, int]]]:
    """Return (should_stream, twinkle_enabled, palette_wrgb) from Home Assistant states."""
    sync_toggle = states.get(sync_toggle_entity, {}).get("state")
    twinkle_enabled = states.get(twinkle_toggle_entity, {}).get("state", "on") == "on"
    adapt_white = states.get(adapt_white_toggle_entity, {}).get("state", "off") == "on"
    tree_state = states.get(twinkly_ref_entity, {}).get("state")
    if sync_toggle != "on" or tree_state != "on":
        return False, twinkle_enabled, []

    room = states.get(hue_room_entity, {})
    if room.get("state") != "on":
        return True, twinkle_enabled, [white_tone_wrgb]

    members = room.get("attributes", {}).get("entity_id") or []
    palette: List[Tuple[int, int, int, int]] = []
    for eid in members:
        ent = states.get(eid)
        if not ent or ent.get("state") != "on":
            continue
        attrs = ent.get("attributes", {})
        cm = attrs.get("color_mode")
        hs = attrs.get("hs_color")
        rgb = attrs.get("rgb_color")
        if cm and cm != "color_temp" and hs and rgb:
            if float(hs[1]) >= SATURATION_THRESHOLD:
                r, g, b = gamma_rgb(rgb)
                palette.append((0, r, g, b))

    if not palette:
        attrs = room.get("attributes", {})
        cm = attrs.get("color_mode")
        hs = attrs.get("hs_color")
        rgb = attrs.get("rgb_color")
        if cm and cm != "color_temp" and hs and rgb and float(hs[1]) >= SATURATION_THRESHOLD:
            r, g, b = gamma_rgb(rgb)
            palette.append((0, r, g, b))

    if not palette:
        if adapt_white:
            kelvin = room.get("attributes", {}).get("color_temp_kelvin")
            if kelvin is not None:
                return True, twinkle_enabled, [kelvin_to_wrgb(float(kelvin), white_tone_wrgb)]
        return True, twinkle_enabled, [white_tone_wrgb]

    return True, twinkle_enabled, palette


def connect_controllers(explicit_hosts: Optional[List[str]]) -> List[TwinklyController]:
    hosts = list(explicit_hosts) if explicit_hosts else []
    if not hosts:
        discovered = discover_twinkly_devices()
        for name, ip in sorted(discovered.items()):
            print(f"  Discovered {name} at {ip}")
        hosts = list(discovered.values())
    controllers: List[TwinklyController] = []
    for h in hosts:
        try:
            ctrl = TwinklyController(host=h)
            ctrl.login()
            print(f"Connected to {ctrl.name} ({ctrl.host}): {ctrl.num_leds} LEDs, {ctrl.bytes_per_led}B/LED")
            controllers.append(ctrl)
        except Exception as exc:
            print(f"Could not connect to Twinkly {h}: {exc}", file=sys.stderr)
    return controllers


def palette_changed(
    old: List[Tuple[int, int, int, int]],
    new: List[Tuple[int, int, int, int]],
    tol: int = 3,
) -> bool:
    if len(old) != len(new):
        return True
    for a, b in zip(old, new):
        if any(abs(a[i] - b[i]) > tol for i in range(4)):
            return True
    return False


def main() -> int:
    opts = load_addon_options()
    default_ha_url = (
        "http://supervisor/core"
        if os.environ.get("SUPERVISOR_TOKEN")
        else os.environ.get("HA_URL", "http://homeassistant.local:8123")
    )
    default_ha_token = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN", "")
    hue_room_entity = str(opts.get("hue_room_entity", "light.woonkamer"))
    twinkly_ref_entity = str(opts.get("twinkly_reference_entity", "light.kerstboom"))
    sync_toggle_entity = str(opts.get("sync_toggle_entity", "input_boolean.kerstboom_hue_sync"))
    twinkle_toggle_entity = str(opts.get("twinkle_toggle_entity", "input_boolean.kerstboom_hue_twinkle"))
    adapt_white_toggle_entity = str(opts.get("adapt_white_toggle_entity", "input_boolean.kerstboom_hue_adapt_white"))
    white_tone_wrgb = (
        int(opts.get("white_tone_w", DEFAULT_WHITE_TONE_WRGB[0])),
        int(opts.get("white_tone_r", DEFAULT_WHITE_TONE_WRGB[1])),
        int(opts.get("white_tone_g", DEFAULT_WHITE_TONE_WRGB[2])),
        int(opts.get("white_tone_b", DEFAULT_WHITE_TONE_WRGB[3])),
    )

    parser = argparse.ArgumentParser(description="Twinkly <-> Philips Hue Multi-Color Twinkling Sync")
    parser.add_argument("--hosts", nargs="*", default=opts.get("hosts") or None)
    parser.add_argument("--ha-url", default=default_ha_url)
    parser.add_argument("--ha-token", default=default_ha_token)
    parser.add_argument("--fps", type=float, default=float(opts.get("fps", 15.0)))
    parser.add_argument("--twinkle", type=float, default=float(opts.get("twinkle_depth", 0.75)))
    parser.add_argument("--order", choices=["wrgb", "rgbw"], default="wrgb")
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--demo-tv", action="store_true")
    parser.add_argument("--duration", type=float, default=0.0)
    args = parser.parse_args()

    ha = HomeAssistantClient(args.ha_url, args.ha_token) if (args.ha_token and not args.demo_tv) else None
    if not ha and not args.demo_tv:
        print("Error: set HA_TOKEN/SUPERVISOR_TOKEN, or pass --demo-tv.", file=sys.stderr)
        return 1

    demo_palette = [
        (0, *gamma_rgb((255, 174, 147))),
        (0, *gamma_rgb((255, 174, 147))),
        (0, *gamma_rgb((255, 175, 153))),
        (0, *gamma_rgb((255, 179, 181))),
        (0, *gamma_rgb((255, 184, 203))),
        (0, *gamma_rgb((255, 183, 199))),
        (0, *gamma_rgb((255, 183, 202))),
        (0, *gamma_rgb((122, 100, 255))),
        (0, *gamma_rgb((82, 67, 255))),
    ]

    print(f"Twinkly Hue Sync starting (fps={args.fps}, twinkle={args.twinkle}, white_wrgb={white_tone_wrgb})...")
    controllers: List[TwinklyController] = []
    last_discover = 0.0

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    frame_interval = 1.0 / max(1.0, args.fps)
    start_time = time.monotonic()
    last_frame_time = start_time
    anim_t = 0.0
    last_poll = 0.0
    active = args.demo_tv
    twinkle_enabled = True
    current_palette: List[Tuple[int, int, int, int]] = demo_palette if args.demo_tv else [white_tone_wrgb]
    stop_event = threading.Event()

    def session_keeper() -> None:
        """Keep Twinkly auth tokens fresh in the background so UDP streaming never stalls."""
        while not stop_event.is_set():
            if active and controllers:
                for ctrl in list(controllers):
                    if stop_event.is_set() or not active:
                        break
                    try:
                        ctrl.check_session()
                    except Exception as exc:
                        print(f"Twinkly {ctrl.name} session check warning: {exc}", file=sys.stderr)
            stop_event.wait(0.6)

    keeper_thread = threading.Thread(target=session_keeper, daemon=True)
    keeper_thread.start()

    try:
        while True:
            now = time.monotonic()
            if args.duration > 0 and (now - start_time) >= args.duration:
                break

            if not controllers and (now - last_discover) >= 15.0:
                last_discover = now
                print("Searching for Twinkly controllers on LAN...")
                controllers = connect_controllers(args.hosts)
                if not controllers:
                    print("No Twinkly controllers reachable yet — retrying in 15s.")

            if ha and (now - last_poll) >= args.poll_interval:
                last_poll = now
                try:
                    states = ha.get_states()
                    should_stream, new_twinkle, new_palette = extract_hue_palette(
                        states,
                        white_tone_wrgb,
                        hue_room_entity=hue_room_entity,
                        twinkly_ref_entity=twinkly_ref_entity,
                        sync_toggle_entity=sync_toggle_entity,
                        twinkle_toggle_entity=twinkle_toggle_entity,
                        adapt_white_toggle_entity=adapt_white_toggle_entity,
                    )
                    if new_twinkle != twinkle_enabled:
                        twinkle_enabled = new_twinkle
                        print(f"Twinkle {'enabled' if twinkle_enabled else 'disabled'}.")
                    if not should_stream and active:
                        print("Sync disabled or tree off — releasing RT mode for manual control.")
                        for ctrl in controllers:
                            ctrl.in_rt_mode = False
                    elif should_stream and not active:
                        print("Sync active — resuming multi-color twinkle stream.")
                    active = should_stream
                    if new_palette and palette_changed(current_palette, new_palette):
                        current_palette = new_palette
                        print(f"Palette updated ({len(current_palette)} colors): {current_palette[:4]}...")
                except Exception as exc:
                    print(f"HA poll warning: {exc}", file=sys.stderr)

            if active and current_palette and controllers:
                # Cap per-frame dt so a brief network pause never causes a sudden phase jump
                dt = min(0.1, max(0.001, now - last_frame_time))
                last_frame_time = now
                anim_t += dt
                for ctrl in controllers:
                    try:
                        frame = ctrl.build_twinkle_frame(
                            current_palette,
                            t=anim_t,
                            dt=dt,
                            twinkle_depth=args.twinkle,
                            twinkle_enabled=twinkle_enabled,
                            order=args.order,
                        )
                        ctrl.send_rt_frame(sock, frame)
                    except Exception as exc:
                        print(f"Twinkly {ctrl.name} send warning: {exc}", file=sys.stderr)
                        ctrl.in_rt_mode = False
                elapsed = time.monotonic() - now
                sleep_for = frame_interval - elapsed
                if sleep_for > 0:
                    time.sleep(sleep_for)
            else:
                # Idle low-CPU sleep when sync is off or tree is off
                last_frame_time = time.monotonic()
                time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        stop_event.set()
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
