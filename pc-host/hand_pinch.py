"""Phase 13.3: Low-FPS Phone-Camera Hand-Pinch Ray Tracker with One-Euro Smoothing & 1-Slot Mailbox."""

from __future__ import annotations

import importlib
import math
import struct
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import os
from typing import Any, Protocol

import cv2
import numpy as np

from protocol import (
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_MAX_PAYLOAD_BYTES,
)

# MediaPipe Hand Landmark indices used for pinch ratio and ray projection
LM_WRIST = 0
LM_THUMB_TIP = 4
LM_INDEX_TIP = 8
LM_MIDDLE_MCP = 9

PINCH_ENGAGE_RATIO = 0.34
PINCH_RELEASE_RATIO = 0.48
PINCH_ENGAGE_FRAMES = 2
HAND_ABSENT_RELEASE_S = 0.25
MIN_SCALE_REF = 0.05

MAX_DECODED_WIDTH = 1920
MAX_DECODED_HEIGHT = 1080


class HandLandmarkDetector(Protocol):
    """Protocol for pluggable hand landmark detectors (MediaPipe or synthetic test doubles)."""

    available: bool

    def detect(self, rgb_frame: np.ndarray) -> Sequence[Any] | Mapping[int, Any] | None: ...


class MediaPipeHandDetector:
    """Lazy dynamic wrapper around `mediapipe` Hands (`solutions.hands` or `tasks.vision.HandLandmarker`)."""

    def __init__(
        self,
        max_num_hands: int = 1,
        model_complexity: int = 0,
        min_detection_confidence: float = 0.55,
        min_tracking_confidence: float = 0.55,
        model_path: str | Path | None = None,
        base_dir: str | Path | None = None,
    ) -> None:
        self.available = False
        self._hands: Any = None
        self._landmarker: Any = None
        self._mp: Any = None
        self.backend: str = ""
        self.model_path: str | None = None
        self.error: str = ""
        try:
            os.environ.setdefault("GLOG_minloglevel", "2")
            os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
            os.environ.setdefault("ABSL_MIN_LOG_LEVEL", "2")
            mp = importlib.import_module("mediapipe")
            solutions = getattr(mp, "solutions", None)
            hands_mod = getattr(solutions, "hands", None) if solutions is not None else None
            if hands_mod is not None and hasattr(hands_mod, "Hands"):
                self._hands = hands_mod.Hands(
                    static_image_mode=False,
                    max_num_hands=int(max_num_hands),
                    model_complexity=int(model_complexity),
                    min_detection_confidence=float(min_detection_confidence),
                    min_tracking_confidence=float(min_tracking_confidence),
                )
                self._mp = mp
                self.backend = "solutions"
                self.available = True
                return

            tasks = getattr(mp, "tasks", None)
            base_opts_cls = getattr(tasks, "BaseOptions", None) if tasks is not None else None
            vision = getattr(tasks, "vision", None) if tasks is not None else None
            landmarker_cls = getattr(vision, "HandLandmarker", None) if vision is not None else None
            opts_cls = getattr(vision, "HandLandmarkerOptions", None) if vision is not None else None
            running_mode = getattr(vision, "RunningMode", None) if vision is not None else None
            img_cls = getattr(mp, "Image", None)
            img_fmt = getattr(mp, "ImageFormat", None)
            resolved_model = self._resolve_task_model(model_path, base_dir)
            if (
                base_opts_cls is not None
                and landmarker_cls is not None
                and opts_cls is not None
                and running_mode is not None
                and img_cls is not None
                and img_fmt is not None
                and resolved_model is not None
            ):
                opts = opts_cls(
                    base_options=base_opts_cls(model_asset_path=resolved_model),
                    running_mode=running_mode.IMAGE,
                    num_hands=int(max_num_hands),
                    min_hand_detection_confidence=float(min_detection_confidence),
                    min_hand_presence_confidence=float(min_detection_confidence),
                    min_tracking_confidence=float(min_tracking_confidence),
                )
                self._landmarker = landmarker_cls.create_from_options(opts)
                self._mp = mp
                self.model_path = resolved_model
                self.backend = "tasks"
                self.available = True
                return

            self.error = (
                "mediapipe hand detector unavailable "
                f"(solutions={'yes' if hands_mod is not None else 'no'}, task_model={'yes' if resolved_model else 'no'})"
            )
        except Exception as exc:
            self.available = False
            self._hands = None
            self._landmarker = None
            self._mp = None
            self.backend = ""
            self.error = str(exc)

    @staticmethod
    def _resolve_task_model(model_path: str | Path | None, base_dir: str | Path | None) -> str | None:
        if model_path is not None:
            p = Path(model_path)
            return str(p) if p.is_file() else None
        env_model = os.environ.get("T8VR_HAND_TASK", "").strip()
        if env_model:
            p_env = Path(env_model)
            if p_env.is_file():
                return str(p_env)
        root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
        local = root / "models" / "hand_landmarker.task"
        return str(local) if local.is_file() else None

    def detect(self, rgb_frame: np.ndarray) -> list[tuple[float, float, float]] | None:
        if not self.available:
            return None
        if rgb_frame is None or not isinstance(rgb_frame, np.ndarray) or rgb_frame.ndim != 3:
            return None

        if self._hands is not None:
            try:
                res = self._hands.process(rgb_frame)
            except Exception:
                return None
            multi = getattr(res, "multi_hand_landmarks", None)
            if not multi:
                return None
            lms = getattr(multi[0], "landmark", None)
            if not lms:
                return None
            return [(float(lm.x), float(lm.y), float(getattr(lm, "z", 0.0))) for lm in lms]

        if self._landmarker is not None and self._mp is not None:
            try:
                frame = np.ascontiguousarray(rgb_frame, dtype=np.uint8)
                mp_img = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=frame)
                res = self._landmarker.detect(mp_img)
            except Exception:
                return None
            multi = getattr(res, "hand_landmarks", None)
            if not multi:
                return None
            lms = multi[0]
            if not lms:
                return None
            return [(float(lm.x), float(lm.y), float(getattr(lm, "z", 0.0))) for lm in lms]

        return None

    def close(self) -> None:
        if self._hands is not None:
            try:
                self._hands.close()
            except Exception:
                pass
            self._hands = None
        if self._landmarker is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None
        self._mp = None
        self.backend = ""
        self.available = False


