"""PC VR streaming host: ADB reverse, 500Hz pose listener, pipelined RTX 4060 render + NVENC, live keyboard calibration."""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from desktop_capture import DesktopCapturer
from gaze_input import GazeHit, GazeMouseController
from hand_pinch import HandPinchWorker, PinchState
from media_player import MEDIA_LAYOUTS, MediaPlayer
from media_session import MediaSession
from nvenc_encoder import NvencZeroLatencyEncoder
from opentrack_bridge import OpenTrackSender
from adaptive_quality import AdaptiveQuality
from clipboard_sync import ClipboardSyncService
from clip_recorder import ClipRecorder
from clock_sync import ClockSyncEstimator
from device_profiles import resolve_device_profile
from skybox_env import SkyboxLoader
from menu_protocol import ControlChannel, MessageReader, INPUT_ACTION_MENU_HELLO, MENU_MAGIC
from menu_service import MenuService
from protocol import (
    CALIB_ACTION_RECENTER,
    CALIB_ACTION_TOGGLE_ATW,
    CALIB_ACTION_TOGGLE_WARP,
    CALIB_FLAG_SYNC_STATES,
    CALIB_STATE_ATW_ON,
    CALIB_STATE_GRID_ON,
    CALIB_STATE_PREDICT_ON,
    CALIB_STATE_WARP_ON,
    DISCOVERY_PORT,
    FLAG_CODEC_HEVC,
    FLAG_KEYFRAME,
    INPUT_ACTION_BUTTON_STATE,
    INPUT_ACTION_CLICK,
    INPUT_ACTION_DICTATE,
    INPUT_ACTION_DOUBLE_CLICK,
    INPUT_ACTION_GAZE_AUTOHIDE,
    INPUT_ACTION_KB_ACTIVE,
    INPUT_ACTION_KEY_UNICODE,
    INPUT_ACTION_KEY_VK,
    INPUT_ACTION_MEDIA_SEEK,
    INPUT_ACTION_MENU,
    INPUT_ACTION_PEEK,
    INPUT_ACTION_RECENTER,
    INPUT_ACTION_RIGHT_CLICK,
    INPUT_ACTION_SCROLL,
    INPUT_ACTION_THEATER_MODE,
    INPUT_ACTION_THERMAL_HINT,
    INPUT_MAGIC,
    INPUT_STRUCT,
    POSE_MAGIC,
    POSE_PORT,
    POSE_STRUCT,
    SYNC_MAGIC,
    UPLINK_FLAG_END,
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_KIND_MIC_ADPCM,
    UPLINK_KIND_MIC_PCM16,
    UPLINK_MAGIC,
    VIDEO_PORT,
    CalibrationPacket,
    ClockSyncPacket,
    InputPacket,
    PosePacket,
    VideoFrameHeader,
    quat_normalize,
)
from spatial_audio import BinauralAudioMixer
from spectator_mirror import SpectatorMirror
from wasapi_capture import AudioRouter, MultiSourceWasapiManager, get_hwnd_pid
from steamvr_bridge import (
    SV_BTN_A,
    SV_BTN_GRIP,
    SV_BTN_RECENTER,
    SV_BTN_SYSTEM,
    SV_BTN_TRIGGER,
    SteamVRBridge,
)
from stereo_renderer import StereoTestRenderer
from subtitles import SrtSubtitleTrack, SubtitleOverlayRasterizer, find_adjacent_srt
from phone_vio_6dof import PhoneVio6DoF, apply_yaw_bias_to_quat
from voice_whisper import VoiceUplinkSession
from webcam_6dof import WebcamService
from wifi_auth import (
    AUTH_ROLE_POSE,
    AUTH_ROLE_VIDEO,
    AuthRateLimiter,
    authenticate_server_conn,
    derive_auth_key,
    load_or_create_pair_code,
    save_pair_code,
)
from wifi_discovery import WifiDiscoveryBeacon

CALIB_PATH = Path(__file__).resolve().with_name("calib.json")


@dataclass(slots=True)
class PoseState:
    seq_id: int = 0
    client_ts_ns: int = 0
    qw: float = 1.0
    qx: float = 0.0
    qy: float = 0.0
    qz: float = 0.0
    packets_received: int = 0


@dataclass(slots=True)
class CalibState:
    seq: int = 1
    screen_ipd_mm: float = 71.5
    zoom: float = 0.87
    k1: float = 0.55
    k2: float = -0.04
    cam_ipd_mm: float = 64.0
    render_fov_deg: float = 110.0
    view_fov_deg: float = 96.0
    ca_offset: float = 0.012
    atw_enabled: bool = True
    warp_enabled: bool = True
    predict_enabled: bool = False
    show_grid: bool = False

    def build_action_flags(self, extra_actions: int = 0) -> int:
        flags = extra_actions | CALIB_FLAG_SYNC_STATES
        if self.atw_enabled:
            flags |= CALIB_STATE_ATW_ON
        if self.warp_enabled:
            flags |= CALIB_STATE_WARP_ON
        if self.predict_enabled:
            flags |= CALIB_STATE_PREDICT_ON
        if self.show_grid:
            flags |= CALIB_STATE_GRID_ON
        return flags


DESKTOP_LAYOUTS = ("flat", "sbs", "ou", "sbs_immersive", "ultrawide")


@dataclass(slots=True)
class ContentState:
    mode: str = "desktop"
    desktop_layout: str = "flat"
    media_layout: str = "auto"
    screen_arc_deg: float = 95.0
    screen_distance_m: float = 2.2
    media_path: str | None = None
    window_title: str | None = None
    capture_max_width: int = 1920
    synthetic_desktop: bool = False
    toggle_pause_req: bool = False
    seek_delta_sec: float = 0.0
    cycle_media_layout_req: bool = False
    gaze_enabled: bool = True
    gaze_follow: bool = True
    auto_hide_gaze: bool = True
    theater_mode: bool = False
    pc_sharpen: float = 0.0
    thermal_fps_cap: int = 0
    kb_active: bool = False
    menu_active: bool = False
    capture_owner: str = "none"
    capture_deadline: float = 0.0
    input_integrity_blocked: bool = False
    play_requested: bool | None = None
    environment: str = "studio"
    prev_environment: str = "studio"
    immersion: float = 0.0
    custom_skybox_path: str | None = None
    ambient_lighting: bool = True
    ambient_intensity: float = 0.35
    depth_card_enabled: bool = False
    menu_blur: bool = True
    menu_anchor: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0)
    menu_rect: tuple[float, float, float, float] = (68.0, 42.0, -4.0, 3.2)
    subs_enabled: bool = True
    spatial_audio: bool = True
    audio_output: str = "pc"
    record_requested: bool = False
    srt_path: str | None = None
    mirror_enabled: bool = False
    track_6dof: bool = False
    peek_enabled: bool = False
    recenter_6dof_req: bool = False
    pos_x: float = 0.0
    pos_y: float = 0.0
    pos_z: float = 0.0
    has_6dof: bool = False
    sv_buttons: int = 0
    sv_button_until: float = 0.0
    sv_recenter_seq: int = 0
    # Phase 13 state fields (all default OFF/idle; peek_enabled remains dedicated to --peek laptop webcam)
    phone_peek: bool = False
    voice_mode: str = "off"
    cam_mix: float = 0.0
    cam_backdrop: bool = False
    hand_pinch: bool = False
    cam_6dof: bool = False
    cam_6dof_tracking: bool = False
    cam_6dof_fallback: str = ""
    cam_fps: int = 0
    cam_fps_received: bool = False
    skin_c: float = 0.0
    dim_room: bool = False
    voice_backend: str = "unavailable"
    last_voice_text: str = ""
    voice_seq: int = 0
    voice_ui_action: str = ""
    voice_search_query: str = ""


def _apply_theater_mode(content: ContentState, enabled: bool) -> None:
    content.theater_mode = bool(enabled)
    if content.theater_mode:
        if content.environment != "cinema":
            content.prev_environment = content.environment
        content.immersion = 1.0
    else:
        if content.immersion >= 0.99:
            content.immersion = 0.0
        if content.environment == "cinema":
            content.environment = content.prev_environment or "studio"


class PhoneVioWorker:
    """Lazy 1-slot latest-wins worker for `PhoneVio6DoF`; zero threads until `start()`."""

    def __init__(self, vio: PhoneVio6DoF) -> None:
        self.vio = vio
        self._cv = threading.Condition()
        self._pending: tuple[int, int, int, int, bytes] | None = None
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run_loop, name="PhoneVioWorker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_ev.set()
        with self._cv:
            self._pending = None
            self._cv.notify_all()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None

    def submit_uplink(self, stream_kind: int, flags: int, seq: int, ts_ns: int, payload: bytes) -> None:
        with self._cv:
            self._pending = (stream_kind, flags, seq, ts_ns, bytes(payload))
            self._cv.notify()

    def _run_loop(self) -> None:
        while not self._stop_ev.is_set():
            with self._cv:
                while self._pending is None and not self._stop_ev.is_set():
                    self._cv.wait(timeout=0.1)
                if self._stop_ev.is_set():
                    break
                item = self._pending
                self._pending = None
            if item is None:
                continue
            stream_kind, flags, seq, ts_ns, payload = item
            self.vio.process_uplink(stream_kind, flags, seq, ts_ns, payload)


class VoiceUplinkWorker:
    """Lazy bounded worker offloading VRU1 mic buffering/transcription from pose socket."""

    def __init__(self, session: VoiceUplinkSession, menu_service: MenuService | None = None) -> None:
        self.session = session
        self.menu_service = menu_service
        self._q: queue.Queue[tuple[int, int, int, int, bytes, bool, bool]] = queue.Queue(maxsize=256)
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._stop_ev.clear()
            self._thread = threading.Thread(target=self._run_loop, name="VoiceUplinkWorker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_ev.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def submit(
        self,
        stream_kind: int,
        flags: int,
        seq: int,
        ts_ns: int,
        payload: bytes,
        *,
        kb_active: bool = False,
        search_active: bool = False,
    ) -> None:
        if not self.running:
            self.start()
        try:
            self._q.put_nowait((stream_kind, flags, seq, ts_ns, bytes(payload), kb_active, search_active))
        except queue.Full:
            try:
                self._q.get_nowait()
                self._q.put_nowait((stream_kind, flags, seq, ts_ns, bytes(payload), kb_active, search_active))
            except queue.Empty:
                pass

    def _run_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                stream_kind, flags, seq, ts_ns, payload, kb_active, search_active = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            intent = self.session.feed_frame(
                stream_kind, flags, seq, ts_ns, payload,
                kb_active=kb_active, search_active=search_active,
            )
            if intent is not None and self.menu_service is not None:
                self.menu_service.apply_voice_intent(intent)


def dispatch_uplink_packet(
    raw_pkt: tuple[int, int, int, int, bytes],
    content_lock: threading.Lock,
    content: ContentState,
    *,
    voice_session: VoiceUplinkSession | None = None,
    menu_service: MenuService | None = None,
    hand_pinch: HandPinchWorker | None = None,
    phone_vio: PhoneVio6DoF | None = None,
    vio_worker: PhoneVioWorker | None = None,
    voice_worker: VoiceUplinkWorker | None = None,
) -> None:
    """Route decoded VRU1 `(stream_kind, flags, seq, ts_ns, payload)` without blocking pose ingestion."""
    stream_kind, flags, seq, ts_ns, payload = raw_pkt
    if stream_kind in (UPLINK_KIND_MIC_PCM16, UPLINK_KIND_MIC_ADPCM):
        with content_lock:
            v_mode = content.voice_mode
            kb_act = content.kb_active
            search_act = content.capture_owner == "local_keyboard"
        sess = voice_session if voice_session is not None else (menu_service.voice_session if menu_service is not None else None)
        if sess is None or (v_mode == "off" and not (flags & UPLINK_FLAG_END)):
            return
        if voice_worker is not None:
            voice_worker.submit(
                stream_kind, flags, seq, ts_ns, payload,
                kb_active=kb_act, search_active=search_act,
            )
        else:
            intent = sess.feed_frame(
                stream_kind, flags, seq, ts_ns, payload,
                kb_active=kb_act, search_active=search_act,
            )
            if intent is not None and menu_service is not None:
                menu_service.apply_voice_intent(intent)
        return

    if stream_kind in (UPLINK_KIND_CAM_GRAY8, UPLINK_KIND_CAM_JPEG):
        with content_lock:
            want_pinch = content.hand_pinch
            want_6dof = content.cam_6dof
        if want_pinch and hand_pinch is not None and hand_pinch.available:
            hand_pinch.submit_uplink(stream_kind, flags, seq, ts_ns, payload)
        if want_6dof:
            if vio_worker is not None:
                vio_worker.submit_uplink(stream_kind, flags, seq, ts_ns, payload)
            elif phone_vio is not None:
                phone_vio.process_uplink(stream_kind, flags, seq, ts_ns, payload)


