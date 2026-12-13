"""Curved-cinema gaze raycaster and hands-free Windows SendInput mouse/clicker controller."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import os
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from protocol import quat_to_rot_mat3

# Windows SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_MOVE = 0x0001
WHEEL_DELTA = 120

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_H = 0x48
VK_LWIN = 0x5B
VK_MEDIA_PLAY_PAUSE = 0xB3


@dataclass(slots=True)
class GazeHit:
    hit: bool
    u: float
    v: float


def compute_curved_panel_gaze(
    quat: tuple[float, float, float, float],
    arc_deg: float = 105.0,
    distance_m: float = 1.9,
    aspect: float = 16.0 / 9.0,
    stereo_mode: int = 0,
) -> GazeHit:
    """Intersect eye-center gaze ray from `quat` against `StereoTestRenderer`'s curved cinema screen."""
    arc_rad = math.radians(max(20.0, min(175.0, arc_deg)))
    arc_w_m = max(0.5, arc_rad * max(0.3, distance_m))
    eff_aspect = aspect
    if stereo_mode == 1 and aspect >= 2.3:
        eff_aspect *= 0.5
    elif stereo_mode == 2 and aspect <= 1.2:
        eff_aspect *= 2.0
    height_m = arc_w_m / max(0.3, eff_aspect)

    # World-space look ray (-Z local rotated by R(q)) = -col2 of R
    _, _, _, _, _, _, r02, r12, r22 = quat_to_rot_mat3(*quat)
    dx, dy, dz = -r02, -r12, -r22
    xz = math.hypot(dx, dz)
    if xz < 1e-4:
        return GazeHit(hit=False, u=0.5, v=0.5)

    theta = math.atan2(dx, -dz)
    y_hit = dy * (max(0.3, distance_m) / xz)
    u = theta / arc_rad + 0.5
    v = 0.5 - (y_hit / height_m)
    in_bounds = (0.0 <= u <= 1.0) and (0.0 <= v <= 1.0)
    return GazeHit(hit=in_bounds, u=max(0.0, min(1.0, u)), v=max(0.0, min(1.0, v)))


class InputBackend(Protocol):
    def get_screen_size(self) -> tuple[int, int]: ...
    def get_cursor_pos(self) -> tuple[int, int]: ...
    def move_cursor(self, x: int, y: int) -> None: ...
    def left_click(self, x: int, y: int) -> None: ...
    def right_click(self, x: int, y: int) -> None: ...
    def double_click(self, x: int, y: int) -> None: ...
    def scroll(self, delta_ticks: float) -> None: ...
    def tap_vk(self, vk_code: int) -> None: ...
    def send_unicode_text(self, text: str) -> None: ...
    def tap_hotkey(self, *vk_codes: int) -> None: ...


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