def decode_camera_uplink_rgb(stream_kind: int, payload: bytes) -> np.ndarray | None:
    """Safely decode `UPLINK_KIND_CAM_JPEG` or `UPLINK_KIND_CAM_GRAY8` to HxWx3 uint8 RGB.

    Corrupt, truncated, or oversized payloads are dropped cleanly by returning `None`.
    """
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        return None
    raw = memoryview(payload)
    nbytes = len(raw)
    if nbytes == 0 or nbytes > UPLINK_MAX_PAYLOAD_BYTES:
        return None

    if stream_kind == UPLINK_KIND_CAM_GRAY8:
        if nbytes < 4:
            return None
        w, h = struct.unpack_from("<HH", raw, 0)
        if w <= 0 or h <= 0 or w > MAX_DECODED_WIDTH or h > MAX_DECODED_HEIGHT:
            return None
        expected = 4 + (w * h)
        if nbytes != expected:
            return None
        gray = np.frombuffer(raw[4:], dtype=np.uint8).reshape((h, w))
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)

    if stream_kind == UPLINK_KIND_CAM_JPEG:
        try:
            arr = np.frombuffer(raw, dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        except Exception:
            return None
        if bgr is None or not isinstance(bgr, np.ndarray) or bgr.ndim != 3 or bgr.size == 0:
            return None
        h, w = bgr.shape[:2]
        if w <= 0 or h <= 0 or w > MAX_DECODED_WIDTH or h > MAX_DECODED_HEIGHT:
            return None
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    return None


class OneEuroFilter:
    """1D One-Euro adaptive low-pass filter (Casiez et al., CHI 2012)."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 0.04, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._initialized = False
        self._x_prev = 0.0
        self._dx_prev = 0.0
        self._t_prev = 0.0

    def reset(self) -> None:
        self._initialized = False
        self._x_prev = 0.0
        self._dx_prev = 0.0
        self._t_prev = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        cutoff = max(1e-4, cutoff)
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def filter(self, x: float, t_s: float) -> float:
        x = float(x)
        t_s = float(t_s)
        if not math.isfinite(x) or not math.isfinite(t_s):
            return self._x_prev if self._initialized else 0.0
        if not self._initialized:
            self._initialized = True
            self._x_prev = x
            self._dx_prev = 0.0
            self._t_prev = t_s
            return x

        dt = max(1e-4, min(0.5, t_s - self._t_prev))
        self._t_prev = t_s

        dx = (x - self._x_prev) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        edx = a_d * dx + (1.0 - a_d) * self._dx_prev
        self._dx_prev = edx

        cutoff = self.min_cutoff + self.beta * abs(edx)
        a_x = self._alpha(cutoff, dt)
        x_hat = a_x * x + (1.0 - a_x) * self._x_prev
        self._x_prev = x_hat
        return x_hat


@dataclass(slots=True)
class PinchState:
    """Output snapshot from `HandPinchTracker` / `HandPinchWorker`."""

    detected: bool = False
    pinched: bool = False
    just_pressed: bool = False
    just_released: bool = False
    u: float = 0.5
    v: float = 0.5
    raw_u: float = 0.5
    raw_v: float = 0.5
    pinch_ratio: float = 1.0
    ts_ns: int = 0
    seq: int = 0
    frames_processed: int = 0
    frames_dropped: int = 0


def _extract_xy(landmarks: Sequence[Any] | Mapping[int, Any], idx: int) -> tuple[float, float] | None:
    try:
        item = landmarks[idx]
    except (KeyError, IndexError, TypeError):
        return None
    if hasattr(item, "x") and hasattr(item, "y"):
        x, y = float(item.x), float(item.y)
    elif isinstance(item, (tuple, list, np.ndarray)) and len(item) >= 2:
        x, y = float(item[0]), float(item[1])
    else:
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return (x, y)


class HandPinchTracker:
    """Stateful pinch-hysteresis and One-Euro ray tracker operating on landmarks or RGB frames."""

    def __init__(
        self,
        detector: Any | None = None,
        min_cutoff: float = 1.5,
        beta: float = 0.04,
        d_cutoff: float = 1.0,
        engage_ratio: float = PINCH_ENGAGE_RATIO,
        release_ratio: float = PINCH_RELEASE_RATIO,
        engage_frames: int = PINCH_ENGAGE_FRAMES,
        absent_release_s: float = HAND_ABSENT_RELEASE_S,
        ray_gain: float = 1.0,
        mirror_x: bool = False,
    ) -> None:
        self.detector = detector if detector is not None else MediaPipeHandDetector()
        self.engage_ratio = float(engage_ratio)
        self.release_ratio = float(release_ratio)
        self.engage_frames = max(1, int(engage_frames))
        self.absent_release_s = max(0.01, float(absent_release_s))
        self.ray_gain = float(ray_gain)
        self.mirror_x = bool(mirror_x)

        self._filter_u = OneEuroFilter(min_cutoff=min_cutoff, beta=beta, d_cutoff=d_cutoff)
        self._filter_v = OneEuroFilter(min_cutoff=min_cutoff, beta=beta, d_cutoff=d_cutoff)

        self._pinched = False
        self._engage_streak = 0
        self._last_seen_s: float | None = None
        self._last_t_s: float = 0.0
        self._frames_processed = 0
        self._state = PinchState()

    @property
    def available(self) -> bool:
        return bool(getattr(self.detector, "available", True))

    def reset(self) -> None:
        self._filter_u.reset()
        self._filter_v.reset()
        self._pinched = False
        self._engage_streak = 0
        self._last_seen_s = None
        self._state = PinchState()

    def _run_detector(self, rgb_frame: np.ndarray) -> Sequence[Any] | Mapping[int, Any] | None:
        if not self.available:
            return None
        if hasattr(self.detector, "detect"):
            return self.detector.detect(rgb_frame)
        if callable(self.detector):
            return self.detector(rgb_frame)
        return None

    def process_landmarks(
        self,
        landmarks: Sequence[Any] | Mapping[int, Any] | None,
        now_s: float,
        seq: int = 0,
        ts_ns: int = 0,
    ) -> PinchState:
        now_s = float(now_s)
        self._last_t_s = now_s
        self._frames_processed += 1

        wrist = _extract_xy(landmarks, LM_WRIST) if landmarks is not None else None
        thumb = _extract_xy(landmarks, LM_THUMB_TIP) if landmarks is not None else None
        index = _extract_xy(landmarks, LM_INDEX_TIP) if landmarks is not None else None
        mid_mcp = _extract_xy(landmarks, LM_MIDDLE_MCP) if landmarks is not None else None

        if wrist is None or thumb is None or index is None or mid_mcp is None:
            self._engage_streak = 0
            just_released = False
            if self._last_seen_s is not None and (now_s - self._last_seen_s) > self.absent_release_s:
                if self._pinched:
                    self._pinched = False
                    just_released = True
                self._filter_u.reset()
                self._filter_v.reset()
            self._state = PinchState(
                detected=False,
                pinched=self._pinched,
                just_pressed=False,
                just_released=just_released,
                u=self._state.u,
                v=self._state.v,
                raw_u=self._state.raw_u,
                raw_v=self._state.raw_v,
                pinch_ratio=1.0,
                ts_ns=ts_ns,
                seq=seq,
                frames_processed=self._frames_processed,
                frames_dropped=self._state.frames_dropped,
            )
            return self._state

        self._last_seen_s = now_s
        hand_scale = max(MIN_SCALE_REF, math.hypot(wrist[0] - mid_mcp[0], wrist[1] - mid_mcp[1]))
        pinch_dist = math.hypot(thumb[0] - index[0], thumb[1] - index[1])
        pinch_ratio = pinch_dist / hand_scale

        just_pressed = False
        just_released = False
        if not self._pinched:
            if pinch_ratio <= self.engage_ratio:
                self._engage_streak += 1
                if self._engage_streak >= self.engage_frames:
                    self._pinched = True
                    just_pressed = True
            else:
                self._engage_streak = 0
        else:
            if pinch_ratio >= self.release_ratio:
                self._pinched = False
                self._engage_streak = 0
                just_released = True

        nx = 0.5 * (thumb[0] + index[0])
        ny = 0.5 * (thumb[1] + index[1])
        if self.mirror_x:
            nx = 1.0 - nx
        raw_u = max(0.0, min(1.0, 0.5 + (nx - 0.5) * self.ray_gain))
        raw_v = max(0.0, min(1.0, 0.5 + (ny - 0.5) * self.ray_gain))

        u = max(0.0, min(1.0, self._filter_u.filter(raw_u, now_s)))
        v = max(0.0, min(1.0, self._filter_v.filter(raw_v, now_s)))

        self._state = PinchState(
            detected=True,
            pinched=self._pinched,
            just_pressed=just_pressed,
            just_released=just_released,
            u=u,
            v=v,
            raw_u=raw_u,
            raw_v=raw_v,
            pinch_ratio=pinch_ratio,
            ts_ns=ts_ns,
            seq=seq,
            frames_processed=self._frames_processed,
            frames_dropped=self._state.frames_dropped,
        )
        return self._state

    def process_frame(
        self,
        rgb_frame: np.ndarray,
        now_s: float,
        seq: int = 0,
        ts_ns: int = 0,
    ) -> PinchState:
        landmarks = self._run_detector(rgb_frame)
        return self.process_landmarks(landmarks, now_s=now_s, seq=seq, ts_ns=ts_ns)

    def process_uplink(
        self,
        stream_kind: int,
        flags: int,
        seq: int,
        ts_ns: int,
        payload: bytes,
        now_s: float | None = None,
    ) -> PinchState | None:
        """Decode and process a `VRU1` camera packet; returns `None` if frame is invalid/corrupt."""
        del flags
        rgb = decode_camera_uplink_rgb(stream_kind, payload)
        if rgb is None:
            return None
        t_s = float(now_s) if now_s is not None else (ts_ns * 1e-9 if ts_ns > 0 else time.monotonic())
        return self.process_frame(rgb, now_s=t_s, seq=seq, ts_ns=ts_ns)


class HandPinchWorker:
    """Dedicated background worker with a 1-slot latest-wins mailbox (never queues stale frames)."""

    def __init__(
        self,
        detector: Any | None = None,
        tracker: HandPinchTracker | None = None,
    ) -> None:
        self.tracker = tracker if tracker is not None else HandPinchTracker(detector=detector)
        self._cv = threading.Condition()
        self._pending: tuple[str, Any] | None = None
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = PinchState()
        self._latched_pressed = False
        self._latched_released = False
        self.dropped_frames = 0
        self.processed_frames = 0

    @property
    def available(self) -> bool:
        return self.tracker.available

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.running:
            return True
        if not self.available:
            return False
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run_loop, name="HandPinchWorker", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_ev.set()
        with self._cv:
            self._pending = None
            self._cv.notify_all()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None
        self.tracker.reset()
        with self._cv:
            self._state = PinchState(frames_dropped=self.dropped_frames, frames_processed=self.processed_frames)
            self._latched_pressed = False
            self._latched_released = False

    def submit_uplink(self, stream_kind: int, flags: int, seq: int, ts_ns: int, payload: bytes) -> bool:
        """Deposit a raw `VRU1` camera packet into the 1-slot latest-wins mailbox."""
        if not self.available:
            return False
        if not isinstance(payload, (bytes, bytearray, memoryview)) or len(payload) > UPLINK_MAX_PAYLOAD_BYTES:
            return False
        with self._cv:
            if self._pending is not None:
                self.dropped_frames += 1
            self._pending = ("uplink", (stream_kind, flags, seq, ts_ns, bytes(payload)))
            self._cv.notify()
        return True

    def submit_frame(self, rgb_frame: np.ndarray, ts_ns: int = 0, seq: int = 0) -> bool:
        """Deposit an already-decoded RGB frame into the 1-slot latest-wins mailbox."""
        if not self.available:
            return False
        if rgb_frame is None or not isinstance(rgb_frame, np.ndarray) or rgb_frame.ndim != 3:
            return False
        with self._cv:
            if self._pending is not None:
                self.dropped_frames += 1
            self._pending = ("rgb", (rgb_frame, int(ts_ns), int(seq)))
            self._cv.notify()
        return True

    def get_state(self) -> PinchState:
        with self._cv:
            s = self._state
            return PinchState(
                detected=s.detected,
                pinched=s.pinched,
                just_pressed=s.just_pressed,
                just_released=s.just_released,
                u=s.u,
                v=s.v,
                raw_u=s.raw_u,
                raw_v=s.raw_v,
                pinch_ratio=s.pinch_ratio,
                ts_ns=s.ts_ns,
                seq=s.seq,
                frames_processed=self.processed_frames,
                frames_dropped=self.dropped_frames,
            )

    def poll_state(self) -> PinchState:
        """Return latest state with latched edge events (`just_pressed`/`just_released`), clearing latches."""
        with self._cv:
            s = self._state
            pressed = self._latched_pressed
            released = self._latched_released
            self._latched_pressed = False
            self._latched_released = False
            return PinchState(
                detected=s.detected,
                pinched=s.pinched,
                just_pressed=pressed,
                just_released=released,
                u=s.u,
                v=s.v,
                raw_u=s.raw_u,
                raw_v=s.raw_v,
                pinch_ratio=s.pinch_ratio,
                ts_ns=s.ts_ns,
                seq=s.seq,
                frames_processed=self.processed_frames,
                frames_dropped=self.dropped_frames,
            )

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

            kind, data = item
            st: PinchState | None = None
            if kind == "uplink":
                stream_kind, flags, seq, ts_ns, payload = data
                st = self.tracker.process_uplink(stream_kind, flags, seq, ts_ns, payload)
            elif kind == "rgb":
                rgb_frame, ts_ns, seq = data
                t_s = ts_ns * 1e-9 if ts_ns > 0 else time.monotonic()
                st = self.tracker.process_frame(rgb_frame, now_s=t_s, seq=seq, ts_ns=ts_ns)

            if st is not None:
                with self._cv:
                    self.processed_frames += 1
                    st.frames_processed = self.processed_frames
                    st.frames_dropped = self.dropped_frames
                    self._state = st
                    if st.just_pressed:
                        self._latched_pressed = True
                    if st.just_released:
                        self._latched_released = True