def apply_hand_pinch_to_gaze(
    pinch_st: PinchState,
    gaze: GazeMouseController,
    renderer: StereoTestRenderer,
    *,
    gaze_on: bool,
    gaze_follow: bool,
    kb_open: bool,
    menu_active: bool,
    input_integrity_blocked: bool,
) -> bool:
    """Arbitrate hand-pinch ray over head-gaze when hand is detected; returns True if hand drove cursor."""
    if not pinch_st.detected:
        return False
    renderer.gaze_uv = (pinch_st.u, pinch_st.v)
    renderer.gaze_active = 1.0 if (gaze_on and not kb_open) else 0.0
    hit = GazeHit(hit=True, u=pinch_st.u, v=pinch_st.v)
    gaze.last_hit = hit
    if gaze.enabled and gaze_follow and not kb_open:
        px, py = gaze._target_pixel(hit)
        if gaze._last_set_pos is None or abs(px - gaze._last_set_pos[0]) >= 2 or abs(py - gaze._last_set_pos[1]) >= 2:
            gaze.backend.move_cursor(px, py)
            gaze._last_set_pos = (px, py)
    if pinch_st.just_pressed and not menu_active and not kb_open and not input_integrity_blocked:
        gaze.perform_click("left")
    return True


def sample_y_luma_01(y_buf: bytes | bytearray | memoryview) -> float:
    """Compute strided TV-range [16..235] -> [0.0..1.0] average luma on NV12 Y plane."""
    if not y_buf:
        return 0.15
    samples = memoryview(y_buf)[::4099]
    if not samples:
        return 0.15
    avg = sum(samples) / float(len(samples))
    return max(0.0, min(1.0, (avg - 16.0) / 219.0))


def sync_media_subtitles(
    media_path: str | None,
    explicit_srt_path: str | None,
    sub_track: SrtSubtitleTrack | None,
    sub_raster: SubtitleOverlayRasterizer | None,
    renderer: StereoTestRenderer | None = None,
) -> tuple[SrtSubtitleTrack | None, SubtitleOverlayRasterizer | None, int | None]:
    """Auto-load adjacent `.srt` on media switch unless an explicit CLI `--srt` was provided."""
    if explicit_srt_path:
        return sub_track, sub_raster, None
    adj_srt = find_adjacent_srt(media_path) if media_path else None
    if adj_srt is not None and adj_srt.is_file():
        if sub_track is None or sub_track.source_path != str(adj_srt):
            try:
                sub_track = SrtSubtitleTrack.from_file(adj_srt)
            except Exception as exc:
                print(f"[subs] warning: could not load {adj_srt}: {exc}")
                if renderer is not None:
                    renderer.clear_subtitle()
                return None, sub_raster, 0
            if sub_raster is None:
                sub_raster = SubtitleOverlayRasterizer(1280, 180)
            if renderer is not None:
                renderer.clear_subtitle()
            print(f"[subs] loaded {len(sub_track.cues)} cues from {adj_srt}")
            return sub_track, sub_raster, -1
        return sub_track, sub_raster, None
    if renderer is not None:
        renderer.clear_subtitle()
    return None, sub_raster, 0


def apply_projection_layout(renderer: StereoTestRenderer, mode: str, layout: str) -> None:
    """Configure `StereoTestRenderer` projection geometry & stereo mapping for active Phase 3/5 mode."""
    renderer.ultrawide_desktop = (mode == "desktop" and layout == "ultrawide")
    if mode == "scene":
        renderer.content_mode = "scene"
        return
    if mode == "steamvr":
        renderer.content_mode = "sphere"
        renderer.sphere_mode = 3
        return
    if mode == "mtp":
        renderer.content_mode = "mtp"
        return
    if layout in ("vr180", "vr360", "vr360_tb", "sbs_immersive"):
        renderer.content_mode = "sphere"
        renderer.sphere_mode = {
            "vr180": 0,
            "vr360": 1,
            "vr360_tb": 2,
            "sbs_immersive": 3,
        }[layout]
        return
    renderer.content_mode = "cinema"
    renderer.cinema_stereo = {"flat": 0, "sbs": 1, "ou": 2, "ultrawide": 0}.get(layout, 0)


def load_calib(path: Path = CALIB_PATH) -> CalibState:
    if not path.is_file():
        return CalibState()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return CalibState(
            screen_ipd_mm=float(raw.get("screen_ipd_mm", 71.5)),
            zoom=float(raw.get("zoom", 0.87)),
            k1=float(raw.get("k1", 0.55)),
            k2=float(raw.get("k2", -0.04)),
            cam_ipd_mm=float(raw.get("cam_ipd_mm", 64.0)),
            render_fov_deg=float(raw.get("render_fov_deg", 110.0)),
            view_fov_deg=float(raw.get("view_fov_deg", 96.0)),
            ca_offset=float(raw.get("ca_offset", 0.012)),
            atw_enabled=bool(raw.get("atw_enabled", True)),
            warp_enabled=bool(raw.get("warp_enabled", True)),
            predict_enabled=bool(raw.get("predict_enabled", False)),
        )
    except Exception as exc:
        print(f"[calib] warning: could not load {path}: {exc}")
        return CalibState()


def save_calib(calib: CalibState, path: Path = CALIB_PATH) -> None:
    data = asdict(calib)
    data.pop("seq", None)
    data.pop("show_grid", None)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


@dataclass(slots=True)
class RenderSlot:
    y_buf: bytearray
    uv_buf: bytearray
    frame_id: int = 0
    seq_id: int = 0
    echo_ts: int = 0
    qw: float = 1.0
    qx: float = 0.0
    qy: float = 0.0
    qz: float = 0.0
    render_ms: float = 0.0


@dataclass(slots=True)
class EncodedSlot:
    frame_id: int
    seq_id: int
    echo_ts: int
    qw: float
    qx: float
    qy: float
    qz: float
    render_ms: float
    enc_ms: float
    payload: bytes
    is_key: bool


_ADB_SERVER_PORT = 5037
_ADB_START_TIMEOUT_S = 15.0
_ADB_CMD_TIMEOUT_S = 8.0


def find_adb() -> str | None:
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidate = Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("adb")


def _bind_tcp_listener(bind_host: str, port: int) -> socket.socket:
    """Bind a TCP listener exclusively on Windows so a second server cannot steal connections silently."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((bind_host, port))
    except OSError as exc:
        srv.close()
        raise SystemExit(
            f"[net] ERROR: Port {port} is already in use by another process ({exc}). "
            "Close the previous server.py window and retry."
        ) from exc
    srv.listen(2)
    return srv


def _is_adb_daemon_listening(port: int = _ADB_SERVER_PORT) -> bool:
    """Return True when the local ADB daemon socket (`127.0.0.1:5037`) accepts connections."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            return True
    except OSError:
        return False


def _adb_has_transport_fault(text: str) -> bool:
    low = text.lower()
    return any(
        needle in low
        for needle in ("protocol fault", "failed to read response", "cannot connect to daemon", "connection reset")
    )


