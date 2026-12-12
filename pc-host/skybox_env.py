"""Procedural equirectangular skybox environments and async custom skybox loader."""
from __future__ import annotations

import os
from pathlib import Path
import threading
import uuid

import cv2
import numpy as np

SKYBOX_WIDTH = 2048
SKYBOX_HEIGHT = 1024
BUILTIN_ENV_IDS = ("studio", "lounge")
DEFAULT_CACHE_DIR = Path(__file__).resolve().parent / ".menu-cache"

_BUILTIN_LOCK = threading.Lock()
_BUILTIN_MEM_CACHE: dict[tuple[str, str], tuple[int, int, bytes]] = {}


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _generate_studio_bgra(width: int = SKYBOX_WIDTH, height: int = SKYBOX_HEIGHT) -> np.ndarray:
    """Generate 'studio' (Serene Dawn Vista) 2048x1024 seamless equirectangular BGRA image."""
    u = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    v = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    lon = u * (2.0 * np.pi)
    lat = (0.5 - v) * np.pi  # +pi/2 zenith -> -pi/2 nadir

    lon2d = lon[None, :]
    lat2d = lat[:, None]

    # Deep dark indigo zenith so upper sky stays dark in scene mode (top_mean < bot_mean)
    zenith_t = np.clip(lat2d / (0.45 * np.pi), 0.0, 1.0)
    sky_r = 0.012 + 0.035 * (1.0 - zenith_t) ** 2.2
    sky_g = 0.016 + 0.032 * (1.0 - zenith_t) ** 2.0
    sky_b = 0.030 + 0.055 * (1.0 - zenith_t) ** 1.5

    # Warm amber-rose dawn horizon glow centered toward forward (-Z, lon=0) and gentle all around
    fwd_bias = 0.55 + 0.45 * np.cos(lon2d)
    horizon_band = np.exp(-((lat2d - 0.02) / 0.14) ** 2) * fwd_bias
    upper_horizon = np.exp(-((lat2d - 0.08) / 0.24) ** 2) * (0.65 + 0.35 * np.cos(lon2d))

    sky_r = sky_r + 0.24 * horizon_band + 0.08 * upper_horizon
    sky_g = sky_g + 0.11 * horizon_band + 0.045 * upper_horizon
    sky_b = sky_b + 0.07 * horizon_band + 0.055 * upper_horizon

    # Directional twilight sky glow & soft periodic aurora/cloud ribbons in upper hemisphere (lat 0.15..0.95)
    sky_dir = 0.5 + 0.5 * np.cos(lon2d)
    upper_dome = np.exp(-((lat2d - 0.35) / 0.52) ** 2) * (0.20 + 0.80 * sky_dir)
    sky_r = sky_r + 0.036 * upper_dome
    sky_g = sky_g + 0.024 * upper_dome
    sky_b = sky_b + 0.044 * upper_dome

    ribbon_env = np.exp(-((lat2d - 0.52) / 0.36) ** 2)
    ribbon_wave = 0.5 + 0.5 * np.sin(lon2d * 2.0 + lat2d * 3.0) * np.cos(lon2d - lat2d * 2.0)
    ribbon = ribbon_env * (ribbon_wave ** 1.5) * (0.35 + 0.65 * sky_dir)
    sky_r = sky_r + 0.018 * ribbon
    sky_g = sky_g + 0.048 * ribbon
    sky_b = sky_b + 0.042 * ribbon

    # Subtle periodic star glints high in the dark zenith
    star_grid_x = np.sin(lon2d * 73.0 + 0.7) * np.cos(lon2d * 41.0 - 1.1)
    star_grid_y = np.sin(lat2d * 97.0 + 0.4) * np.cos(lat2d * 53.0 + 0.9)
    stars = np.clip((star_grid_x * star_grid_y - 0.88) / 0.12, 0.0, 1.0) * np.clip((lat2d - 0.28) * 3.0, 0.0, 1.0)
    sky_r = sky_r + stars * 0.25
    sky_g = sky_g + stars * 0.27
    sky_b = sky_b + stars * 0.34

    # Two periodic layered mountain silhouettes near the horizon
    far_ridge = 0.015 + 0.045 * (
        0.55 * np.sin(lon * 2.0 + 0.6)
        + 0.30 * np.cos(lon * 5.0 - 1.2)
        + 0.15 * np.sin(lon * 11.0 + 0.3)
    )
    near_ridge = -0.025 + 0.035 * (
        0.50 * np.cos(lon * 3.0 - 0.4)
        + 0.35 * np.sin(lon * 7.0 + 1.8)
        + 0.15 * np.cos(lon * 13.0 - 0.7)
    )

    far_mask = (lat2d < far_ridge[None, :]) & (lat2d >= near_ridge[None, :])
    near_mask = lat2d < near_ridge[None, :]

    r = sky_r.copy()
    g = sky_g.copy()
    b = sky_b.copy()

    # Far ridge: muted twilight violet-slate
    r = np.where(far_mask, 0.045 + 0.04 * fwd_bias, r)
    g = np.where(far_mask, 0.038 + 0.02 * fwd_bias, g)
    b = np.where(far_mask, 0.068 + 0.02 * fwd_bias, b)

    # Near ridge + lower ground mist: dark slate transitioning smoothly toward nadir
    nadir_t = np.clip((-lat2d - 0.03) / (0.45 * np.pi), 0.0, 1.0)
    ground_r = 0.024 * (1.0 - 0.45 * nadir_t) + 0.012 * horizon_band
    ground_g = 0.028 * (1.0 - 0.45 * nadir_t) + 0.008 * horizon_band
    ground_b = 0.042 * (1.0 - 0.35 * nadir_t) + 0.010 * horizon_band
    r = np.where(near_mask, ground_r, r)
    g = np.where(near_mask, ground_g, g)
    b = np.where(near_mask, ground_b, b)

    bgra = np.empty((height, width, 4), dtype=np.uint8)
    bgra[:, :, 0] = np.clip(b * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 1] = np.clip(g * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 2] = np.clip(r * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 3] = 255
    return bgra