class Win32SendInputBackend:
    """Direct user32 `SendInput` mouse & hotkey injector."""

    def __init__(self) -> None:
        self.user32 = ctypes.windll.user32 if os.name == "nt" else None
        if self.user32 is not None:
            self.user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
            self.user32.SendInput.restype = wt.UINT
            self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            self.user32.SetCursorPos.restype = wt.BOOL
            self.user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
            self.user32.GetCursorPos.restype = wt.BOOL

    def get_screen_size(self) -> tuple[int, int]:
        if self.user32 is None:
            return (1920, 1080)
        w = int(self.user32.GetSystemMetrics(0)) or 1920
        h = int(self.user32.GetSystemMetrics(1)) or 1080
        return (w, h)

    def get_cursor_pos(self) -> tuple[int, int]:
        if self.user32 is None:
            return (0, 0)
        pt = wt.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))

    def move_cursor(self, x: int, y: int) -> None:
        if self.user32 is not None:
            self.user32.SetCursorPos(int(x), int(y))

    def _send_mouse(self, *flags_and_data: tuple[int, int]) -> None:
        if self.user32 is None:
            return
        arr = (_INPUT * len(flags_and_data))()
        for i, (fl, data) in enumerate(flags_and_data):
            arr[i].type = INPUT_MOUSE
            arr[i].u.mi = _MOUSEINPUT(0, 0, wt.DWORD(data & 0xFFFFFFFF), wt.DWORD(fl), 0, 0)
        self.user32.SendInput(len(flags_and_data), arr, ctypes.sizeof(_INPUT))

    def left_click(self, x: int, y: int) -> None:
        self.move_cursor(x, y)
        self._send_mouse((MOUSEEVENTF_LEFTDOWN, 0), (MOUSEEVENTF_LEFTUP, 0))

    def right_click(self, x: int, y: int) -> None:
        self.move_cursor(x, y)
        self._send_mouse((MOUSEEVENTF_RIGHTDOWN, 0), (MOUSEEVENTF_RIGHTUP, 0))

    def double_click(self, x: int, y: int) -> None:
        self.move_cursor(x, y)
        self._send_mouse(
            (MOUSEEVENTF_LEFTDOWN, 0), (MOUSEEVENTF_LEFTUP, 0),
            (MOUSEEVENTF_LEFTDOWN, 0), (MOUSEEVENTF_LEFTUP, 0),
        )

    def scroll(self, delta_ticks: float) -> None:
        amt = int(round(delta_ticks * WHEEL_DELTA))
        if amt != 0:
            self._send_mouse((MOUSEEVENTF_WHEEL, amt))

    def tap_vk(self, vk_code: int) -> None:
        if self.user32 is None:
            return
        arr = (_INPUT * 2)()
        arr[0].type = INPUT_KEYBOARD
        arr[0].u.ki = _KEYBDINPUT(wt.WORD(vk_code), 0, 0, 0, 0)
        arr[1].type = INPUT_KEYBOARD
        arr[1].u.ki = _KEYBDINPUT(wt.WORD(vk_code), 0, KEYEVENTF_KEYUP, 0, 0)
        self.user32.SendInput(2, arr, ctypes.sizeof(_INPUT))

    def send_unicode_text(self, text: str) -> None:
        if self.user32 is None or not text:
            return
        raw_utf16 = text.encode("utf-16-le")
        units = [int.from_bytes(raw_utf16[i : i + 2], "little") for i in range(0, len(raw_utf16), 2)]
        arr = (_INPUT * (len(units) * 2))()
        idx = 0
        for code in units:
            arr[idx].type = INPUT_KEYBOARD
            arr[idx].u.ki = _KEYBDINPUT(0, wt.WORD(code), KEYEVENTF_UNICODE, 0, 0)
            arr[idx + 1].type = INPUT_KEYBOARD
            arr[idx + 1].u.ki = _KEYBDINPUT(0, wt.WORD(code), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
            idx += 2
        self.user32.SendInput(len(units) * 2, arr, ctypes.sizeof(_INPUT))

    def tap_hotkey(self, *vk_codes: int) -> None:
        if self.user32 is None or not vk_codes:
            return
        n = len(vk_codes)
        arr = (_INPUT * (n * 2))()
        for i, vk in enumerate(vk_codes):
            arr[i].type = INPUT_KEYBOARD
            arr[i].u.ki = _KEYBDINPUT(wt.WORD(vk), 0, 0, 0, 0)
        for j, vk in enumerate(reversed(vk_codes)):
            arr[n + j].type = INPUT_KEYBOARD
            arr[n + j].u.ki = _KEYBDINPUT(wt.WORD(vk), 0, KEYEVENTF_KEYUP, 0, 0)
        self.user32.SendInput(n * 2, arr, ctypes.sizeof(_INPUT))


class GazeMouseController:
    """Stabilized gaze cursor + hands-free JioDive clicker that yields whenever physical mouse moves."""

    def __init__(
        self,
        backend: InputBackend | None = None,
        enabled: bool = True,
        auto_hide_enabled: bool = True,
        idle_hide_sec: float = 2.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.enabled = enabled
        self.auto_hide_enabled = auto_hide_enabled
        self.idle_hide_sec = max(0.3, float(idle_hide_sec))
        self.theater_mode = False
        self.backend = backend or Win32SendInputBackend()
        self._clock = clock or time.perf_counter
        self.last_hit = GazeHit(hit=False, u=0.5, v=0.5)
        self.cursor_alpha = 1.0 if enabled else 0.0
        self._smooth_u = 0.5
        self._smooth_v = 0.5
        self._has_smooth = False
        self._still_anchor_u = 0.5
        self._still_anchor_v = 0.5
        self._still_since_t = self._clock()
        self._last_alpha_t = self._still_since_t
        self._last_set_pos: tuple[int, int] | None = None
        self._physical_override_until = 0.0

    def wake(self) -> None:
        """Immediately wake the reticle (e.g. on tap, scroll, or mode switch)."""
        now = self._clock()
        self._still_since_t = now
        self._last_alpha_t = now
        if self.enabled:
            self.cursor_alpha = 1.0

    def _step_auto_hide(self, now: float, raw_u: float, raw_v: float) -> None:
        dt = max(0.0, min(0.25, now - self._last_alpha_t))
        self._last_alpha_t = now
        if not self.enabled:
            self.cursor_alpha = 0.0
            return
        if not self.auto_hide_enabled:
            self.cursor_alpha = 1.0
            self._still_anchor_u, self._still_anchor_v = raw_u, raw_v
            self._still_since_t = now
            return

        if math.hypot(raw_u - self._still_anchor_u, raw_v - self._still_anchor_v) >= 0.012:
            self._still_anchor_u, self._still_anchor_v = raw_u, raw_v
            self._still_since_t = now
            target = 1.0
        else:
            eff_idle = min(1.0, self.idle_hide_sec) if self.theater_mode else self.idle_hide_sec
            target = 0.0 if (now - self._still_since_t) >= eff_idle else 1.0

        rate = 7.0 if target > self.cursor_alpha else 3.0
        step = max(0.05, dt * rate)
        if target > self.cursor_alpha:
            self.cursor_alpha = min(1.0, self.cursor_alpha + step)
        elif target < self.cursor_alpha:
            self.cursor_alpha = max(0.0, self.cursor_alpha - step)

    def update_gaze(
        self,
        quat: tuple[float, float, float, float],
        arc_deg: float,
        distance_m: float,
        aspect: float,
        stereo_mode: int,
        follow_cursor: bool = True,
    ) -> GazeHit:
        gaze = compute_curved_panel_gaze(quat, arc_deg, distance_m, aspect, stereo_mode)
        now = self._clock()
        if not gaze.hit:
            self.last_hit = gaze
            self._step_auto_hide(now, self._still_anchor_u, self._still_anchor_v)
            return gaze

        if not self._has_smooth:
            self._smooth_u, self._smooth_v = gaze.u, gaze.v
            self._still_anchor_u, self._still_anchor_v = gaze.u, gaze.v
            self._still_since_t = now
            self._last_alpha_t = now
            self._has_smooth = True
        else:
            # Tiny deadzone suppresses micro-head tremor on small UI targets
            du = gaze.u - self._smooth_u
            dv = gaze.v - self._smooth_v
            if math.hypot(du, dv) > 0.0018:
                alpha = 0.45
                self._smooth_u += du * alpha
                self._smooth_v += dv * alpha

        self._step_auto_hide(now, gaze.u, gaze.v)
        smoothed = GazeHit(hit=True, u=self._smooth_u, v=self._smooth_v)
        self.last_hit = smoothed

        if self.enabled and follow_cursor and self.cursor_alpha > 0.05:
            cur = self.backend.get_cursor_pos()
            if self._last_set_pos is not None:
                if abs(cur[0] - self._last_set_pos[0]) > 14 or abs(cur[1] - self._last_set_pos[1]) > 14:
                    self._physical_override_until = now + 2.5
            if now >= self._physical_override_until:
                px, py = self._target_pixel(smoothed)
                if self._last_set_pos is None or abs(px - self._last_set_pos[0]) >= 2 or abs(py - self._last_set_pos[1]) >= 2:
                    self.backend.move_cursor(px, py)
                    self._last_set_pos = (px, py)
        return smoothed

    def _target_pixel(self, hit: GazeHit | None = None) -> tuple[int, int]:
        g = hit or self.last_hit
        rect = getattr(self, "target_rect", None)
        if rect is not None:
            x, y, width, height = rect
            return (x + int(g.u * max(1, width-1)), y + int(g.v * max(1, height-1)))
        sw, sh = self.backend.get_screen_size()
        px = max(0, min(sw - 1, int(round(g.u * max(1, sw - 1)))))
        py = max(0, min(sh - 1, int(round(g.v * max(1, sh - 1)))))
        return (px, py)

    def perform_click(self, button: str = "left") -> bool:
        if not self.enabled or not self.last_hit.hit:
            return False
        focus = getattr(self, "window_focus", None)
        if focus is not None and not focus():
            return False
        self.wake()
        px, py = self._target_pixel()
        self._last_set_pos = (px, py)
        self._physical_override_until = 0.0
        if button == "right":
            self.backend.right_click(px, py)
        elif button == "double":
            self.backend.double_click(px, py)
        else:
            self.backend.left_click(px, py)
        return True

    def perform_scroll(self, delta_ticks: float) -> None:
        if self.enabled:
            self.wake()
            self.backend.scroll(delta_ticks)

    def tap_media_play_pause(self) -> None:
        self.backend.tap_vk(VK_MEDIA_PLAY_PAUSE)

    def tap_escape(self) -> None:
        self.backend.tap_vk(VK_ESCAPE)

    def send_unicode_codepoint(self, codepoint: int) -> bool:
        if codepoint <= 0 or codepoint > 0x10FFFF or (0xD800 <= codepoint <= 0xDFFF):
            return False
        self.backend.send_unicode_text(chr(codepoint))
        return True

    def send_unicode_text(self, text: str) -> bool:
        if not text or any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
            return False
        self.backend.send_unicode_text(text)
        return True

    def tap_virtual_key(self, vk_code: int) -> bool:
        if vk_code <= 0 or vk_code > 0xFF:
            return False
        self.backend.tap_vk(vk_code)
        return True

    def trigger_dictation(self) -> None:
        """Send Windows Win+H hotkey to toggle hands-free voice dictation."""
        self.backend.tap_hotkey(VK_LWIN, VK_H)