def _adb_reset_daemon(adb: str, no_win: int) -> bool:
    """Kill a wedged ADB server on `tcp:5037` and wait for a clean daemon start."""
    try:
        subprocess.run(
            [adb, "kill-server"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5.0,
            creationflags=no_win,
        )
    except Exception:
        pass
    try:
        res = subprocess.run(
            [adb, "start-server"],
            check=False,
            capture_output=True,
            text=True,
            timeout=_ADB_START_TIMEOUT_S,
            creationflags=no_win,
        )
        combined = f"{res.stdout}\n{res.stderr}"
        return res.returncode == 0 and not _adb_has_transport_fault(combined)
    except Exception:
        return False


def _adb_reverse_missing(adb: str, pose_port: int, video_port: int, no_win: int) -> bool:
    """Return True when `adb reverse` tunnels need to be restored or the ADB daemon died."""
    # Never trigger an implicit cold `adb start-server` inside a short poll; let setup_adb_reverse() start it cleanly.
    if not _is_adb_daemon_listening():
        return True
    try:
        res = subprocess.run(
            [adb, "reverse", "--list"],
            capture_output=True,
            text=True,
            timeout=6.0,
            creationflags=no_win,
        )
        if res.returncode != 0:
            err = (res.stderr or "").lower()
            if any(tok in err for tok in ("no devices", "offline", "unauthorized")):
                return False
            return True
        return (f"tcp:{pose_port}" not in res.stdout) or (f"tcp:{video_port}" not in res.stdout)
    except Exception:
        return True


def setup_adb_reverse(pose_port: int = POSE_PORT, video_port: int = VIDEO_PORT) -> bool:
    adb = find_adb()
    if not adb:
        print("[adb] adb.exe not found; skipping automatic adb reverse.")
        return False
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        try:
            st = subprocess.run(
                [adb, "start-server"],
                check=False,
                capture_output=True,
                text=True,
                timeout=_ADB_START_TIMEOUT_S,
                creationflags=no_win,
            )
            need_reset = st.returncode != 0 or _adb_has_transport_fault(f"{st.stdout}\n{st.stderr}")
        except subprocess.TimeoutExpired:
            need_reset = True

        if need_reset and not _adb_reset_daemon(adb, no_win):
            print(
                "[adb] ERROR: USB ADB daemon failed to start! "
                "Replug the phone USB cable — phone will show WAIT screen until USB recovers."
            )
            return False

        try:
            devs = subprocess.run(
                [adb, "devices"],
                capture_output=True,
                text=True,
                timeout=_ADB_CMD_TIMEOUT_S,
                creationflags=no_win,
            )
            dev_bad = devs.returncode != 0 or _adb_has_transport_fault(f"{devs.stdout}\n{devs.stderr}")
        except subprocess.TimeoutExpired:
            dev_bad = True
            devs = None  # type: ignore[assignment]

        if dev_bad:
            if not _adb_reset_daemon(adb, no_win):
                print(
                    "[adb] ERROR: USB ADB transport hung/timed out! "
                    "Replug the phone USB cable — phone will show black screen until USB recovers."
                )
                return False
            devs = subprocess.run(
                [adb, "devices"],
                capture_output=True,
                text=True,
                timeout=_ADB_CMD_TIMEOUT_S,
                creationflags=no_win,
            )

        online = [ln.strip() for ln in devs.stdout.splitlines() if "\tdevice" in ln]
        for _ in range(4):
            if online:
                break
            time.sleep(0.25)
            devs = subprocess.run(
                [adb, "devices"],
                capture_output=True,
                text=True,
                timeout=_ADB_CMD_TIMEOUT_S,
                creationflags=no_win,
            )
            online = [ln.strip() for ln in devs.stdout.splitlines() if "\tdevice" in ln]
        if not online:
            print(
                "[adb] ERROR: No authorized USB Android device found! "
                "Replug USB / unlock phone / check USB Debugging — phone will show black WAIT screen until USB connects."
            )
            return False

        all_ok = True
        for port in (pose_port, video_port):
            res = subprocess.run(
                [adb, "reverse", f"tcp:{port}", f"tcp:{port}"],
                capture_output=True,
                text=True,
                timeout=_ADB_CMD_TIMEOUT_S,
                creationflags=no_win,
            )
            if res.returncode == 0:
                print(f"[adb] reverse tcp:{port} -> tcp:{port} active")
            else:
                all_ok = False
                print(f"[adb] ERROR: reverse tcp:{port} failed: {res.stderr.strip()}")
        return all_ok
    except subprocess.TimeoutExpired:
        print(
            "[adb] ERROR: USB ADB transport hung/timed out! "
            "Run 'adb kill-server' or replug the phone USB cable — phone will show black screen until USB recovers."
        )
        return False
    except Exception as exc:
        print(f"[adb] reverse setup skipped: {exc}")
        return False


def handle_input_packet(
    pkt: InputPacket,
    content_lock: threading.Lock,
    content: ContentState,
    gaze: GazeMouseController,
) -> None:
    """Dispatch lossless JioDive clicker / gamepad event onto active VR mode."""
    with content_lock:
        if content.capture_deadline and time.monotonic() >= content.capture_deadline:
            content.menu_active = content.kb_active = False
            content.capture_owner = "none"
            content.capture_deadline = 0.0
            content.sv_buttons = 0
        if content.menu_active and pkt.action not in (INPUT_ACTION_THERMAL_HINT, INPUT_ACTION_RECENTER):
            return
        if content.input_integrity_blocked and pkt.action in (
            INPUT_ACTION_KEY_UNICODE, INPUT_ACTION_KEY_VK, INPUT_ACTION_DICTATE,
            INPUT_ACTION_CLICK, INPUT_ACTION_RIGHT_CLICK, INPUT_ACTION_DOUBLE_CLICK, INPUT_ACTION_SCROLL,
        ):
            return
    if pkt.action == INPUT_ACTION_KEY_UNICODE:
        gaze.send_unicode_codepoint(int(pkt.flags))
        return
    if pkt.action == INPUT_ACTION_KEY_VK:
        gaze.tap_virtual_key(int(pkt.flags))
        return
    if pkt.action == INPUT_ACTION_DICTATE:
        gaze.trigger_dictation()
        return

    with content_lock:
        mode = content.mode
        if pkt.action == INPUT_ACTION_RECENTER:
            content.sv_recenter_seq += 1
            content.sv_buttons |= SV_BTN_RECENTER
            content.sv_button_until = time.perf_counter() + 0.08
            content.recenter_6dof_req = True
            return
        if pkt.action == INPUT_ACTION_PEEK:
            if pkt.flags == 1:
                content.peek_enabled = True
            elif pkt.flags == 2:
                content.peek_enabled = False
            else:
                content.peek_enabled = not content.peek_enabled
            print(f"[peek] webcam passthrough -> {'ON' if content.peek_enabled else 'OFF'}")
            return
        if pkt.action == INPUT_ACTION_THEATER_MODE:
            if pkt.flags == 1:
                _apply_theater_mode(content, True)
            elif pkt.flags == 2:
                _apply_theater_mode(content, False)
            else:
                _apply_theater_mode(content, not content.theater_mode)
            print(f"[cinema] theater lights void -> {'ON' if content.theater_mode else 'OFF'}")
            return
        if pkt.action == INPUT_ACTION_GAZE_AUTOHIDE:
            if pkt.flags == 1:
                content.auto_hide_gaze = True
            elif pkt.flags == 2:
                content.auto_hide_gaze = False
            else:
                content.auto_hide_gaze = not content.auto_hide_gaze
            print(f"[gaze] movie stillness auto-hide -> {'ON' if content.auto_hide_gaze else 'OFF'}")
            return
        if pkt.action == INPUT_ACTION_BUTTON_STATE:
            content.sv_buttons = pkt.flags & 0x0F
            content.sv_button_until = 0.0
            return
        if pkt.action == INPUT_ACTION_THERMAL_HINT:
            content.thermal_fps_cap = pkt.flags if pkt.flags in (60, 120) else 0
            print(f"[thermal] phone governor -> scale={pkt.arg0:.2f} target_fps={pkt.flags} bat={pkt.arg1:.1f}C")
            return
        if pkt.action == INPUT_ACTION_KB_ACTIVE:
            content.kb_active = (pkt.flags & 1) != 0
            if content.kb_active:
                content.sv_buttons = 0
            print(f"[keybd] in-VR gaze keyboard -> {'OPEN' if content.kb_active else 'CLOSED'}")
            return
        if pkt.action == INPUT_ACTION_MEDIA_SEEK:
            if mode == "media":
                content.seek_delta_sec += pkt.arg0
            return
        if mode == "media" and pkt.action in (INPUT_ACTION_CLICK, INPUT_ACTION_DOUBLE_CLICK):
            content.toggle_pause_req = True
            return
        if mode == "steamvr":
            if pkt.action in (INPUT_ACTION_CLICK, INPUT_ACTION_DOUBLE_CLICK):
                content.sv_buttons = SV_BTN_TRIGGER | SV_BTN_A
                content.sv_button_until = time.perf_counter() + 0.09
            elif pkt.action == INPUT_ACTION_RIGHT_CLICK:
                content.sv_buttons = SV_BTN_GRIP
                content.sv_button_until = time.perf_counter() + 0.09
            elif pkt.action == INPUT_ACTION_MENU:
                content.sv_buttons = SV_BTN_SYSTEM
                content.sv_button_until = time.perf_counter() + 0.12
            return

    with content_lock:
        suppress_mouse = content.kb_active
    if suppress_mouse:
        return

    # Desktop Cinema / general Windows actions (run outside content_lock)
    if pkt.action == INPUT_ACTION_CLICK:
        gaze.perform_click("left")
    elif pkt.action == INPUT_ACTION_RIGHT_CLICK:
        gaze.perform_click("right")
    elif pkt.action == INPUT_ACTION_DOUBLE_CLICK:
        gaze.perform_click("double")
    elif pkt.action == INPUT_ACTION_SCROLL:
        gaze.perform_scroll(pkt.arg0 * 2.0)
    elif pkt.action == INPUT_ACTION_MENU:
        gaze.tap_escape()


def _serve_pose_connection(
    conn: socket.socket,
    addr: tuple[str, int] | tuple[str, ...],
    pose_lock: threading.Lock,
    pose: PoseState,
    pose_sock_holder: dict[str, socket.socket | None],
    calib_lock: threading.Lock,
    calib: CalibState,
    content_lock: threading.Lock,
    content: ContentState,
    gaze: GazeMouseController,
    steamvr: SteamVRBridge,
    opentrack: OpenTrackSender,
    stop_ev: threading.Event,
    idle_timeout_s: float = 10.0,
    menu_service: MenuService | None = None,
    hand_pinch: HandPinchWorker | None = None,
    phone_vio: PhoneVio6DoF | None = None,
    vio_worker: PhoneVioWorker | None = None,
    voice_session: VoiceUplinkSession | None = None,
    voice_worker: VoiceUplinkWorker | None = None,
) -> None:
    print(f"[pose] client connected from {addr}")
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.settimeout(1.0)
    conn = ControlChannel(conn)
    with calib_lock:
        old = pose_sock_holder["sock"]
        pose_sock_holder["sock"] = conn
        init_pkt = CalibrationPacket(
            seq=calib.seq,
            screen_ipd_mm=calib.screen_ipd_mm,
            zoom=calib.zoom,
            k1=calib.k1,
            k2=calib.k2,
            cam_ipd_mm=calib.cam_ipd_mm,
            render_fov_deg=calib.render_fov_deg,
            view_fov_deg=calib.view_fov_deg,
            ca_offset=calib.ca_offset,
            action_flags=calib.build_action_flags(0),
        ).pack()
    if old is not None and old is not conn:
        try:
            old.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            old.close()
        except OSError:
            pass
    try:
        conn.sendall(init_pkt)
    except OSError:
        pass

    reader = MessageReader()
    menu_negotiated = False
    pkt_size = POSE_STRUCT.size
    assert pkt_size == INPUT_STRUCT.size
    last_rx = time.monotonic()
    try:
        while not stop_ev.is_set():
            try:
                chunk = conn.recv(4096)
            except TimeoutError:
                if (time.monotonic() - last_rx) >= idle_timeout_s:
                    print(f"[pose] idle client {addr} timed out after {idle_timeout_s:.1f}s")
                    break
                continue
            if not chunk:
                break
            last_rx = time.monotonic()
            latest_pose: PosePacket | None = None
            pose_pkts = 0
            for magic, raw_pkt in reader.feed(chunk):
                if magic == INPUT_MAGIC:
                    inp = InputPacket.unpack(raw_pkt)
                    if inp.action == INPUT_ACTION_MENU_HELLO and menu_service is not None:
                        menu_service.attach(conn)
                        menu_negotiated = True
                    else:
                        handle_input_packet(inp, content_lock, content, gaze)
                elif magic == POSE_MAGIC:
                    latest_pose = PosePacket.unpack(raw_pkt)
                    pose_pkts += 1
                elif magic == SYNC_MAGIC:
                    sync_req = ClockSyncPacket.unpack(raw_pkt)
                    t2_ns = time.perf_counter_ns()
                    reply = ClockSyncPacket(
                        seq=sync_req.seq,
                        t1_client_ns=sync_req.t1_client_ns,
                        t2_host_ns=t2_ns,
                        t3_host_ns=time.perf_counter_ns(),
                    ).pack()
                    conn.sendall(reply)
                elif magic == UPLINK_MAGIC:
                    dispatch_uplink_packet(
                        raw_pkt,
                        content_lock,
                        content,
                        voice_session=voice_session,
                        menu_service=menu_service,
                        hand_pinch=hand_pinch,
                        phone_vio=phone_vio,
                        vio_worker=vio_worker,
                        voice_worker=voice_worker,
                    )
                elif menu_negotiated and menu_service is not None:
                    menu_service.receive(conn, magic, raw_pkt)
                else:
                    raise ValueError("Menu extension used before negotiation")

            if latest_pose is not None:
                qw, qx, qy, qz = quat_normalize(
                    latest_pose.qw, latest_pose.qx, latest_pose.qy, latest_pose.qz
                )
                with pose_lock:
                    pose.seq_id = latest_pose.seq_id
                    pose.client_ts_ns = latest_pose.client_ts_ns
                    pose.qw, pose.qx, pose.qy, pose.qz = qw, qx, qy, qz
                    pose.packets_received += pose_pkts
                with content_lock:
                    now = time.perf_counter()
                    if content.sv_button_until > 0.0 and now >= content.sv_button_until:
                        content.sv_buttons = 0
                        content.sv_button_until = 0.0
                    sv_btn = content.sv_buttons
                    sv_rec = content.sv_recenter_seq
                    px, py, pz = content.pos_x, content.pos_y, content.pos_z
                    has_6 = content.has_6dof
                    want_aruco_6 = content.track_6dof
                    want_cam_6dof = content.cam_6dof
                q_out = (qw, qx, qy, qz)
                if want_cam_6dof and phone_vio is not None:
                    phone_vio.update_imu_quat(qw, qx, qy, qz, latest_pose.client_ts_ns)
                    if not want_aruco_6:
                        yb = phone_vio.get_pose_state().yaw_bias_deg
                        if abs(yb) > 1e-4:
                            q_out = apply_yaw_bias_to_quat(q_out, yb)
                opentrack.send_quat(*q_out, pos_x_m=px, pos_y_m=py, pos_z_m=pz)
                with calib_lock:
                    ipd_m = calib.cam_ipd_mm * 0.001
                steamvr.write_pose(
                    *q_out,
                    buttons=sv_btn,
                    recenter_seq=sv_rec,
                    ipd_m=ipd_m,
                    px=px, py=py, pz=pz,
                    has_6dof=has_6,
                )
    except Exception as exc:
        print(f"[pose] client disconnected ({exc})")
    finally:
        was_current = False
        with calib_lock:
            if pose_sock_holder["sock"] is conn:
                pose_sock_holder["sock"] = None
                was_current = True
                ipd_m = calib.cam_ipd_mm * 0.001
        if was_current:
            with content_lock:
                content.sv_buttons = 0
                content.sv_button_until = 0.0
                sv_rec = content.sv_recenter_seq
                px, py, pz = content.pos_x, content.pos_y, content.pos_z
                has_6 = content.has_6dof
                want_aruco_6 = content.track_6dof
                want_cam_6dof = content.cam_6dof
            with pose_lock:
                qw, qx, qy, qz = pose.qw, pose.qx, pose.qy, pose.qz
            if want_cam_6dof and not want_aruco_6 and phone_vio is not None:
                yb = phone_vio.get_pose_state().yaw_bias_deg
                if abs(yb) > 1e-4:
                    qw, qx, qy, qz = apply_yaw_bias_to_quat((qw, qx, qy, qz), yb)
            steamvr.write_pose(qw, qx, qy, qz, buttons=0, recenter_seq=sv_rec, ipd_m=ipd_m, px=px, py=py, pz=pz, has_6dof=has_6)
        try:
            conn.close()
        except OSError:
            pass


def _pose_accept_loop(
    srv: socket.socket,
    pose_lock: threading.Lock,
    pose: PoseState,
    pose_sock_holder: dict[str, socket.socket | None],
    calib_lock: threading.Lock,
    calib: CalibState,
    content_lock: threading.Lock,
    content: ContentState,
    gaze: GazeMouseController,
    steamvr: SteamVRBridge,
    opentrack: OpenTrackSender,
    stop_ev: threading.Event,
    auth_key: bytes | None = None,
    rate_limiter: AuthRateLimiter | None = None,
    idle_timeout_s: float = 10.0,
    menu_service: MenuService | None = None,
    hand_pinch: HandPinchWorker | None = None,
    phone_vio: PhoneVio6DoF | None = None,
    vio_worker: PhoneVioWorker | None = None,
    voice_session: VoiceUplinkSession | None = None,
    voice_worker: VoiceUplinkWorker | None = None,
) -> None:
    srv.settimeout(0.5)
    while not stop_ev.is_set():
        try:
            conn, addr = srv.accept()
        except TimeoutError:
            continue
        except OSError:
            break
        if auth_key is not None:
            remote_ip = addr[0] if isinstance(addr, tuple) and addr else ""
            if not authenticate_server_conn(conn, auth_key, AUTH_ROLE_POSE, rate_limiter, remote_ip=remote_ip):
                print(f"[auth] rejected unauthenticated pose/control client from {addr}")
                try:
                    conn.close()
                except OSError:
                    pass
                continue
        threading.Thread(
            target=_serve_pose_connection,
            args=(
                conn, addr, pose_lock, pose, pose_sock_holder,
                calib_lock, calib, content_lock, content,
                gaze, steamvr, opentrack, stop_ev, idle_timeout_s, menu_service,
                hand_pinch, phone_vio, vio_worker, voice_session, voice_worker,
            ),
            daemon=True,
        ).start()


def _video_accept_loop(
    srv: socket.socket,
    client_lock: threading.Lock,
    client_holder: dict[str, socket.socket | None],
    force_idr_ev: threading.Event,
    stop_ev: threading.Event,
    is_wifi: bool = False,
    auth_key: bytes | None = None,
    rate_limiter: AuthRateLimiter | None = None,
) -> None:
    srv.settimeout(0.5)
    adb = find_adb() if not is_wifi else None
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    last_adb_check = time.monotonic()
    adb_poll_interval = 2.5
    while not stop_ev.is_set():
        try:
            conn, addr = srv.accept()
        except TimeoutError:
            if not is_wifi and adb:
                with client_lock:
                    disconnected = client_holder["sock"] is None
                now = time.monotonic()
                if disconnected and (now - last_adb_check) >= adb_poll_interval:
                    if _adb_reverse_missing(adb, POSE_PORT, VIDEO_PORT, no_win):
                        print("[adb] USB transport reset detected; restoring adb reverse tunnels...")
                        ok = setup_adb_reverse(POSE_PORT, VIDEO_PORT)
                        adb_poll_interval = 2.5 if ok else 6.0
                    else:
                        adb_poll_interval = 2.5
                    last_adb_check = time.monotonic()
            continue
        except OSError:
            break
        if auth_key is not None:
            remote_ip = addr[0] if isinstance(addr, tuple) and addr else ""
            if not authenticate_server_conn(conn, auth_key, AUTH_ROLE_VIDEO, rate_limiter, remote_ip=remote_ip):
                print(f"[auth] rejected unauthenticated video client from {addr}")
                try:
                    conn.close()
                except OSError:
                    pass
                continue
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Keep Wi-Fi SO_SNDBUF small (128 KB) so bufferbloat cannot hide 1-3s stalls before ABR triggers.
        snd_buf = 128 * 1024 if is_wifi else 2 * 1024 * 1024
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, snd_buf)
        if is_wifi:
            conn.settimeout(0.6)
        print(f"[video] client connected from {addr} (forcing IDR keyframe)")
        with client_lock:
            old = client_holder["sock"]
            client_holder["sock"] = conn
        if old is not None:
            try:
                old.close()
            except OSError:
                pass
        force_idr_ev.set()


