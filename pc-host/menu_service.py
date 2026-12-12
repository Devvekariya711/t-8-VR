"""Menu control thread, leases, command validation, and authoritative host snapshots."""
from __future__ import annotations

import base64
from collections import OrderedDict
import json
import math
from pathlib import Path
import queue
import threading
import time

from adaptive_quality import AdaptiveQuality
from clipboard_sync import ClipboardSyncService
from lens_lut import build_distortion_lut_mesh, get_lens_preset, save_distortion_lut
from menu_library import IMAGE_EXTENSIONS, MenuLibrary
from menu_protocol import HELLO, COMMAND, RESULT, STATE, TELEMETRY, CAPTURE, CATALOG, ASSET, MAX_PAYLOAD, ControlChannel
from windows_services import foreground_integrity_blocked

MODES = {"scene", "desktop", "media", "steamvr", "mtp", "windows"}
FORMATS = {"flat", "sbs", "ou", "sbs_immersive", "vr180", "vr360", "vr360_tb", "ultrawide"}
MUTATING_ACTIONS = {
    "window", "mode", "environment", "arc", "play", "format", "cycle_format",
    "subtitles", "gaze", "theater", "blur", "bitrate", "opentrack", "play_file",
    "mirror", "sharpen", "immersion", "set_skybox", "ambient_light", "media_step",
    "depth_card", "spatial_audio", "audio_output", "record", "lens_preset",
    "export_lut", "clipboard_push", "clipboard_pull", "device_info",
}


def _truncate_utf8(text: str, max_bytes: int) -> str:
    if max_bytes <= 0 or not text:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError as exc:
            cut = cut[:exc.start]
    return ""


def _json_byte_len(value: dict) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _fit_state_payload(state: dict, max_bytes: int = MAX_PAYLOAD) -> dict:
    if _json_byte_len(state) <= max_bytes:
        return state
    trimmed = dict(state)
    if isinstance(trimmed.get("windowSlots"), list):
        trimmed["windowSlots"] = [dict(s) if isinstance(s, dict) else s for s in trimmed["windowSlots"]]
    for cap in (96, 48, 24, 0):
        if isinstance(trimmed.get("qualityReason"), str):
            trimmed["qualityReason"] = _truncate_utf8(trimmed["qualityReason"], cap)
        if isinstance(trimmed.get("error"), str):
            trimmed["error"] = _truncate_utf8(trimmed["error"], cap)
        if _json_byte_len(trimmed) <= max_bytes:
            return trimmed
    for cap in (24, 16, 8, 0):
        for slot in trimmed.get("windowSlots", []):
            if isinstance(slot, dict) and isinstance(slot.get("title"), str):
                slot["title"] = _truncate_utf8(slot["title"], cap)
        if _json_byte_len(trimmed) <= max_bytes:
            return trimmed
    for opt_key in ("predLeadMs", "clockRttMs", "recordSec"):
        if opt_key in trimmed:
            trimmed.pop(opt_key, None)
            if _json_byte_len(trimmed) <= max_bytes:
                return trimmed
    for slot in trimmed.get("windowSlots", []):
        if isinstance(slot, dict):
            for s_key in ("distance", "pitch", "yaw"):
                slot.pop(s_key, None)
            if _json_byte_len(trimmed) <= max_bytes:
                return trimmed
    for key, val in list(trimmed.items()):
        if isinstance(val, str) and len(val.encode("utf-8")) > 16:
            trimmed[key] = _truncate_utf8(val, 16)
            if _json_byte_len(trimmed) <= max_bytes:
                return trimmed
    return trimmed


def number(value, low, high):
    if isinstance(value, bool):
        raise ValueError("Expected a number")
    v = float(value)
    if not math.isfinite(v) or not low <= v <= high:
        raise ValueError(f"Value must be between {low:g} and {high:g}")
    return v