def _generate_lounge_bgra(width: int = SKYBOX_WIDTH, height: int = SKYBOX_HEIGHT) -> np.ndarray:
    """Generate 'lounge' (Cozy Dark Architectural Lounge) 2048x1024 seamless equirectangular BGRA image."""
    u = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    v = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    lon = u * (2.0 * np.pi)
    lat = (0.5 - v) * np.pi

    lon2d = lon[None, :]
    lat2d = lat[:, None]

    # Base architectural acoustic cedar/walnut walls with vertical periodic slats
    slat_wave = 0.5 + 0.5 * np.cos(lon2d * 56.0)
    slat = 0.65 + 0.35 * (slat_wave ** 1.6)
    wall_grad = np.clip(1.0 - np.abs(lat2d) * 1.4, 0.25, 1.0)

    r = (0.095 * slat * wall_grad).astype(np.float32)
    g = (0.062 * slat * wall_grad).astype(np.float32)
    b = (0.042 * slat * wall_grad).astype(np.float32)

    # Indirect warm amber cove glow near ceiling/wall seam (lat ~ +0.30)
    cove = np.exp(-((lat2d - 0.29) / 0.055) ** 2)
    r = r + 0.32 * cove
    g = g + 0.17 * cove
    b = b + 0.06 * cove

    # Ceiling (lat > 0.34): dark acoustic charcoal with subtle directional skylight/coffer variation
    ceil_t = np.clip((lat2d - 0.32) / 0.20, 0.0, 1.0)
    ceil_dir = 0.5 + 0.5 * np.cos(lon2d)
    ceil_beam = 0.5 + 0.5 * np.cos(lon2d * 6.0)
    ceil_r = 0.024 + 0.024 * ceil_dir + 0.012 * ceil_beam
    ceil_g = 0.024 + 0.022 * ceil_dir + 0.009 * ceil_beam
    ceil_b = 0.032 + 0.034 * ceil_dir + 0.012 * ceil_beam
    r = r * (1.0 - ceil_t) + ceil_r * ceil_t
    g = g * (1.0 - ceil_t) + ceil_g * ceil_t
    b = b * (1.0 - ceil_t) + ceil_b * ceil_t

    # Panoramic dusk window bays on left & right walls (cos(2*lon) < -0.25, -0.18 <= lat <= 0.22)
    win_h = (lat2d >= -0.18) & (lat2d <= 0.22)
    win_w = (-np.cos(lon2d * 2.0)) > 0.35
    # Mullions inside window bay
    mullion = (np.abs(np.sin(lon2d * 8.0)) < 0.06) | (np.abs(lat2d - 0.02) < 0.008)
    window_mask = win_h & win_w & (~mullion)

    dusk_t = np.clip((lat2d + 0.18) / 0.40, 0.0, 1.0)
    win_r = 0.04 + 0.10 * (1.0 - dusk_t) ** 1.8
    win_g = 0.05 + 0.07 * (1.0 - dusk_t) ** 1.5
    win_b = 0.11 + 0.06 * (1.0 - dusk_t)

    # Distant city bokeh lights visible through the dusk windows
    bokeh_a = np.clip((np.sin(lon2d * 37.0 + 0.5) * np.cos(lat2d * 61.0 - 0.3) - 0.85) / 0.15, 0.0, 1.0)
    bokeh_b = np.clip((np.cos(lon2d * 23.0 - 1.1) * np.sin(lat2d * 47.0 + 0.8) - 0.86) / 0.14, 0.0, 1.0)
    bokeh_band = np.exp(-((lat2d + 0.09) / 0.07) ** 2)
    win_r = win_r + (0.45 * bokeh_a + 0.18 * bokeh_b) * bokeh_band
    win_g = win_g + (0.28 * bokeh_a + 0.30 * bokeh_b) * bokeh_band
    win_b = win_b + (0.10 * bokeh_a + 0.42 * bokeh_b) * bokeh_band

    r = np.where(window_mask, win_r, r)
    g = np.where(window_mask, win_g, g)
    b = np.where(window_mask, win_b, b)

    # Lower hemisphere (lat < -0.22): deep slate architectural floor
    floor_t = np.clip((-lat2d - 0.20) / 0.22, 0.0, 1.0)
    r = r * (1.0 - floor_t) + 0.022 * floor_t
    g = g * (1.0 - floor_t) + 0.026 * floor_t
    b = b * (1.0 - floor_t) + 0.034 * floor_t

    bgra = np.empty((height, width, 4), dtype=np.uint8)
    bgra[:, :, 0] = np.clip(b * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 1] = np.clip(g * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 2] = np.clip(r * 255.0, 0.0, 255.0).astype(np.uint8)
    bgra[:, :, 3] = 255
    return bgra