def _parse_ctrl_bool(token: str) -> bool | None:
    low = token.strip().lower()
    if low in ("1", "true", "on", "yes"):
        return True
    if low in ("0", "false", "off", "no"):
        return False
    return None


def _stdin_control_loop(
    content_lock: threading.Lock,
    content: ContentState,
    calib_lock: threading.Lock,
    calib: CalibState,
    stop_ev: threading.Event,
    stdin_stream: Any = None,
) -> None:
    """Line-based control channel when launched headless with piped stdin (GUI launcher)."""
    stream = sys.stdin if stdin_stream is None else stdin_stream
    if stream is None:
        return
    try:
        if stream.isatty():
            return
    except Exception:
        pass

    while not stop_ev.is_set():
        try:
            line = stream.readline()
        except Exception:
            return
        if not line:
            return

        parts = line.strip().split()
        if not parts:
            continue
        verb = parts[0].upper()
        arg = parts[1] if len(parts) > 1 else ""

        if verb in ("QUIT", "EXIT"):
            print("[ctrl] quit requested")
            stop_ev.set()
            return
        if verb == "SHARPEN":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is not None:
                val = 0.45 if parsed_bool else 0.0
            else:
                try:
                    val = max(0.0, min(1.0, float(arg)))
                except ValueError:
                    continue
            with content_lock:
                content.pc_sharpen = round(val, 3)
            print(f"[clarity] PC pre-encode sharpen -> {val:.2f} (live)")
        elif verb == "GAZE":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is None:
                continue
            with content_lock:
                content.gaze_enabled = parsed_bool
            print(f"[gaze] hands-free gaze clicker -> {'ON' if parsed_bool else 'OFF'}")
        elif verb == "MIRROR":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is None:
                continue
            with content_lock:
                content.mirror_enabled = parsed_bool
            print(f"[mirror] PC spectator window -> {'ON' if parsed_bool else 'OFF'}")
        elif verb == "SUBS":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is None:
                continue
            with content_lock:
                content.subs_enabled = parsed_bool
            print(f"[subs] subtitles -> {'ON' if parsed_bool else 'OFF'}")
        elif verb == "RECENTER":
            with content_lock:
                content.recenter_6dof_req = True
            print("[calib] center requested via ctrl")
        elif verb == "THEATER":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is None:
                continue
            with content_lock:
                _apply_theater_mode(content, parsed_bool)
            print(f"[cinema] theater lights void -> {'ON' if parsed_bool else 'OFF'}")
        elif verb == "ENV":
            env_val = arg.strip().lower()
            if env_val not in ("studio", "lounge", "cinema", "custom"):
                continue
            with content_lock:
                if env_val == "cinema":
                    if content.environment != "cinema":
                        content.prev_environment = content.environment
                    content.environment = "cinema"
                    content.theater_mode = True
                    content.immersion = 1.0
                else:
                    content.environment = env_val
                    content.prev_environment = env_val
                    content.theater_mode = False
                    if content.immersion >= 0.99:
                        content.immersion = 0.0
            print(f"[env] environment -> {env_val}")
        elif verb == "IMMERSION":
            try:
                val = float(arg)
            except ValueError:
                continue
            if not math.isfinite(val):
                continue
            val = max(0.0, min(1.0, val))
            with content_lock:
                content.immersion = val
                if val >= 0.999:
                    if content.environment != "cinema":
                        content.prev_environment = content.environment
                    content.theater_mode = True
                else:
                    content.theater_mode = False
                    if content.environment == "cinema":
                        content.environment = content.prev_environment or "studio"
            print(f"[env] immersion -> {val:.2f}")
        elif verb == "AMBIENT":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is not None:
                with content_lock:
                    content.ambient_lighting = parsed_bool
                print(f"[env] ambient lighting -> {'ON' if parsed_bool else 'OFF'}")
            else:
                try:
                    val = float(arg)
                except ValueError:
                    continue
                if not math.isfinite(val):
                    continue
                val = max(0.0, min(1.0, val))
                with content_lock:
                    content.ambient_intensity = val
                    content.ambient_lighting = val > 0.0
                print(f"[env] ambient intensity -> {val:.2f}")
        elif verb == "AUTOHIDE":
            parsed_bool = _parse_ctrl_bool(arg)
            if parsed_bool is None:
                continue
            with content_lock:
                content.auto_hide_gaze = parsed_bool
            print(f"[gaze] movie stillness auto-hide -> {'ON' if parsed_bool else 'OFF'}")