class MenuService:
    def __init__(self, content, content_lock, calib, calib_lock, save_calib, gaze, opentrack,
                 stop, quality: AdaptiveQuality, windows=None, library=None,
                 clipboard: ClipboardSyncService | None = None, recorder=None,
                 device_resolver=None, clock_sync=None):
        self.content, self.content_lock = content, content_lock
        self.calib, self.calib_lock, self.save_calib = calib, calib_lock, save_calib
        self.gaze, self.opentrack, self.stop = gaze, opentrack, stop
        self.quality, self.windows = quality, windows
        self.clipboard = clipboard or ClipboardSyncService()
        self.recorder = recorder
        self.device_resolver = device_resolver
        self.clock_sync = clock_sync
        self._last_cmd_extra: dict | None = None
        self.library = library or MenuLibrary()
        q = self.library.config.get("quality", {})
        quality.maximum = min(number(q.get("maximumMbps", 80), 4, 200), quality.transport_maximum)
        quality.current = min(quality.current, quality.maximum)
        quality.base = min(quality.base, quality.maximum)
        quality.limit = min(quality.limit, quality.maximum)
        for key, value in q.get("targets", {}).items():
            if key in quality.targets:
                quality.targets[key] = min(number(value, 4, 200), quality.maximum)
        self.channel: ControlChannel | None = None
        self.commands: queue.Queue = queue.Queue(maxsize=128)
        self.results: OrderedDict[int, dict] = OrderedDict()
        self.pending_ids: set[int] = set()
        self.lock = threading.RLock()
        self.frame_state = {"mode": content.mode, "play": False, "pos": 0., "dur": 0., "format": "flat", "fps": 0., "sceneLuminance": 0.15, "mediaKind": "none"}
        self._content_extras = {
            "prev_environment": content.environment if content.environment != "cinema" else "studio",
            "immersion": 0.0,
            "custom_skybox_path": None,
            "ambient_lighting": True,
            "ambient_intensity": 0.35,
            "depth_card_enabled": False,
            "lens_preset": "jiodive_stock",
            "profile_name": "SM-A356E",
            "encoder_name": "hevc_nvenc",
        }
        sky_cfg = self.library.config.get("skybox")
        if isinstance(sky_cfg, str) and sky_cfg.strip():
            sky_path = Path(sky_cfg.strip()).expanduser()
            if not sky_path.is_absolute() and not sky_path.exists():
                sky_path = self.library.config_path.parent / sky_path
            if sky_path.is_file() and sky_path.suffix.lower() in IMAGE_EXTENSIONS:
                resolved_sky = str(sky_path.resolve())
                with self.content_lock:
                    self._set_c(self.content, "custom_skybox_path", resolved_sky)
                    self.content.environment = "custom"
                    self._set_c(self.content, "prev_environment", "custom")
        self.state_version = 0
        self.elevated_warning = False
        self.last_integrity_check = 0.
        self.last_state = None
        self.last_send = 0.
        self.thread = threading.Thread(target=self._run, name="MenuControl", daemon=True)
        self.thread.start()

    def attach(self, channel):
        with self.lock:
            self.channel = channel
            self.results.clear()
            self.pending_ids.clear()
            self.last_state = None
        channel.message(HELLO, {"version": 1, "features": ["menu", "calibration", "catalogs", "quality", "windows"],
                                "windowCapture": bool(self.windows and self.windows.available)})

    def receive(self, channel, kind, value):
        with self.lock:
            if channel is not self.channel:
                return
        if kind == TELEMETRY:
            with self.lock:
                self.quality.telemetry.update(value, time.monotonic())
            if self.clock_sync is not None and "clockRttMs" in value:
                try:
                    self.clock_sync.update_from_client_report(
                        float(value.get("clockRttMs", 0.0)),
                        int(value.get("clockOffsetNs", 0)),
                    )
                except (TypeError, ValueError):
                    pass
        elif kind == CAPTURE:
            owner = value.get("owner")
            if owner not in ("none", "menu", "keyboard", "local_keyboard", "recovery"):
                raise ValueError("Invalid input owner")
            rect = value.get("rect")
            if rect is not None:
                if not isinstance(rect, list) or len(rect) != 4:
                    raise ValueError("Invalid menu rect")
                validated_rect = (
                    number(rect[0], 20, 110),
                    number(rect[1], 15, 90),
                    number(rect[2], -45, 45),
                    number(rect[3], 0, 12),
                )
            else:
                validated_rect = None
            with self.content_lock:
                c = self.content
                c.capture_owner = owner
                c.capture_deadline = time.monotonic() + 2. if owner != "none" else 0.
                c.menu_active = owner in ("menu", "local_keyboard", "recovery")
                c.kb_active = owner == "keyboard"
                c.sv_buttons = 0
                c.sv_button_until = 0.
                anchor = value.get("anchor")
                if isinstance(anchor, list) and len(anchor) == 4:
                    c.menu_anchor = tuple(number(x, -1, 1) for x in anchor)
                if validated_rect is not None:
                    c.menu_rect = validated_rect
            if owner == "none":
                self.gaze.wake()
        elif kind == COMMAND:
            cid = int(number(value.get("id", -1), 1, 2**31-1))
            with self.lock:
                if cid in self.results:
                    channel.message(RESULT, self.results[cid])
                    return
                if cid in self.pending_ids:
                    return
                self.pending_ids.add(cid)
            try:
                self.commands.put_nowait((channel, cid, value))
            except queue.Full:
                self._result(channel, cid, False, "Host is busy; retry")

    def _result(self, channel, cid, ok, error="", extra: dict | None = None):
        result = {"id": cid, "ok": ok, "error": error[:200], "version": self.state_version}
        if extra:
            result.update(extra)
        with self.lock:
            if channel is not self.channel:
                return
            self.pending_ids.discard(cid)
            self.results[cid] = result
            while len(self.results) > 128:
                self.results.popitem(last=False)
        try:
            channel.message(RESULT, result)
        except OSError:
            pass

    def publish_frame(self, **values):
        if "scene_luminance" in values:
            lum = values.pop("scene_luminance")
            if lum is not None:
                v = float(lum)
                if math.isfinite(v):
                    values["sceneLuminance"] = round(max(0.0, min(1.0, v)), 3)
        elif "sceneLuminance" in values and values["sceneLuminance"] is not None:
            v = float(values["sceneLuminance"])
            if math.isfinite(v):
                values["sceneLuminance"] = round(max(0.0, min(1.0, v)), 3)
        with self.lock:
            self.frame_state.update(values)

    def _get_c(self, c, name: str, default):
        if hasattr(c, name):
            return getattr(c, name)
        return self._content_extras.get(name, default)

    def _set_c(self, c, name: str, value) -> None:
        if hasattr(c, name):
            setattr(c, name, value)
        else:
            self._content_extras[name] = value

    def snapshot(self):
        with self.lock:
            state = dict(self.frame_state)
            state.update({"mbps": round(self.quality.current, 1), "limitMbps": round(self.quality.limit, 1),
                          "maxMbps": round(self.quality.maximum, 1),
                          "qualityReason": self.quality.reason, "autoBitrate": self.quality.manual is None,
                          "jitterMs": round(self.quality.telemetry.jitter_ms, 1),
                          "elevatedWarning": self.elevated_warning})
        with self.content_lock:
            c = self.content
            media_kind = state.get("mediaKind", "none")
            if media_kind not in ("image", "video", "none"):
                media_kind = "none"
            if c.mode == "media" and media_kind == "none" and c.media_path:
                media_kind = "image" if Path(c.media_path).suffix.lower() in IMAGE_EXTENSIONS else "video"
            state.update({
                "arc": c.screen_arc_deg,
                "subs": c.subs_enabled,
                "gaze": c.gaze_enabled,
                "mirror": c.mirror_enabled,
                "sharpen": c.pc_sharpen,
                "theater": c.theater_mode,
                "environment": c.environment,
                "blur": c.menu_blur,
                "capture": c.capture_owner,
                "immersion": round(float(self._get_c(c, "immersion", 0.0)), 2),
                "ambientLight": bool(self._get_c(c, "ambient_lighting", True)),
                "hasCustomSkybox": bool(self._get_c(c, "custom_skybox_path", None)),
                "mediaKind": media_kind,
                "depthCard": bool(self._get_c(c, "depth_card_enabled", False)),
                "spatialAudio": bool(self._get_c(c, "spatial_audio", True)),
                "audioOutput": str(self._get_c(c, "audio_output", "pc")),
                "lensPreset": str(self._get_c(c, "lens_preset", "jiodive_stock")),
            })
            if c.mode == "desktop":
                state["format"] = c.desktop_layout
        if self.recorder is not None:
            rec_snap = self.recorder.snapshot()
            state["recording"] = bool(rec_snap.get("recording", False))
            if state["recording"]:
                state["recordSec"] = rec_snap.get("recordSec", 0.0)
        else:
            state["recording"] = bool(self._get_c(c, "record_requested", False))
        if self.clock_sync is not None:
            cs = self.clock_sync.snapshot()
            if cs.samples > 0:
                state["clockRttMs"] = cs.rtt_ms
                state["predLeadMs"] = cs.prediction_lead_ms
        state["windowCaptureAvailable"] = bool(self.windows and self.windows.available)
        state["windowSlots"] = [
            {
                "slot": s["slot"],
                "id": str(s.get("id", "") or ""),
                "title": _truncate_utf8(str(s.get("title", "") or ""), 32),
                "scale": s["scale"],
                "curved": s["curved"],
                "yaw": round(float(s.get("yaw", 0.0)), 1),
                "pitch": round(float(s.get("pitch", 0.0)), 1),
                "distance": round(float(s.get("distance", 2.2)), 2),
            }
            for s in (self.windows.snapshot() if self.windows else [])
        ]
        state["opentrack"] = self.opentrack.enabled
        state["version"] = self.state_version
        return _fit_state_payload(state, MAX_PAYLOAD - 4)

    def _run(self):
        while not self.stop.is_set():
            try:
                ch, cid, cmd = self.commands.get(timeout=.05)
                if ch is not self.channel:
                    continue
                try:
                    self._last_cmd_extra = None
                    self._execute(ch, cmd)
                    self._result(ch, cid, True, extra=self._last_cmd_extra)
                except Exception as exc:
                    self._result(ch, cid, False, str(exc))
            except queue.Empty:
                pass
            now = time.monotonic()
            with self.content_lock:
                c = self.content
                if c.capture_deadline and now >= c.capture_deadline:
                    c.capture_owner = "none"
                    c.capture_deadline = 0.
                    c.menu_active = c.kb_active = False
                    c.sv_buttons = 0
                    self.gaze.wake()
            ch = self.channel
            if ch and not ch.closed:
                try:
                    if now - self.last_integrity_check >= 1.:
                        self.elevated_warning = foreground_integrity_blocked()
                        with self.content_lock:
                            self.content.input_integrity_blocked = self.elevated_warning
                        self.last_integrity_check = now
                    if now - self.last_send >= 1.:
                        state = self.snapshot()
                        state.pop("version", None)
                        self.state_version += 1
                        payload = _fit_state_payload({**state, "version": self.state_version}, MAX_PAYLOAD)
                        ch.message(STATE, payload)
                        self.last_state, self.last_send = state, now
                except (OSError, ValueError):
                    pass

    def _execute(self, ch, cmd):
        action = cmd.get("action", "")
        value = cmd.get("value")
        if action == "catalog":
            kind = cmd.get("kind", "apps")
            offset = int(number(cmd.get("offset", 0), 0, 100000))
            query = str(cmd.get("query", ""))[:120]
            if kind == "windows":
                rows = self.windows.catalog() if self.windows else []
                if query:
                    q_cf = query.casefold()
                    rows = [r for r in rows if q_cf in r["title"].casefold()]
                ch.message(CATALOG, {"kind": kind, "offset": offset, "total": len(rows), "reset": True}, low=True)
                for row in rows[offset:offset+6]:
                    ch.message(CATALOG, {"kind": kind, "item": row}, low=True)
                ch.message(CATALOG, {"kind": kind, "done": True}, low=True)
            elif kind in ("apps", "media"):
                media_filter = str(cmd.get("filter", "all")).lower()
                if media_filter not in ("all", "image", "video"):
                    raise ValueError("Invalid catalog filter")
                needs_scan = bool(cmd.get("refresh")) or self.library.version == 0
                if needs_scan or self.library.busy:
                    self.library.refresh()
                    self.library.worker.submit(self._send_catalog_page, ch, kind, offset, query, True, media_filter)
                else:
                    self._send_catalog_page(ch, kind, offset, query, False, media_filter)
            else:
                raise ValueError("Unknown catalog")
            return
        if action == "asset":
            kind, key = str(cmd.get("kind", "")), str(value)
            if kind not in ("apps", "media"):
                raise ValueError("Unknown asset type")
            known = str(cmd.get("known", ""))
            self.library.worker.submit(self._send_asset, ch, kind, key, known)
            return
        if action == "launch":
            self.library.launch(str(value))
            return
        if action == "play_file":
            row = self.library.file(str(value))
            kind = row.get("kind") or ("image" if Path(row["path"]).suffix.lower() in IMAGE_EXTENSIONS else "video")
            with self.content_lock:
                self.content.media_path = row["path"]
                self.content.media_layout = row["format"]
                self.content.mode = "media"
            with self.lock:
                self.frame_state["mediaKind"] = kind
            self.last_send = 0.0
            return
        if action == "set_skybox":
            if value is None or value == "":
                with self.content_lock:
                    c = self.content
                    self._set_c(c, "custom_skybox_path", None)
                    if self._get_c(c, "prev_environment", "studio") == "custom":
                        self._set_c(c, "prev_environment", "studio")
                    if c.environment == "custom":
                        c.environment = "studio"
            elif value == "__active__":
                with self.content_lock:
                    c = self.content
                    mp = c.media_path
                    p = Path(mp) if mp else None
                    if p is None or not p.is_file() or p.suffix.lower() not in IMAGE_EXTENSIONS:
                        raise ValueError("Active media is not an image")
                    self._set_c(c, "custom_skybox_path", str(p.resolve()))
                    c.environment = "custom"
                    self._set_c(c, "prev_environment", "custom")
                    c.theater_mode = False
                    if self._get_c(c, "immersion", 0.0) >= 0.99:
                        self._set_c(c, "immersion", 0.0)
            else:
                row = self.library.file(str(value))
                kind = row.get("kind") or ("image" if Path(row["path"]).suffix.lower() in IMAGE_EXTENSIONS else "video")
                if kind != "image":
                    raise ValueError("Custom skybox must be an image")
                with self.content_lock:
                    c = self.content
                    self._set_c(c, "custom_skybox_path", row["path"])
                    c.environment = "custom"
                    self._set_c(c, "prev_environment", "custom")
                    c.theater_mode = False
                    if self._get_c(c, "immersion", 0.0) >= 0.99:
                        self._set_c(c, "immersion", 0.0)
            self.last_send = 0.0
            return
        if action == "media_step":
            delta = int(number(value, -100, 100))
            self.step_media(delta)
            return
        if action == "calibration":
            ranges = {"screen_ipd_mm": (52, 78), "zoom": (.55, 1.3), "k1": (-.26, .56), "k2": (-.21, .31), "ca_offset": (0, .041)}
            if not isinstance(value, dict) or set(value)-set(ranges):
                raise ValueError("Invalid optical settings")
            updates = {k: number(v, *ranges[k]) for k, v in value.items()}
            # Clamp back onto exact optical bounds after tolerating float32 rounding at endpoints
            updates["k1"] = max(-.25, min(.55, updates["k1"]))
            updates["k2"] = max(-.20, min(.30, updates["k2"]))
            updates["ca_offset"] = max(0.0, min(.04, updates["ca_offset"]))
            with self.calib_lock:
                for k, v in updates.items(): setattr(self.calib, k, v)
                self.calib.seq += 1
                self.save_calib(self.calib)
            return
        if action == "bitrate":
            with self.lock:
                self.quality.manual = None if value == "auto" else number(value, 4, self.quality.maximum)
            self.last_send = 0.0
            return
        if action == "window":
            if not self.windows:
                raise ValueError("Window capture unavailable")
            self.windows.command(cmd)
            self.last_send = 0.0
            return
        if action == "opentrack":
            if not isinstance(value, bool): raise ValueError("Expected a switch")
            self.opentrack.enabled = value
            self.last_send = 0.0
            return
        if action == "record":
            if not isinstance(value, bool):
                raise ValueError("Expected recording toggle boolean")
            with self.content_lock:
                self._set_c(self.content, "record_requested", value)
            self.last_send = 0.0
            return
        if action == "lens_preset":
            preset = get_lens_preset(str(value or "jiodive_stock"))
            with self.calib_lock:
                self.calib.k1 = preset.k1
                self.calib.k2 = preset.k2
                self.calib.zoom = preset.zoom
                self.calib.ca_offset = preset.ca_offset
                self.calib.render_fov_deg = preset.render_fov_deg
                self.calib.view_fov_deg = preset.view_fov_deg
                self.calib.seq += 1
                self.save_calib(self.calib)
            with self.content_lock:
                self._set_c(self.content, "lens_preset", preset.id)
            self.last_send = 0.0
            return
        if action == "export_lut":
            with self.calib_lock:
                mesh = build_distortion_lut_mesh(
                    grid_n=17,
                    k1=self.calib.k1,
                    k2=self.calib.k2,
                    zoom=self.calib.zoom,
                )
            path = save_distortion_lut(mesh)
            self._last_cmd_extra = {"lutPath": str(path), "gridN": mesh["gridN"]}
            return
        if action == "clipboard_push":
            clean = self.clipboard.accept_from_phone(str(value or ""))
            self._last_cmd_extra = {"clipLen": len(clean)}
            return
        if action == "clipboard_pull":
            text, digest = self.clipboard.pull_pc_clipboard()
            self._last_cmd_extra = {"clipText": text, "clipHash": digest}
            return
        if action == "device_info":
            if isinstance(value, dict) and self.device_resolver is not None:
                prof = self.device_resolver(
                    model=str(value.get("model", "")),
                    manufacturer=str(value.get("manufacturer", "")),
                )
                with self.content_lock:
                    self._set_c(self.content, "profile_name", str(prof.get("id", "generic")))
                self._last_cmd_extra = {"profile": prof.get("id", "generic")}
            return
        if action == "mode" and value == "windows":
            if not (self.windows and self.windows.available):
                raise ValueError("Build the Windows capture helper first")
            self.windows.catalog()
        with self.content_lock:
            c = self.content
            if action == "mode":
                if value not in MODES: raise ValueError("Unknown mode")
                if value == "windows" and not (self.windows and self.windows.available):
                    raise ValueError("Build the Windows capture helper first")
                c.mode = value
            elif action == "cycle_format":
                layouts = ("flat", "sbs", "ou", "sbs_immersive", "vr180", "vr360", "vr360_tb") if c.mode == "media" else ("flat", "sbs", "ou", "sbs_immersive", "ultrawide")
                current = c.media_layout if c.mode == "media" else c.desktop_layout
                selected = layouts[(layouts.index(current) + 1) % len(layouts)] if current in layouts else layouts[0]
                if c.mode == "media": c.media_layout = selected
                else: c.desktop_layout = selected
            elif action == "format":
                if value not in FORMATS: raise ValueError("Unsupported format")
                if c.mode == "desktop" and value not in ("flat", "sbs", "ou", "sbs_immersive", "ultrawide"):
                    raise ValueError("Format requires media mode")
                if c.mode == "media": c.media_layout = value
                else: c.desktop_layout = value
            elif action == "arc": c.screen_arc_deg = number(value, 55, 155)
            elif action == "seek": c.seek_delta_sec += number(value, -600, 600)
            elif action == "play":
                if not isinstance(value, bool): raise ValueError("Expected playback state")
                c.play_requested = value
            elif action == "environment":
                if value not in ("studio", "lounge", "cinema", "custom"):
                    raise ValueError("Unknown environment")
                if value == "cinema":
                    if c.environment != "cinema":
                        self._set_c(c, "prev_environment", c.environment)
                    c.environment = "cinema"
                    c.theater_mode = True
                    self._set_c(c, "immersion", 1.0)
                else:
                    c.environment = value
                    self._set_c(c, "prev_environment", value)
                    c.theater_mode = False
                    if self._get_c(c, "immersion", 0.0) >= 0.99:
                        self._set_c(c, "immersion", 0.0)
            elif action == "immersion":
                v = number(value, 0.0, 1.0)
                self._set_c(c, "immersion", v)
                if v >= 0.999:
                    if c.environment != "cinema":
                        self._set_c(c, "prev_environment", c.environment)
                    c.theater_mode = True
                else:
                    c.theater_mode = False
                    if c.environment == "cinema":
                        prev = self._get_c(c, "prev_environment", "studio")
                        c.environment = prev if prev in ("studio", "lounge", "custom") else "studio"
            elif action == "theater":
                if not isinstance(value, bool):
                    raise ValueError("Expected a switch")
                c.theater_mode = value
                if value:
                    self._set_c(c, "immersion", 1.0)
                else:
                    if self._get_c(c, "immersion", 0.0) >= 0.99:
                        self._set_c(c, "immersion", 0.0)
                    if c.environment == "cinema":
                        prev = self._get_c(c, "prev_environment", "studio")
                        c.environment = prev if prev in ("studio", "lounge", "custom") else "studio"
            elif action == "ambient_light":
                if isinstance(value, bool):
                    self._set_c(c, "ambient_lighting", value)
                else:
                    val = number(value, 0.0, 1.0)
                    self._set_c(c, "ambient_intensity", val)
                    self._set_c(c, "ambient_lighting", val > 0.001)
            elif action == "depth_card":
                if not isinstance(value, bool):
                    raise ValueError("Expected a switch")
                self._set_c(c, "depth_card_enabled", value)
            elif action == "spatial_audio":
                if not isinstance(value, bool):
                    raise ValueError("Expected a switch")
                self._set_c(c, "spatial_audio", value)
            elif action == "audio_output":
                out_mode = str(value or "").strip().lower()
                if out_mode not in ("pc", "phone", "both"):
                    raise ValueError("Audio output must be pc, phone, or both")
                self._set_c(c, "audio_output", out_mode)
            elif action == "recenter":
                c.sv_recenter_seq += 1
                c.recenter_6dof_req = True
            else:
                switches = {"subtitles": "subs_enabled", "mirror": "mirror_enabled", "gaze": "gaze_enabled",
                            "blur": "menu_blur"}
                if action == "sharpen":
                    c.pc_sharpen = number(value, 0, 1)
                elif action in switches and isinstance(value, bool):
                    setattr(c, switches[action], value)
                else:
                    raise ValueError("Unknown menu command")
        if action in MUTATING_ACTIONS:
            self.last_send = 0.0

    def step_media(self, delta: int) -> bool:
        with self.lock:
            frame_kind = self.frame_state.get("mediaKind", "none")
        with self.content_lock:
            cur_path = self.content.media_path or ""
        is_image = frame_kind == "image" or (bool(cur_path) and Path(cur_path).suffix.lower() in IMAGE_EXTENSIONS)
        kind_filter = "image" if is_image else None
        row = self.library.next_prev(cur_path, delta, kind_filter=kind_filter)
        if row is None and cur_path:
            parent = Path(cur_path).parent
            if parent.is_dir():
                siblings = sorted(
                    (
                        p for p in parent.iterdir()
                        if p.is_file() and not p.is_symlink() and p.suffix.lower() in IMAGE_EXTENSIONS
                    ),
                    key=lambda p: p.stem.casefold(),
                )
                if siblings:
                    try:
                        cur_res = str(Path(cur_path).resolve()).casefold()
                    except OSError:
                        cur_res = cur_path.casefold()
                    idx = None
                    for i, sp in enumerate(siblings):
                        if str(sp.resolve()).casefold() == cur_res:
                            idx = i
                            break
                    target_p = siblings[0 if delta >= 0 else -1] if idx is None else siblings[(idx + int(delta)) % len(siblings)]
                    from media_player import detect_media_layout
                    row = {
                        "path": str(target_p.resolve()),
                        "format": detect_media_layout(target_p),
                        "kind": "image",
                    }
        if row is None:
            return False
        kind = row.get("kind") or ("image" if Path(row["path"]).suffix.lower() in IMAGE_EXTENSIONS else "video")
        with self.content_lock:
            self.content.media_path = row["path"]
            self.content.media_layout = row.get("format", "auto")
            self.content.mode = "media"
        with self.lock:
            self.frame_state["mediaKind"] = kind
        self.last_send = 0.0
        return True

    def _send_catalog_page(self, ch, kind, offset, query, wait, media_filter="all"):
        if ch is not self.channel:
            return
        if wait and not self.library.ready.wait(30.):
            ch.message(CATALOG, {"kind": kind, "reset": True, "done": True, "error": "Library scan timed out"}, low=True)
            return
        if kind == "media":
            page = self.library.page(kind, offset, query, media_filter=media_filter)
        else:
            page = self.library.page(kind, offset, query)
        items = page.pop("items")
        ch.message(CATALOG, {**page, "reset": True}, low=True)
        for row in items:
            ch.message(CATALOG, {"kind": kind, "item": row}, low=True)
        ch.message(CATALOG, {"kind": kind, "done": True}, low=True)

    def _send_asset(self, ch, kind, key, known=""):
        result = self.library.thumbnail(kind, key)
        if result is None or ch is not self.channel:
            return
        digest, data = result
        if digest == known:
            return
        try:
            total = (len(data)+511)//512
            for index in range(total):
                packet = {"kind": kind, "id": key, "hash": digest, "index": index, "total": total,
                          "data": base64.b64encode(data[index*512:(index+1)*512]).decode("ascii")}
                while not ch.message(ASSET, packet, low=True):
                    if self.stop.wait(.02) or ch is not self.channel:
                        return
        except OSError:
            pass

    def close(self):
        self.library.close()
        if self.windows: self.windows.close()