def load_builtin_skybox(env_id: str, cache_dir: Path | None = None) -> tuple[int, int, bytes]:
    """Load or procedurally generate and disk-cache a built-in equirectangular skybox."""
    if env_id not in BUILTIN_ENV_IDS:
        raise ValueError(f"Unknown built-in skybox environment: {env_id!r}")

    cdir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    cache_key = (env_id, str(cdir.resolve()))
    with _BUILTIN_LOCK:
        cached_mem = _BUILTIN_MEM_CACHE.get(cache_key)
        if cached_mem is not None:
            return cached_mem

    cache_path = cdir / f"skybox_{env_id}_v1.png"

    if cache_path.is_file():
        try:
            raw = np.fromfile(str(cache_path), dtype=np.uint8)
            img = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
            if img is not None and img.shape[0] == SKYBOX_HEIGHT and img.shape[1] == SKYBOX_WIDTH:
                if img.ndim == 2:
                    img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
                elif img.shape[2] == 3:
                    img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
                res = (SKYBOX_WIDTH, SKYBOX_HEIGHT, np.ascontiguousarray(img).tobytes())
                with _BUILTIN_LOCK:
                    _BUILTIN_MEM_CACHE[cache_key] = res
                return res
        except Exception:
            pass

    bgra = _generate_studio_bgra() if env_id == "studio" else _generate_lounge_bgra()
    try:
        ok, encoded = cv2.imencode(".png", bgra)
        if ok:
            _atomic_write_bytes(cache_path, encoded.tobytes())
    except Exception:
        pass

    res = (SKYBOX_WIDTH, SKYBOX_HEIGHT, np.ascontiguousarray(bgra).tobytes())
    with _BUILTIN_LOCK:
        _BUILTIN_MEM_CACHE[cache_key] = res
    return res


load_or_generate_skybox = load_builtin_skybox


def load_custom_skybox(path: str | Path, max_edge: int = 4096) -> tuple[int, int, bytes]:
    """Decode and downscale a user-supplied custom equirectangular skybox image to BGRA."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Custom skybox not found: {p}")
    raw = np.fromfile(str(p), dtype=np.uint8)
    bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        raise ValueError(f"Could not decode skybox image: {p}")

    h, w = bgr.shape[:2]
    limit = max(64, int(max_edge))
    if max(w, h) > limit:
        scale = limit / float(max(w, h))
        nw = max(2, int(round(w * scale)))
        nh = max(2, int(round(h * scale)))
        bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        h, w = bgr.shape[:2]

    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    return w, h, np.ascontiguousarray(bgra).tobytes()


class SkyboxLoader:
    """Thread-safe asynchronous custom skybox decoder/downscaler."""

    def __init__(self, max_edge: int = 4096) -> None:
        self.max_edge = max(64, int(max_edge))
        self._cond = threading.Condition()
        self._stop = False
        self._pending: tuple[int, str | None, int] | None = None
        self._requested_key: tuple[str | None, int] | None = None
        self._req_seq = 0
        self._load_seq = 0
        self._result: tuple[int, str | None, int, int, bytes] | None = None
        self._error = ""
        self._thread = threading.Thread(target=self._run, name="SkyboxLoader", daemon=True)
        self._thread.start()

    @property
    def error(self) -> str:
        with self._cond:
            return self._error

    def request(self, path: str | None, max_edge: int | None = None) -> int:
        norm_path = str(path) if path else None
        limit = max(64, int(max_edge if max_edge is not None else self.max_edge))
        with self._cond:
            key = (norm_path, limit)
            if key == self._requested_key:
                return self._req_seq
            self._requested_key = key
            self._req_seq += 1
            self._pending = (self._req_seq, norm_path, limit)
            self._cond.notify_all()
            return self._req_seq

    def poll(self) -> tuple[int, str | None, int, int, bytes] | None:
        with self._cond:
            return self._result

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stop and self._pending is None:
                    self._cond.wait(timeout=0.25)
                if self._stop:
                    return
                _seq, path, limit = self._pending
                self._pending = None

            if path is None:
                with self._cond:
                    self._load_seq += 1
                    self._result = (self._load_seq, None, 0, 0, b"")
                    self._error = ""
                continue

            try:
                w, h, bgra = load_custom_skybox(path, max_edge=limit)
                with self._cond:
                    self._load_seq += 1
                    self._result = (self._load_seq, path, w, h, bgra)
                    self._error = ""
            except Exception as exc:
                with self._cond:
                    self._error = str(exc)[:160]

    def close(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self._thread.join(timeout=2.0)