def _keyboard_calib_loop(
    calib_lock: threading.Lock,
    calib: CalibState,
    content_lock: threading.Lock,
    content: ContentState,
    opentrack: OpenTrackSender,
    pose_sock_holder: dict[str, socket.socket | None],
    stop_ev: threading.Event,
) -> None:
    """Non-blocking Windows console hotkeys to switch Phase 3 modes and calibrate JioDive optics."""
    try:
        import msvcrt
    except ImportError:
        return
    if not sys.stdin or not sys.stdin.isatty():
        return

    print(
        "[keys]  [1]=Room [2]=Desktop [3]=Media [4]=SteamVR [5]=MTP | [G]=Gaze [B]=Theater [S]=PC Sharpen [P]=Mirror [L]=Subs | "
        "[F]=Format [[/]]=Arc [Space]=Pause [,/.]=Seek | [R]=Center [H]=OpenTrack"
    )
    while not stop_ev.is_set():
        if not msvcrt.kbhit():
            time.sleep(0.03)
            continue
        ch = msvcrt.getch()
        action = 0
        if ch in (b"\x00", b"\xe0"):
            ext = msvcrt.getch()
            key = {b"K": "left", b"M": "right", b"H": "up", b"P": "down"}.get(ext, "")
        else:
            key = ch.decode("ascii", errors="ignore").lower()

        if key in ("1", "2", "3", "4", "5", "6", "g", "b", "s", "p", "l", "n", "f", "[", "]", " ", ",", ".", "h"):
            if key == "h":
                on = opentrack.toggle()
                print(f"[opentrack] UDP {opentrack.host}:{opentrack.port} -> {'ON' if on else 'OFF'}")
                continue
            with content_lock:
                if key == "1":
                    content.mode = "scene"
                    print("[mode] switched to 3D Scene")
                elif key == "2":
                    content.mode = "desktop"
                    print(f"[mode] switched to Virtual Desktop Cinema ({content.desktop_layout}, arc={content.screen_arc_deg:.0f}deg)")
                elif key == "3":
                    content.mode = "media"
                    print(f"[mode] switched to VR Media Player (layout={content.media_layout})")
                elif key == "4":
                    content.mode = "steamvr"
                    print("[mode] switched to SteamVR DirectMode Bridge")
                elif key == "5":
                    content.mode = "mtp"
                    print("[mode] switched to MTP 240fps Camera Timing Target")
                elif key == "g":
                    content.gaze_enabled = not content.gaze_enabled
                    print(f"[gaze] hands-free gaze clicker -> {'ON' if content.gaze_enabled else 'OFF'}")
                elif key == "b":
                    _apply_theater_mode(content, not content.theater_mode)
                    print(f"[cinema] theater lights void -> {'ON' if content.theater_mode else 'OFF'}")
                elif key == "s":
                    content.pc_sharpen = 0.0 if content.pc_sharpen > 0.05 else 0.45
                    print(f"[clarity] PC pre-encode sharpen -> {content.pc_sharpen:.2f} (compare with phone post-decode CAS)")
                elif key == "p":
                    content.mirror_enabled = not content.mirror_enabled
                    print(f"[mirror] PC spectator window -> {'ON' if content.mirror_enabled else 'OFF'}")
                elif key == "l":
                    content.subs_enabled = not content.subs_enabled
                    print(f"[subs] subtitles -> {'ON' if content.subs_enabled else 'OFF'}")
                elif key == "6":
                    content.track_6dof = not content.track_6dof
                    print(f"[6dof] webcam ArUco tracking -> {'ON' if content.track_6dof else 'OFF'}")
                elif key == "n":
                    content.peek_enabled = not content.peek_enabled
                    print(f"[peek] webcam passthrough -> {'ON' if content.peek_enabled else 'OFF'}")
                elif key == "f":
                    if content.mode == "desktop":
                        idx = DESKTOP_LAYOUTS.index(content.desktop_layout) if content.desktop_layout in DESKTOP_LAYOUTS else 0
                        content.desktop_layout = DESKTOP_LAYOUTS[(idx + 1) % len(DESKTOP_LAYOUTS)]
                        print(f"[mode] desktop stereo layout -> {content.desktop_layout}")
                    elif content.mode == "media":
                        content.cycle_media_layout_req = True
                elif key == "[":
                    content.screen_arc_deg = max(55.0, round(content.screen_arc_deg - 5.0, 1))
                    print(f"[mode] cinema arc -> {content.screen_arc_deg:.0f} deg")
                elif key == "]":
                    content.screen_arc_deg = min(155.0, round(content.screen_arc_deg + 5.0, 1))
                    print(f"[mode] cinema arc -> {content.screen_arc_deg:.0f} deg")
                elif key == " ":
                    content.toggle_pause_req = True
                elif key == ",":
                    content.seek_delta_sec -= 10.0
                elif key == ".":
                    content.seek_delta_sec += 10.0
            continue

        changed = True
        should_save = True
        with calib_lock:
            if key in ("a", "left"):
                calib.screen_ipd_mm = max(52.0, round(calib.screen_ipd_mm - 0.5, 2))
            elif key in ("d", "right"):
                calib.screen_ipd_mm = min(78.0, round(calib.screen_ipd_mm + 0.5, 2))
            elif key in ("w", "up"):
                calib.zoom = min(1.30, round(calib.zoom + 0.02, 3))
            elif key in ("s", "down"):
                calib.zoom = max(0.55, round(calib.zoom - 0.02, 3))
            elif key == "q":
                calib.k1 = max(-0.25, round(calib.k1 - 0.02, 3))
            elif key == "e":
                calib.k1 = min(0.55, round(calib.k1 + 0.02, 3))
            elif key == "y":
                calib.k2 = max(-0.20, round(calib.k2 - 0.02, 3))
            elif key == "u":
                calib.k2 = min(0.30, round(calib.k2 + 0.02, 3))
            elif key == "o":
                calib.ca_offset = max(0.0, round(calib.ca_offset - 0.002, 4))
            elif key == "i":
                calib.ca_offset = min(0.04, round(calib.ca_offset + 0.002, 4))
            elif key == "z":
                calib.cam_ipd_mm = max(20.0, round(calib.cam_ipd_mm - 2.0, 1))
            elif key == "x":
                calib.cam_ipd_mm = min(120.0, round(calib.cam_ipd_mm + 2.0, 1))
            elif key == "c":
                calib.show_grid = not calib.show_grid
                should_save = False
            elif key == "r":
                action = CALIB_ACTION_RECENTER
                should_save = False
                with content_lock:
                    content.recenter_6dof_req = True
            elif key == "t":
                calib.atw_enabled = not calib.atw_enabled
                action = CALIB_ACTION_TOGGLE_ATW
            elif key == "v":
                calib.warp_enabled = not calib.warp_enabled
                action = CALIB_ACTION_TOGGLE_WARP
            elif key == "m":
                calib.predict_enabled = not calib.predict_enabled
            elif key == "k":
                save_calib(calib)
                print(f"[calib] saved to {CALIB_PATH}")
                should_save = False
            else:
                changed = False
                should_save = False

            if changed:
                calib.seq += 1
                pkt = CalibrationPacket(
                    seq=calib.seq,
                    screen_ipd_mm=calib.screen_ipd_mm,
                    zoom=calib.zoom,
                    k1=calib.k1,
                    k2=calib.k2,
                    cam_ipd_mm=calib.cam_ipd_mm,
                    render_fov_deg=calib.render_fov_deg,
                    view_fov_deg=calib.view_fov_deg,
                    ca_offset=calib.ca_offset,
                    action_flags=calib.build_action_flags(action),
                ).pack()
                if should_save:
                    save_calib(calib)
                sock = pose_sock_holder["sock"]
                if sock is not None:
                    try:
                        sock.sendall(pkt)
                    except OSError:
                        pass
                print(
                    f"[calib] screenIPD={calib.screen_ipd_mm:.1f}mm | zoom={calib.zoom:.2f} | "
                    f"k1={calib.k1:.2f} k2={calib.k2:.2f} CA={calib.ca_offset:.3f} | "
                    f"camIPD={calib.cam_ipd_mm:.1f}mm | Grid={'ON' if calib.show_grid else 'OFF'} | "
                    f"ATW={'ON' if calib.atw_enabled else 'OFF'} WARP={'ON' if calib.warp_enabled else 'OFF'} "
                    f"PRED={'ON' if calib.predict_enabled else 'OFF'}"
                    + (" | RECENTER" if action == CALIB_ACTION_RECENTER else "")
                )


def run_server(
    width: int = 3840,
    height: int = 1776,
    fps: int = 60,
    bitrate_mbps: float = 30.0,
    codec: str = "hevc",
    preset: str = "p1",
    bind_host: str = "127.0.0.1",
    use_adb: bool = True,
    screen_ipd_mm: float | None = None,
    cam_ipd_mm: float | None = None,
    content_mode: str = "desktop",
    media_input: str | None = None,
    stereo_layout: str = "auto",
    window_title: str | None = None,
    screen_arc_deg: float = 105.0,
    screen_distance_m: float = 1.9,
    capture_max_width: int = 1920,
    synthetic_desktop: bool = False,
    opentrack_enabled: bool = False,
    opentrack_host: str = "127.0.0.1",
    opentrack_port: int = 4242,
    adaptive_bitrate: bool = True,
    gaze_enabled: bool = True,
    pc_sharpen: float = 0.0,
    mirror_enabled: bool = False,
    srt_path: str | None = None,
    enable_6dof: bool = False,
    peek: bool = False,
    cam_index: int = 0,
    marker_mm: float = 36.0,
    pos_gain: float = 1.0,
    pair_pin: str | None = None,
    new_pair: bool = False,
) -> None:
    if use_adb:
        setup_adb_reverse(POSE_PORT, VIDEO_PORT)

    is_wifi = bind_host != "127.0.0.1"
    auth_key: bytes | None = None
    rate_limiter: AuthRateLimiter | None = None
    beacon: WifiDiscoveryBeacon | None = None
    if is_wifi or pair_pin is not None:
        if pair_pin is not None:
            active_pin = save_pair_code(pair_pin)
        else:
            active_pin = load_or_create_pair_code(rotate=new_pair)
        auth_key = derive_auth_key(active_pin)
        rate_limiter = AuthRateLimiter()
    if is_wifi:
        beacon = WifiDiscoveryBeacon(POSE_PORT, VIDEO_PORT, DISCOVERY_PORT, auth_required=True)
        ips = beacon.start()
        ip_list = ", ".join(ips) if ips else bind_host
        print(f"[wifi] UDP discovery active on port {DISCOVERY_PORT} | Connect phone to Wi-Fi IP: {ip_list}")
        print(f"[wifi] Pair Code: {active_pin} (both pose+control and video sockets require HMAC auth)")
        try:
            wres = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=2,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if "2.4 GHz" in wres.stdout:
                print(
                    "[wifi] NOTICE: PC Wi-Fi is on 2.4 GHz (lower throughput & higher jitter). "
                    "For best 60fps wireless VR, turn on Windows 5 GHz Mobile Hotspot or connect both devices to 5 GHz."
                )
        except Exception:
            pass
        print("[wifi] Tip: if phone says WAIT, allow Python in Windows Firewall (Private/Public) or use Mobile Hotspot.")

    calib = load_calib()
    if screen_ipd_mm is not None:
        calib.screen_ipd_mm = screen_ipd_mm
    if cam_ipd_mm is not None:
        calib.cam_ipd_mm = cam_ipd_mm
    print(
        f"[calib] loaded profile: screenIPD={calib.screen_ipd_mm:.1f}mm zoom={calib.zoom:.2f} "
        f"k1={calib.k1:.2f} k2={calib.k2:.2f} CA={calib.ca_offset:.3f} camIPD={calib.cam_ipd_mm:.1f}mm "
        f"renderFOV={calib.render_fov_deg:.0f} viewFOV={calib.view_fov_deg:.0f}"
    )

    renderer = StereoTestRenderer(
        width=width,
        height=height,
        fov_y_deg=calib.render_fov_deg,
        ipd_m=calib.cam_ipd_mm * 0.001,
    )
    print(f"[gpu] GL_RENDERER: {renderer.gl_renderer}")
    if "NVIDIA" not in renderer.gl_renderer.upper():
        print("[gpu] WARNING: GL context is not on NVIDIA GPU; check Optimus / SHIM_MCCOMPAT.")

    pose_srv = _bind_tcp_listener(bind_host, POSE_PORT)
    video_srv = _bind_tcp_listener(bind_host, VIDEO_PORT)

    pose_lock = threading.Lock()
    pose = PoseState()
    calib_lock = threading.Lock()
    content_lock = threading.Lock()
    init_desk_layout = stereo_layout if stereo_layout in DESKTOP_LAYOUTS else "flat"
    init_media_layout = stereo_layout if (stereo_layout == "auto" or stereo_layout in MEDIA_LAYOUTS) else "auto"
    content = ContentState(
        mode=content_mode,
        desktop_layout=init_desk_layout,
        media_layout=init_media_layout,
        screen_arc_deg=screen_arc_deg,
        screen_distance_m=screen_distance_m,
        media_path=media_input,
        window_title=window_title,
        capture_max_width=capture_max_width,
        synthetic_desktop=synthetic_desktop,
        gaze_enabled=gaze_enabled,
        pc_sharpen=max(0.0, min(1.0, float(pc_sharpen))),
        srt_path=srt_path,
        mirror_enabled=mirror_enabled,
        track_6dof=enable_6dof,
        peek_enabled=peek,
    )
    webcam_svc = WebcamService(
        cam_index=cam_index,
        track_6dof=enable_6dof,
        peek_enabled=peek,
        pos_gain=pos_gain,
        marker_len_m=marker_mm * 0.001,
    )
    if enable_6dof or peek:
        webcam_svc.start()
    gaze = GazeMouseController(enabled=gaze_enabled)
    steamvr = SteamVRBridge()
    steamvr.open()
    opentrack = OpenTrackSender(host=opentrack_host, port=opentrack_port, enabled=opentrack_enabled)
    if opentrack.enabled:
        print(f"[opentrack] streaming 3DoF Euler UDP to {opentrack.host}:{opentrack.port}")
    print(f"[mode] initial content mode: {content.mode}" + (f" ({media_input})" if media_input else ""))

    def _on_mirror_closed() -> None:
        with content_lock:
            content.mirror_enabled = False

    spectator_mirror = SpectatorMirror(width, height, on_closed=_on_mirror_closed)
    if mirror_enabled:
        if spectator_mirror.start():
            excl = "capture-excluded" if spectator_mirror.capture_excluded else "visible"
            print(f"[mirror] PC spectator window open ({spectator_mirror.frame_width}x{spectator_mirror.frame_height}, {excl})")

    sub_track: SrtSubtitleTrack | None = None
    sub_raster: SubtitleOverlayRasterizer | None = None
    chosen_srt = Path(srt_path) if srt_path else (find_adjacent_srt(media_input) if media_input else None)
    if chosen_srt is not None and chosen_srt.is_file():
        sub_track = SrtSubtitleTrack.from_file(chosen_srt)
        sub_raster = SubtitleOverlayRasterizer(1280, 180)
        print(f"[subs] loaded {len(sub_track.cues)} cues from {chosen_srt}")
    pose_sock_holder: dict[str, socket.socket | None] = {"sock": None}
    client_lock = threading.Lock()
    client_holder: dict[str, socket.socket | None] = {"sock": None}
    video_tx_lock = threading.Lock()
    force_idr_ev = threading.Event()
    stop_ev = threading.Event()
    from window_capture import WindowManager
    windows = WindowManager()
    quality = AdaptiveQuality(bitrate_mbps, is_wifi)
    clock_sync = ClockSyncEstimator()
    clipboard_sync = ClipboardSyncService()
    clip_recorder = ClipRecorder()
    voice_session = VoiceUplinkSession()
    hand_pinch_worker = HandPinchWorker()
    phone_vio = PhoneVio6DoF()
    vio_worker = PhoneVioWorker(phone_vio)
    menu = MenuService(
        content, content_lock, calib, calib_lock, save_calib, gaze,
        opentrack, stop_ev, quality, windows=windows,
        clipboard=clipboard_sync, recorder=clip_recorder,
        device_resolver=resolve_device_profile, clock_sync=clock_sync,
        voice_session=voice_session,
    )
    voice_worker = VoiceUplinkWorker(voice_session, menu)
    last_broadcast_calib_seq = calib.seq
    was_recording = False
    cfg_skybox = str(menu.library.config.get("skybox", "") or "").strip()
    if cfg_skybox:
        p_sky = Path(cfg_skybox).expanduser()
        if p_sky.is_file():
            with content_lock:
                content.custom_skybox_path = str(p_sky.resolve())
                content.environment = "custom"
                content.prev_environment = "custom"
    skybox_loader = SkyboxLoader(max_edge=min(4096, renderer.max_tex_size))
    # Own NvencZeroLatencyEncoder strictly on Thread 2 (_encode_send_loop) and pass CPU
    # RenderSlot buffers over free_q/enc_q so GL and NVENC run in parallel without
    # cross-thread CUDA context locks while keeping GPU P0 memory clocks warm.
    y_len = width * height
    uv_len = width * (height // 2)
    free_q: queue.Queue[RenderSlot] = queue.Queue()
    for _ in range(3):
        free_q.put(RenderSlot(bytearray(y_len), bytearray(uv_len)))
    enc_q: queue.Queue[RenderSlot] = queue.Queue(maxsize=2)
    enc_ready_ev = threading.Event()
    enc_init_err: list[BaseException | None] = [None]

    codec_flag = FLAG_CODEC_HEVC if codec == "hevc" else 0

    def _encode_send_loop() -> None:
        encoder: NvencZeroLatencyEncoder | None = None
        try:
            encoder = NvencZeroLatencyEncoder(
                width=width,
                height=height,
                fps=fps,
                bitrate_mbps=bitrate_mbps,
                codec=codec,
                preset=preset,
                gop_sec=1.0 if is_wifi else 2.0,
            )
            encoder.maximum_bitrate_mbps = quality.maximum
            encoder.set_bitrate_mbps(min(bitrate_mbps, quality.maximum))
        except BaseException as exc:
            enc_init_err[0] = exc
            enc_ready_ev.set()
            return
        enc_ready_ev.set()

        stat_t0 = time.perf_counter()
        stat_frames = 0
        stat_bytes = 0
        stat_render_ms = 0.0
        stat_enc_ms = 0.0
        stat_tx_ms = 0.0
        last_pose_pkts = 0
        cur_bps = float(bitrate_mbps)
        desired_max = float(quality.maximum)
        desired_bps = float(min(bitrate_mbps, quality.maximum))
        last_seq = 0
        was_connected = False
        idle_since = time.monotonic()

        try:
            while not stop_ev.is_set():
                try:
                    slot = enc_q.get(timeout=0.1)
                except queue.Empty:
                    if not was_connected:
                        pass
                    continue

                with client_lock:
                    v_sock = client_holder["sock"]

                if v_sock is None:
                    if was_connected:
                        was_connected = False
                        idle_since = time.monotonic()
                    free_q.put(slot)
                    continue

                if not was_connected:
                    was_connected = True
                    if (time.monotonic() - idle_since) >= 2.5:
                        try:
                            encoder.close()
                        except Exception:
                            pass
                        encoder = NvencZeroLatencyEncoder(
                            width=width,
                            height=height,
                            fps=fps,
                            bitrate_mbps=desired_bps,
                            codec=codec,
                            preset=preset,
                            gop_sec=1.0 if is_wifi else 2.0,
                        )
                        encoder.maximum_bitrate_mbps = desired_max
                        force_idr_ev.set()

                encoder.maximum_bitrate_mbps = desired_max
                if abs(encoder.bitrate_mbps - desired_bps) >= 0.1:
                    encoder.set_bitrate_mbps(desired_bps)

                need_idr = force_idr_ev.is_set()
                if need_idr:
                    force_idr_ev.clear()

                t_e0 = time.perf_counter()
                payload, is_key = encoder.encode_buffers(slot.y_buf, slot.uv_buf, force_idr=need_idr)
                enc_ms = (time.perf_counter() - t_e0) * 1000.0
                if payload and clip_recorder.active:
                    clip_recorder.submit_packet(payload, is_key)
                with content_lock:
                    want_mirror_enc = content.mirror_enabled
                if want_mirror_enc and spectator_mirror.is_open:
                    spectator_mirror.submit_nv12(slot.y_buf, slot.uv_buf, width, height)

                r_ms = slot.render_ms
                f_id = slot.frame_id
                s_id = slot.seq_id
                e_ts = slot.echo_ts
                qw_s, qx_s, qy_s, qz_s = slot.qw, slot.qx, slot.qy, slot.qz
                free_q.put(slot)

                tx_ms = 0.0
                if payload:
                    flags = codec_flag | (FLAG_KEYFRAME if is_key else 0)
                    hdr = VideoFrameHeader(
                        frame_id=f_id,
                        echo_seq_id=s_id,
                        flags=flags,
                        echo_client_ts_ns=e_ts,
                        pose_qw=qw_s,
                        pose_qx=qx_s,
                        pose_qy=qy_s,
                        pose_qz=qz_s,
                        payload_len=len(payload),
                    ).pack()
                    t_tx0 = time.perf_counter()
                    try:
                        with video_tx_lock:
                            v_sock.sendall(hdr + payload)
                        tx_ms = (time.perf_counter() - t_tx0) * 1000.0
                    except OSError as exc:
                        with client_lock:
                            replaced = client_holder["sock"] is not v_sock
                            if not replaced:
                                client_holder["sock"] = None
                        if not replaced:
                            print(f"[video] client disconnected ({exc}); waiting for reconnect")
                        try:
                            v_sock.close()
                        except OSError:
                            pass

                    if adaptive_bitrate and tx_ms > 0.0:
                        with content_lock:
                            quality_mode = content.mode
                        with menu.lock:
                            wanted = quality.tick(time.monotonic(), tx_ms, quality_mode, fps)
                            wanted_max = min(quality.maximum, quality.telemetry.max_mbps)
                        desired_max = float(wanted_max)
                        desired_bps = float(min(wanted, wanted_max))
                        if abs(wanted - cur_bps) >= 0.1:
                            cur_bps = wanted
                            force_idr_ev.set()
                            print(f"[quality] {cur_bps:.1f} Mbps: {quality.reason}")

                t_now = time.perf_counter()
                stat_frames += 1
                stat_bytes += len(payload)
                stat_render_ms += r_ms
                stat_enc_ms += enc_ms
                stat_tx_ms += tx_ms
                last_seq = s_id

                dt_stat = t_now - stat_t0
                if dt_stat >= 1.0:
                    with pose_lock:
                        total_pose = pose.packets_received
                    pose_hz = (total_pose - last_pose_pkts) / dt_stat
                    last_pose_pkts = total_pose
                    fps_actual = stat_frames / dt_stat
                    mbps = (stat_bytes * 8.0) / (dt_stat * 1_000_000.0)
                    print(
                        f"[stat] fps={fps_actual:5.1f} | render={stat_render_ms/stat_frames:4.2f}ms "
                        f"| nvenc={stat_enc_ms/stat_frames:4.2f}ms | tx={stat_tx_ms/stat_frames:4.2f}ms "
                        f"| stream={mbps:5.2f} Mbps (tgt {cur_bps:.0f}M) | pose={pose_hz:5.1f} Hz (seq={last_seq})"
                    )
                    stat_t0 = t_now
                    stat_frames = 0
                    stat_bytes = 0
                    stat_render_ms = 0.0
                    stat_enc_ms = 0.0
                    stat_tx_ms = 0.0
        finally:
            if encoder is not None:
                encoder.close()

    t_pose = threading.Thread(
        target=_pose_accept_loop,
        args=(
            pose_srv, pose_lock, pose, pose_sock_holder, calib_lock, calib,
            content_lock, content, gaze, steamvr, opentrack, stop_ev,
            auth_key, rate_limiter, 10.0, menu,
            hand_pinch_worker, phone_vio, vio_worker, voice_session, voice_worker,
        ),
        daemon=True,
    )
    t_video = threading.Thread(
        target=_video_accept_loop,
        args=(video_srv, client_lock, client_holder, force_idr_ev, stop_ev, is_wifi, auth_key, rate_limiter),
        daemon=True,
    )
    t_enc = threading.Thread(target=_encode_send_loop, daemon=True)
    t_enc.start()
    enc_ready_ev.wait(timeout=10.0)
    if enc_init_err[0] is not None:
        stop_ev.set()
        raise enc_init_err[0]
    print(f"[enc] {codec}_nvenc {width}x{height}@{fps}fps CBR {bitrate_mbps:.1f} Mbps preset={preset}")
    t_keys = threading.Thread(
        target=_keyboard_calib_loop,
        args=(calib_lock, calib, content_lock, content, opentrack, pose_sock_holder, stop_ev),
        daemon=True,
    )
    t_ctrl = threading.Thread(
        target=_stdin_control_loop,
        args=(content_lock, content, calib_lock, calib, stop_ev),
        daemon=True,
    )
    t_pose.start()
    t_video.start()
    t_keys.start()
    t_ctrl.start()

    print(f"[net] listening on {bind_host}:{POSE_PORT} (pose+calib) and {bind_host}:{VIDEO_PORT} (video)")
    print("[net] waiting for Android client... (Ctrl+C to stop)")

    frame_period = 1.0 / float(fps)
    capturer: DesktopCapturer | None = None
    audio_mixer = BinauralAudioMixer()
    wasapi_mgr = MultiSourceWasapiManager(audio_mixer)

    def _get_audio_pose() -> tuple[float, float, float, float]:
        with pose_lock:
            q_aud = (pose.qw, pose.qx, pose.qy, pose.qz)
        with content_lock:
            want_cam_6 = content.cam_6dof
            want_aruco_6 = content.track_6dof
        if want_cam_6 and not want_aruco_6:
            yb = phone_vio.get_pose_state().yaw_bias_deg
            if abs(yb) > 1e-4:
                q_aud = apply_yaw_bias_to_quat(q_aud, yb)
        return q_aud

    def _send_audio_bytes(pkt_bytes: bytes) -> bool:
        with client_lock:
            v_sock = client_holder["sock"]
        if v_sock is None:
            return False
        try:
            with video_tx_lock:
                v_sock.sendall(pkt_bytes)
            return True
        except OSError:
            return False

    audio_router = AudioRouter(
        mixer=audio_mixer,
        wasapi_mgr=wasapi_mgr,
        pose_getter=_get_audio_pose,
        send_packet=_send_audio_bytes,
        use_adpcm=is_wifi,
    )
    media_player = MediaSession(audio_mixer=audio_mixer)
    media_source = object()
    media_format = ""
    media_was_active = False
    last_window_seq = -1
    last_desk_seq = -1
    last_media_upload_seq = -1
    last_skybox_seq = 0
    last_depth_seq = -1
    prev_custom_skybox: str | None = None
    last_sv_seq = -1
    last_sub_key = -1
    last_peek_seq = -1
    desk_sub_paused = False
    desk_sub_t_sec = 0.0
    desk_sub_prev_wall = time.perf_counter()
    lum_ema = 0.15
    frame_id = 0
    t_start = time.perf_counter()
    next_deadline = t_start

    try:
        while not stop_ev.is_set():
            with content_lock:
                cap_fps = content.thermal_fps_cap
            effective_fps = fps if cap_fps <= 0 else min(fps, cap_fps)
            frame_period = 1.0 / float(max(30, effective_fps))

            now = time.perf_counter()
            if now < next_deadline:
                sleep_s = next_deadline - now
                if sleep_s > 0.002:
                    time.sleep(sleep_s - 0.001)
                while time.perf_counter() < next_deadline:
                    pass
            next_deadline += frame_period
            if time.perf_counter() - next_deadline > frame_period * 3:
                next_deadline = time.perf_counter() + frame_period

            with client_lock:
                has_client = client_holder["sock"] is not None

            if not has_client:
                time.sleep(0.02)
                next_deadline = time.perf_counter() + frame_period
                continue

            if enc_q.full():
                time.sleep(0.002)
                now_tx = time.perf_counter()
                if now_tx > next_deadline:
                    next_deadline = now_tx + frame_period
                continue

            with calib_lock:
                renderer.ipd_m = calib.cam_ipd_mm * 0.001
                renderer.set_fov_y(calib.render_fov_deg)
                if calib.seq != last_broadcast_calib_seq:
                    last_broadcast_calib_seq = calib.seq
                    c_pkt = CalibrationPacket(
                        seq=calib.seq,
                        screen_ipd_mm=calib.screen_ipd_mm,
                        zoom=calib.zoom,
                        k1=calib.k1,
                        k2=calib.k2,
                        cam_ipd_mm=calib.cam_ipd_mm,
                        render_fov_deg=calib.render_fov_deg,
                        view_fov_deg=calib.view_fov_deg,
                        ca_offset=calib.ca_offset,
                        action_flags=calib.build_action_flags(0),
                    ).pack()
                    p_sock = pose_sock_holder["sock"]
                    if p_sock is not None:
                        try:
                            p_sock.sendall(c_pkt)
                        except OSError:
                            pass

            with content_lock:
                cur_mode = content.mode
                desk_layout = content.desktop_layout
                gaze_on = content.gaze_enabled
                gaze_follow = content.gaze_follow
                auto_hide_gaze = content.auto_hide_gaze
                theater_on = content.theater_mode
                kb_open = content.kb_active or content.menu_active
                subs_on = content.subs_enabled
                want_mirror = content.mirror_enabled
                want_6dof = content.track_6dof
                want_peek = content.peek_enabled
                rec_6dof = content.recenter_6dof_req
                content.recenter_6dof_req = False
                renderer.pc_sharpen = content.pc_sharpen
                renderer.screen_arc_deg = content.screen_arc_deg
                renderer.screen_distance_m = content.screen_distance_m
                env_name = content.environment
                immersion_val = content.immersion
                custom_skybox = content.custom_skybox_path
                ambient_on = content.ambient_lighting
                ambient_val = content.ambient_intensity
                depth_card_on = content.depth_card_enabled
                renderer.environment = env_name
                renderer.immersion = immersion_val
                renderer.ambient_lighting = ambient_on
                renderer.ambient_intensity = ambient_val
                renderer.menu_blur = content.menu_blur and content.menu_active
                renderer.menu_anchor = content.menu_anchor
                renderer.menu_rect = content.menu_rect
                toggle_pause = content.toggle_pause_req
                content.toggle_pause_req = False
                seek_delta = content.seek_delta_sec
                content.seek_delta_sec = 0.0
                cycle_layout = content.cycle_media_layout_req
                content.cycle_media_layout_req = False
                desired_play = content.play_requested
                content.play_requested = None
                requested_media = content.media_path
                requested_layout = content.media_layout

                want_record = bool(getattr(content, "record_requested", False))
                want_cam_backdrop = content.cam_backdrop
                want_hand_pinch = content.hand_pinch
                want_cam_6dof = content.cam_6dof
                want_voice_mode = content.voice_mode
                skin_c = content.skin_c
                cam_fps = content.cam_fps
                cam_fps_rx = content.cam_fps_received
                menu_active = content.menu_active
                integrity_blocked = content.input_integrity_blocked
            if want_hand_pinch and hand_pinch_worker.available and not hand_pinch_worker.running:
                hand_pinch_worker.start()
            elif not want_hand_pinch and hand_pinch_worker.running:
                hand_pinch_worker.stop()
            if want_cam_6dof and not vio_worker.running:
                vio_worker.start()
            elif not want_cam_6dof and vio_worker.running:
                vio_worker.stop()
                phone_vio.recenter()
            if want_voice_mode == "off" and voice_worker.running:
                voice_worker.stop()
            if want_record and not was_recording:
                out_clip = clip_recorder.start(codec=codec, width=width, height=height, fps=fps)
                force_idr_ev.set()
                was_recording = True
                print(f"[record] capturing {width}x{height}@{fps} {codec} -> {out_clip}")
            elif not want_record and was_recording:
                saved = clip_recorder.stop()
                was_recording = False
                if saved:
                    print(f"[record] saved clip -> {saved}")

            if want_mirror and not spectator_mirror.is_open:
                if spectator_mirror.start():
                    excl = "capture-excluded" if spectator_mirror.capture_excluded else "visible"
                    print(f"[mirror] PC spectator window open ({spectator_mirror.frame_width}x{spectator_mirror.frame_height}, {excl})")
            elif not want_mirror and spectator_mirror.is_open:
                spectator_mirror.stop()

            gaze.enabled = gaze_on
            gaze.auto_hide_enabled = auto_hide_gaze
            gaze.theater_mode = theater_on
            renderer.theater_mode = theater_on
            renderer.cam_backdrop = want_cam_backdrop
            renderer.gaze_active = 0.0
            if custom_skybox != prev_custom_skybox or env_name == "custom":
                prev_custom_skybox = custom_skybox
                skybox_loader.request(custom_skybox)
            sb_loaded = skybox_loader.poll()
            if sb_loaded is not None:
                sb_seq, sb_path, sb_w, sb_h, sb_bgra = sb_loaded
                if sb_seq != last_skybox_seq:
                    if sb_bgra:
                        renderer.upload_skybox_bgra(sb_w, sb_h, sb_bgra)
                    elif sb_path is None:
                        renderer.clear_custom_skybox()
                    last_skybox_seq = sb_seq
            if cur_mode != "media":
                renderer.depth_card_active = False
                if not depth_card_on and last_depth_seq != -1:
                    renderer.clear_depth_map()
                    last_depth_seq = -1
            windows.active = cur_mode == "windows"
            if cur_mode != "windows":
                gaze.target_rect = None
                gaze.window_focus = None
            if media_was_active != (cur_mode == "media"):
                media_was_active = cur_mode == "media"
                media_player.command("active", media_was_active)

            with pose_lock:
                seq_id = pose.seq_id
                echo_ts = pose.client_ts_ns
                raw_qw, raw_qx, raw_qy, raw_qz = pose.qw, pose.qx, pose.qy, pose.qz
            qw, qx, qy, qz = raw_qw, raw_qx, raw_qy, raw_qz

            webcam_svc.set_modes(track_6dof=want_6dof, peek_enabled=want_peek)
            webcam_svc.update_imu_quat(raw_qw, raw_qx, raw_qy, raw_qz)
            if rec_6dof:
                webcam_svc.recenter()

            pos_xyz = (0.0, 0.0, 0.0)
            if want_6dof:
                st6 = webcam_svc.get_pose_state()
                pos_xyz = (st6.px, st6.py, st6.pz)
                renderer.boundary_warn = st6.boundary_warn
                with content_lock:
                    content.pos_x, content.pos_y, content.pos_z = pos_xyz
                    content.has_6dof = True
            elif want_cam_6dof:
                cam_thermal_disable = (skin_c >= 40.0) or (cam_fps_rx and cam_fps == 0)
                phone_vio.set_thermal_disable(cam_thermal_disable)
                if rec_6dof:
                    phone_vio.recenter()
                if cam_thermal_disable:
                    st_vio = phone_vio.tick_decay(time.monotonic())
                else:
                    st_vio = phone_vio.get_pose_state()
                if abs(st_vio.yaw_bias_deg) > 1e-4:
                    qw, qx, qy, qz = apply_yaw_bias_to_quat((qw, qx, qy, qz), st_vio.yaw_bias_deg)
                pos_xyz = (st_vio.px, st_vio.py, st_vio.pz)
                renderer.boundary_warn = st_vio.boundary_warn
                with content_lock:
                    content.pos_x, content.pos_y, content.pos_z = pos_xyz
                    content.has_6dof = st_vio.tracking
                    content.cam_6dof_tracking = st_vio.tracking
                    content.cam_6dof_fallback = st_vio.fallback_reason
            else:
                renderer.boundary_warn = 0.0
                with content_lock:
                    content.pos_x = content.pos_y = content.pos_z = 0.0
                    content.has_6dof = False
                    content.cam_6dof_tracking = False
                    content.cam_6dof_fallback = ""

            if want_peek:
                pk = webcam_svc.get_latest_peek_rgb()
                if pk is not None and pk[0] != last_peek_seq:
                    last_peek_seq = pk[0]
                    renderer.upload_peek_rgb(pk[1], pk[2], pk[3])
            elif renderer.peek_active:
                renderer.clear_peek()

            if cur_mode == "windows":
                w_targets: dict[str, tuple[int, float, float, float]] = {}
                for slot_s in windows.snapshot():
                    sid = str(slot_s.get("id", "") or "")
                    if sid:
                        pid = int(slot_s.get("pid") or 0)
                        if pid <= 0:
                            try:
                                pid = get_hwnd_pid(int(sid, 16) if sid.startswith("0x") else int(sid))
                            except Exception:
                                pid = 0
                        if pid > 0:
                            w_targets[f"slot_{slot_s['slot']}"] = (
                                pid,
                                float(slot_s.get("yaw", 0.0)),
                                float(slot_s.get("pitch", 0.0)),
                                1.0,
                            )
                if not w_targets:
                    w_targets["desktop"] = (0, 0.0, 0.0, 1.0)
            else:
                w_targets = {"desktop": (0, 0.0, 0.0, 1.0)}
            with content_lock:
                audio_router.configure(
                    mode=cur_mode,
                    spatial_enabled=content.spatial_audio,
                    audio_output=content.audio_output,
                    use_adpcm=is_wifi,
                    targets=w_targets,
                )
            if cur_mode == "desktop":
                if capturer is None:
                    capturer = DesktopCapturer(
                        fps=fps,
                        max_width=content.capture_max_width,
                        window_title=content.window_title,
                        synthetic=content.synthetic_desktop,
                    )
                    capturer.start()
                    last_desk_seq = -1
                prev_backend = capturer.backend
                d_seq, d_w, d_h, d_bytes = capturer.get_latest_frame()
                if capturer.backend != prev_backend:
                    print(f"[desktop] active capture backend={capturer.backend} ({d_w}x{d_h})")
                if d_seq != last_desk_seq:
                    renderer.upload_bgra(d_w, d_h, d_bytes)
                    last_desk_seq = d_seq
                apply_projection_layout(renderer, "desktop", desk_layout)
                g_arc = max(renderer.screen_arc_deg, 132.0) if (renderer.ultrawide_desktop and renderer.cinema_stereo == 0) else renderer.screen_arc_deg
                g_dist = min(renderer.screen_distance_m, 2.05) if (renderer.ultrawide_desktop and renderer.cinema_stereo == 0) else renderer.screen_distance_m
                hand_pinch_handled = False
                if want_hand_pinch and hand_pinch_worker.available:
                    pinch_st = hand_pinch_worker.poll_state()
                    hand_pinch_handled = apply_hand_pinch_to_gaze(
                        pinch_st,
                        gaze,
                        renderer,
                        gaze_on=gaze_on,
                        gaze_follow=gaze_follow,
                        kb_open=kb_open,
                        menu_active=menu_active,
                        input_integrity_blocked=integrity_blocked,
                    )
                if not hand_pinch_handled:
                    hit = gaze.update_gaze(
                        (qw, qx, qy, qz),
                        g_arc,
                        g_dist,
                        renderer.src_aspect,
                        renderer.cinema_stereo,
                        follow_cursor=gaze_follow and not kb_open,
                    )
                    renderer.gaze_uv = (hit.u, hit.v)
                    renderer.gaze_active = float(gaze.cursor_alpha) if (hit.hit and gaze_on and not kb_open) else 0.0
            elif cur_mode == "steamvr":
                sv_frame = steamvr.read_latest_frame()
                if sv_frame is None:
                    steamvr.wait_for_frame(4)
                    sv_frame = steamvr.read_latest_frame()
                if sv_frame is not None:
                    sv_seq, sv_w, sv_h, sv_fmt, sv_bytes = sv_frame
                    if sv_seq != last_sv_seq:
                        renderer.upload_bgra(
                            sv_w, sv_h, sv_bytes, pixel_format="BGRA" if sv_fmt == 0 else "RGBA"
                        )
                        last_sv_seq = sv_seq
                if last_sv_seq > 0:
                    apply_projection_layout(renderer, "steamvr", "sbs_immersive")
                else:
                    apply_projection_layout(renderer, "scene", "flat")
            elif cur_mode == "windows":
                wf = windows.frame()
                if wf is not None:
                    wseq,ww,wh,wb,sizes = wf
                    if wseq != last_window_seq:
                        renderer.upload_bgra(ww,wh,wb)
                        last_window_seq = wseq
                    renderer.window_sizes = sizes
                renderer.window_slots = windows.snapshot()
                renderer.window_hover = windows.gaze((qw,qx,qy,qz),gaze,gaze_follow and not kb_open) if not kb_open else (-1,.5,.5)
                renderer.content_mode = "windows"
            elif cur_mode == "media":
                if requested_media != media_source:
                    media_source = requested_media
                    media_format = requested_layout
                    media_player.command("load", (requested_media, requested_layout))
                    last_media_upload_seq = -1
                    last_depth_seq = -1
                    renderer.clear_depth_map()
                    sub_track, sub_raster, new_sub_key = sync_media_subtitles(
                        requested_media, srt_path, sub_track, sub_raster, renderer
                    )
                    if new_sub_key is not None:
                        last_sub_key = new_sub_key
                elif requested_layout != media_format and requested_layout != "auto":
                    media_player.command("format", requested_layout)
                    media_format = requested_layout
                if cycle_layout:
                    media_player.command("cycle")
                if toggle_pause:
                    media_player.command("toggle")
                if desired_play is not None:
                    media_player.command("play", desired_play)
                if abs(seek_delta) > 0.1:
                    media_snap = media_player.snapshot()
                    if media_snap.get("mediaKind") == "image":
                        if hasattr(menu, "step_media"):
                            menu.step_media(1 if seek_delta > 0 else -1)
                    else:
                        media_player.command("seek", seek_delta)
                mf = media_player.get_frame()
                if mf is not None:
                    up_seq = mf.upload_seq if getattr(mf, "upload_seq", 0) > 0 else mf.seq
                    if up_seq != last_media_upload_seq:
                        if mf.is_yuv:
                            renderer.upload_yuv420p(mf.width, mf.height, mf.y_bytes, mf.u_bytes, mf.v_bytes)
                        else:
                            renderer.upload_bgra(mf.width, mf.height, mf.bgra_bytes)
                        last_media_upload_seq = up_seq
                apply_projection_layout(renderer, "media", mf.layout if mf is not None else "flat")
                if depth_card_on and mf is not None and mf.layout == "flat":
                    renderer.depth_card_active = True
                    get_depth = getattr(media_player, "get_depth_map", None)
                    depth_item = get_depth() if callable(get_depth) else None
                    if depth_item is not None:
                        dseq, dw, dh, dbytes = depth_item
                        if dseq != last_depth_seq:
                            renderer.upload_depth_map(dw, dh, dbytes)
                            last_depth_seq = dseq
                else:
                    renderer.depth_card_active = False
                    if not depth_card_on and last_depth_seq != -1:
                        renderer.clear_depth_map()
                        last_depth_seq = -1
            elif cur_mode == "mtp":
                apply_projection_layout(renderer, "mtp", "flat")
            else:
                apply_projection_layout(renderer, "scene", "flat")

            if cur_mode != "desktop" and want_hand_pinch and hand_pinch_worker.available:
                hand_pinch_worker.poll_state()

            if sub_track is not None and sub_raster is not None and subs_on and cur_mode in ("media", "desktop"):
                now_wall = time.perf_counter()
                if cur_mode == "media" and media_player is not None:
                    sub_pts = media_player.snapshot()["pos"]
                else:
                    if toggle_pause:
                        desk_sub_paused = not desk_sub_paused
                    if abs(seek_delta) > 0.1:
                        desk_sub_t_sec = max(0.0, desk_sub_t_sec + seek_delta)
                    if not desk_sub_paused:
                        desk_sub_t_sec += now_wall - desk_sub_prev_wall
                    sub_pts = desk_sub_t_sec
                desk_sub_prev_wall = now_wall
                cue_key, cue_txt = sub_track.get_active(sub_pts)
                if cue_key != last_sub_key:
                    last_sub_key = cue_key
                    if cue_txt:
                        renderer.set_subtitle_rgba(sub_raster.width, sub_raster.height, sub_raster.rasterize(cue_txt))
                    else:
                        renderer.clear_subtitle()
            else:
                desk_sub_prev_wall = time.perf_counter()
                if last_sub_key != 0:
                    last_sub_key = 0
                    renderer.clear_subtitle()

            try:
                slot = free_q.get(timeout=0.05)
            except queue.Empty:
                continue
            t_r0 = time.perf_counter()
            renderer.render_nv12((qw, qx, qy, qz), t_r0 - t_start, slot.y_buf, slot.uv_buf, pos_xyz=pos_xyz)
            t_r1 = time.perf_counter()
            lum_ema = 0.25 * sample_y_luma_01(slot.y_buf) + 0.75 * lum_ema
            if cur_mode == "media":
                state_values = media_player.snapshot()
                if "mediaKind" not in state_values:
                    state_values["mediaKind"] = "none"
            else:
                state_values = {
                    "play": False,
                    "pos": 0.,
                    "dur": 0.,
                    "format": desk_layout,
                    "loading": False,
                    "error": windows.error if cur_mode == "windows" else "",
                    "mediaKind": "none",
                }
            menu.publish_frame(mode=cur_mode, fps=effective_fps, scene_luminance=round(lum_ema, 3), **state_values)

            slot.frame_id = frame_id
            slot.seq_id = seq_id
            slot.echo_ts = echo_ts
            slot.qw = raw_qw
            slot.qx = raw_qx
            slot.qy = raw_qy
            slot.qz = raw_qz
            slot.render_ms = (t_r1 - t_r0) * 1000.0
            try:
                enc_q.put(slot, timeout=0.05)
            except queue.Full:
                free_q.put(slot)
            frame_id += 1
    except KeyboardInterrupt:
        print("\n[host] shutting down...")
    finally:
        stop_ev.set()
        menu.close()
        t_enc.join(timeout=2.0)
        if beacon is not None:
            beacon.stop()
        if capturer is not None:
            capturer.stop()
        if media_player is not None:
            media_player.close()
        clip_recorder.stop()
        audio_router.stop()
        skybox_loader.close()
        spectator_mirror.stop()
        webcam_svc.stop()
        voice_worker.stop()
        hand_pinch_worker.stop()
        vio_worker.stop()
        if sub_raster is not None:
            sub_raster.close()
        steamvr.close()
        opentrack.close()
        for s in (pose_srv, video_srv):
            try:
                s.close()
            except OSError:
                pass
        with client_lock:
            if client_holder["sock"] is not None:
                try:
                    client_holder["sock"].close()
                except OSError:
                    pass
        renderer.close()


def resolve_cli_mode_and_input(
    mode: str | None,
    input_tokens: list[str] | None,
    positional_tokens: list[str] | None,
) -> tuple[str, str | None]:
    """Resolve Mode B path from quoted/unquoted/positional CLI arguments cleanly."""
    raw_tokens = input_tokens or positional_tokens or []
    joined = " ".join(raw_tokens).strip()
    if len(joined) >= 2 and ((joined[0] == '"' and joined[-1] == '"') or (joined[0] == "'" and joined[-1] == "'")):
        joined = joined[1:-1]
    media_input = joined if joined else None
    resolved_mode = mode if mode is not None else ("media" if media_input is not None else "desktop")
    return (resolved_mode, media_input)


QUALITY_PRESETS: dict[str, tuple[int, int]] = {
    "native": (2340, 1080),
    "balanced": (3520, 1620),
    "2k": (3840, 1776),
    "max": (4096, 1888),
}


def main() -> None:
    parser = argparse.ArgumentParser(description="t-8-VR PC stereo renderer and NVENC streamer")
    parser.add_argument("positional_input", nargs="*", help="Optional video file path (auto-activates --mode media)")
    parser.add_argument("--mode", choices=("scene", "desktop", "media", "steamvr", "mtp"), default=None, help="Content source (default: desktop, or media when file given)")
    parser.add_argument("--input", nargs="+", default=None, help="Video file/URL for --mode media (omit for built-in stereo VR180 demo)")
    parser.add_argument("--stereo", default="auto", help="Stereo/projection layout: auto, flat, sbs, ou, sbs_immersive, vr180, vr360, vr360_tb")
    parser.add_argument("--window", default=None, help="Optional window title filter for --mode desktop")
    parser.add_argument("--wifi", action="store_true", help="Stream over 5 GHz Wi-Fi instead of USB (UDP auto-discovery)")
    parser.add_argument("--opentrack", action="store_true", help="Stream 3DoF head pose over OpenTrack UDP")
    parser.add_argument("--6dof", dest="enable_6dof", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--peek", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cam-index", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--marker-mm", type=float, default=36.0, help=argparse.SUPPRESS)
    parser.add_argument("--pos-gain", type=float, default=1.0, help=argparse.SUPPRESS)
    parser.add_argument("--no-gaze", action="store_true", help="Disable JioDive clicker / gaze mouse control")
    parser.add_argument("--mirror", action="store_true", help="Open capture-excluded left-eye spectator window on PC monitor")
    parser.add_argument("--srt", default=None, help="Optional .srt subtitle file (auto-detected in media mode)")
    parser.add_argument("--sharpen", type=float, default=0.0, help="Mild PC pre-encode sharpen 0.0-1.0 for A/B test vs phone CAS")
    parser.add_argument("--arc", type=float, default=105.0, help="Curved cinema screen horizontal arc in degrees (default: 105)")
    parser.add_argument("--distance", type=float, default=1.9, help="Virtual cinema viewing distance in meters (default: 1.9)")
    parser.add_argument("--fps", type=int, default=60, help="Target stream FPS (default: 60)")
    parser.add_argument("--quality", choices=tuple(QUALITY_PRESETS.keys()), default=None, help="Render preset: native (2340x1080), balanced (3520x1620), 2k (3840x1776 default), max (4096x1888)")
    parser.add_argument("--bitrate", type=float, default=None, help="Initial target bitrate in Mbps (default: 30; thermal/link adaptation may lower it)")
    parser.add_argument("--codec", choices=("hevc", "h264"), default="hevc", help="Hardware NVENC codec (default: hevc)")
    parser.add_argument("--width", type=int, default=3840, help=argparse.SUPPRESS)
    parser.add_argument("--height", type=int, default=1776, help=argparse.SUPPRESS)
    parser.add_argument("--preset", default="p1", help=argparse.SUPPRESS)
    parser.add_argument("--bind", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--no-adaptive", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--screen-ipd", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--cam-ipd", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--no-adb", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--capture-width", type=int, default=1920, help=argparse.SUPPRESS)
    parser.add_argument("--synthetic-desktop", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--opentrack-host", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--opentrack-port", type=int, default=4242, help=argparse.SUPPRESS)
    parser.add_argument("--pin", default=None, help="Set custom Wi-Fi pairing code (e.g. ABCD-1234)")
    parser.add_argument("--new-pair", action="store_true", help="Rotate Wi-Fi pairing code on startup")
    args = parser.parse_args()

    resolved_mode, media_input = resolve_cli_mode_and_input(args.mode, args.input, args.positional_input)
    if media_input is not None and "://" not in media_input and not Path(media_input).is_file():
        raise SystemExit(f"[media] Error: file not found: {media_input}")

    bind_host = "0.0.0.0" if args.wifi else args.bind
    use_adb = not args.no_adb and not args.wifi and bind_host == "127.0.0.1"
    is_wifi = bind_host != "127.0.0.1"
    bitrate_mbps = args.bitrate if args.bitrate is not None else 30.0
    stream_w, stream_h = QUALITY_PRESETS[args.quality] if args.quality is not None else (args.width, args.height)
    run_server(
        width=stream_w,
        height=stream_h,
        fps=args.fps,
        bitrate_mbps=bitrate_mbps,
        codec=args.codec,
        preset=args.preset,
        bind_host=bind_host,
        use_adb=use_adb,
        screen_ipd_mm=args.screen_ipd,
        cam_ipd_mm=args.cam_ipd,
        content_mode=resolved_mode,
        media_input=media_input,
        stereo_layout=args.stereo,
        window_title=args.window,
        screen_arc_deg=args.arc,
        screen_distance_m=args.distance,
        capture_max_width=args.capture_width,
        synthetic_desktop=args.synthetic_desktop,
        opentrack_enabled=args.opentrack,
        opentrack_host=args.opentrack_host,
        opentrack_port=args.opentrack_port,
        adaptive_bitrate=not args.no_adaptive,
        gaze_enabled=not args.no_gaze,
        pc_sharpen=args.sharpen,
        mirror_enabled=args.mirror,
        srt_path=args.srt,
        enable_6dof=args.enable_6dof,
        peek=args.peek,
        cam_index=args.cam_index,
        marker_mm=args.marker_mm,
        pos_gain=args.pos_gain,
        pair_pin=args.pin,
        new_pair=args.new_pair,
    )


if __name__ == "__main__":
    main()
