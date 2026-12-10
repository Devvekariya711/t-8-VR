"""Zero-stall PC Spectator Mirror window (left-eye BT.709 NV12->BGRA on background Win32 thread)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import threading
import time
from typing import Callable

import numpy as np

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
CW_USEDEFAULT = 0x80000000

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_APP = 0x8000
WM_APP_FRAME = WM_APP + 1
WM_APP_SHUTDOWN = WM_APP + 2

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0
COLORONCOLOR = 3
COLOR_WINDOW = 5


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wt.DWORD * 3),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wt.HDC),
        ("fErase", wt.BOOL),
        ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL),
        ("fIncUpdate", wt.BOOL),
        ("rgbReserved", ctypes.c_ubyte * 32),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt", wt.POINT),
    ]


def nv12_left_eye_to_bgra(
    y_half_rows: np.ndarray,
    uv_half_rows: np.ndarray,
    out_bgra: np.ndarray | None = None,
) -> np.ndarray:
    """Convert half-height left-eye NV12 slices `(hm, eye_w)` to top-down BGRA `(hm, eye_w // 2, 4)`."""
    hm, eye_w = y_half_rows.shape
    wm = eye_w // 2
    y_c = y_half_rows[:, 0 : wm * 2 : 2].astype(np.int32) - 16
    d_c = uv_half_rows[:, 0 : wm * 2 : 2].astype(np.int32) - 128
    e_c = uv_half_rows[:, 1 : wm * 2 : 2].astype(np.int32) - 128

    c298 = 298 * y_c + 128
    r = np.clip((c298 + 459 * e_c) >> 8, 0, 255)
    g = np.clip((c298 - 55 * d_c - 136 * e_c) >> 8, 0, 255)
    b = np.clip((c298 + 541 * d_c) >> 8, 0, 255)

    if out_bgra is None or out_bgra.shape != (hm, wm, 4):
        out_bgra = np.empty((hm, wm, 4), dtype=np.uint8)
    out_bgra[:, :, 0] = b
    out_bgra[:, :, 1] = g
    out_bgra[:, :, 2] = r
    out_bgra[:, :, 3] = 255
    return out_bgra


class SpectatorMirror:
    """Lightweight left-eye PC preview window running on a background Win32 thread."""

    def __init__(
        self,
        src_width: int = 2340,
        src_height: int = 1080,
        title: str = "t-8-VR Spectator Mirror (Left Eye)",
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        self.src_width = int(src_width)
        self.src_height = int(src_height)
        self.eye_w = self.src_width // 2
        self.half_h = self.src_height // 2
        self.frame_width = self.eye_w // 2
        self.frame_height = self.half_h
        self.title = title
        self._on_closed = on_closed

        # Ping-pong stride-1 half-res NV12 left-eye staging buffers (written only every 2nd frame)
        self._y_bufs = [
            np.empty((self.half_h, self.eye_w), dtype=np.uint8),
            np.empty((self.half_h, self.eye_w), dtype=np.uint8),
        ]
        self._uv_bufs = [
            np.empty((self.half_h, self.eye_w), dtype=np.uint8),
            np.empty((self.half_h, self.eye_w), dtype=np.uint8),
        ]
        self._write_idx = 0
        self._read_idx = 1
        self._has_frame = False
        self._frame_seq = 0
        self._last_submit_s = 0.0
        self._lock = threading.Lock()

        self._running = False
        self._thread: threading.Thread | None = None
        self._hwnd = 0
        self._ready_ev = threading.Event()
        self._wndproc_ref = None
        self.capture_excluded = False

    def start(self) -> bool:
        """Open the spectator window asynchronously if running on Windows."""
        if os.name != "nt":
            return False
        if self._running and self._thread is not None and self._thread.is_alive():
            return True
        self._running = True
        self._ready_ev.clear()
        self._thread = threading.Thread(target=self._ui_loop, name="SpectatorMirror", daemon=True)
        self._thread.start()
        self._ready_ev.wait(timeout=2.0)
        return self._hwnd != 0

    @property
    def is_open(self) -> bool:
        return self._running and self._hwnd != 0

    def submit_nv12(
        self,
        y_buf: bytearray | bytes | memoryview,
        uv_buf: bytearray | bytes | memoryview,
        width: int,
        height: int,
        every_n: int = 2,
        min_interval_s: float = 0.030,
    ) -> bool:
        """Copy left-eye NV12 slices into staging at <= 33 Hz (`< 0.15 ms` avg overhead)."""
        if not self.is_open or width != self.src_width or height != self.src_height:
            return False
        seq = self._frame_seq
        self._frame_seq = seq + 1
        if every_n > 1 and (seq % every_n) != 0:
            return False
        now = time.perf_counter()
        if min_interval_s > 0.0 and (now - self._last_submit_s) < min_interval_s:
            return False
        self._last_submit_s = now

        y2 = np.frombuffer(y_buf, dtype=np.uint8).reshape((height, width))
        uv2 = np.frombuffer(uv_buf, dtype=np.uint8).reshape((self.half_h, width))
        with self._lock:
            np.copyto(self._y_bufs[self._write_idx], y2[0 : height : 2, : self.eye_w])
            np.copyto(self._uv_bufs[self._write_idx], uv2[:, : self.eye_w])
            self._write_idx, self._read_idx = self._read_idx, self._write_idx
            self._has_frame = True

        hwnd = self._hwnd
        if hwnd and os.name == "nt":
            try:
                ctypes.windll.user32.PostMessageW(wt.HWND(hwnd), WM_APP_FRAME, 0, 0)
            except Exception:
                pass
        return True

    def latest_bgra(self) -> np.ndarray | None:
        """Decode and return the latest staged left-eye frame as BGRA for tests or callers."""
        with self._lock:
            if not self._has_frame:
                return None
            y_cp = self._y_bufs[self._read_idx].copy()
            uv_cp = self._uv_bufs[self._read_idx].copy()
        return nv12_left_eye_to_bgra(y_cp, uv_cp)

    def stop(self) -> None:
        """Close the spectator window and wait cleanly for its thread."""
        self._running = False
        hwnd = self._hwnd
        if hwnd and os.name == "nt":
            try:
                ctypes.windll.user32.PostMessageW(wt.HWND(hwnd), WM_APP_SHUTDOWN, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
        self._thread = None
        self._hwnd = 0

    def _ui_loop(self) -> None:
        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        k32 = ctypes.windll.kernel32

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        k32.GetModuleHandleW.restype = wt.HMODULE

        u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wt.ATOM
        u32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
        u32.UnregisterClassW.restype = wt.BOOL
        u32.CreateWindowExW.argtypes = [
            wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
        ]
        u32.CreateWindowExW.restype = wt.HWND
        u32.DestroyWindow.argtypes = [wt.HWND]
        u32.DestroyWindow.restype = wt.BOOL
        u32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
        u32.LoadCursorW.restype = wt.HANDLE
        u32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wt.HWND, wt.UINT, wt.UINT]
        u32.GetMessageW.restype = wt.BOOL
        u32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
        u32.TranslateMessage.restype = wt.BOOL
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        u32.DispatchMessageW.restype = LRESULT
        u32.PostQuitMessage.argtypes = [ctypes.c_int]
        u32.PostQuitMessage.restype = None
        u32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(_PAINTSTRUCT)]
        u32.BeginPaint.restype = wt.HDC
        u32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(_PAINTSTRUCT)]
        u32.EndPaint.restype = wt.BOOL
        u32.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT), wt.BOOL]
        u32.InvalidateRect.restype = wt.BOOL
        u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u32.GetClientRect.restype = wt.BOOL
        u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.PostMessageW.restype = wt.BOOL
        u32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
        u32.SetWindowDisplayAffinity.restype = wt.BOOL
        g32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
        g32.SetStretchBltMode.restype = ctypes.c_int
        g32.StretchDIBits.argtypes = [
            wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.POINTER(_BITMAPINFO), wt.UINT, wt.DWORD,
        ]
        g32.StretchDIBits.restype = ctypes.c_int

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.frame_width
        bmi.bmiHeader.biHeight = -self.frame_height  # Top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bmi.bmiHeader.biSizeImage = self.frame_width * self.frame_height * 4

        y_local = np.empty((self.half_h, self.eye_w), dtype=np.uint8)
        uv_local = np.empty((self.half_h, self.eye_w), dtype=np.uint8)
        bgra_scratch = np.empty((self.frame_height, self.frame_width, 4), dtype=np.uint8)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_APP_FRAME:
                u32.InvalidateRect(hwnd, None, False)
                return 0
            if msg == WM_APP_SHUTDOWN:
                u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_CLOSE:
                self._running = False
                u32.DestroyWindow(hwnd)
                if self._on_closed is not None:
                    try:
                        self._on_closed()
                    except Exception:
                        pass
                return 0
            if msg == WM_DESTROY:
                u32.PostQuitMessage(0)
                return 0
            if msg == WM_PAINT:
                ps = _PAINTSTRUCT()
                hdc = u32.BeginPaint(hwnd, ctypes.byref(ps))
                try:
                    rc = wt.RECT()
                    u32.GetClientRect(hwnd, ctypes.byref(rc))
                    dst_w = max(1, rc.right - rc.left)
                    dst_h = max(1, rc.bottom - rc.top)
                    with self._lock:
                        has_fr = self._has_frame
                        if has_fr:
                            np.copyto(y_local, self._y_bufs[self._read_idx])
                            np.copyto(uv_local, self._uv_bufs[self._read_idx])
                    if has_fr:
                        nv12_left_eye_to_bgra(y_local, uv_local, bgra_scratch)
                        src_ptr = bgra_scratch.ctypes.data_as(ctypes.c_void_p)
                        g32.SetStretchBltMode(hdc, COLORONCOLOR)
                        g32.StretchDIBits(
                            hdc,
                            0, 0, dst_w, dst_h,
                            0, 0, self.frame_width, self.frame_height,
                            src_ptr,
                            ctypes.byref(bmi),
                            DIB_RGB_COLORS,
                            SRCCOPY,
                        )
                finally:
                    u32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            return int(u32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = WNDPROC(_wnd_proc)
        hinst = k32.GetModuleHandleW(None)
        cls_name = f"T8VR_Mirror_{id(self)}"
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
        wc.hInstance = hinst
        wc.hCursor = u32.LoadCursorW(None, ctypes.c_void_p(32512))
        wc.hbrBackground = wt.HBRUSH(COLOR_WINDOW + 1)
        wc.lpszClassName = cls_name
        atom = u32.RegisterClassExW(ctypes.byref(wc))

        init_w = max(480, min(900, int(round(620 * (self.frame_width / float(max(1, self.frame_height)))))))
        init_h = 620
        hwnd = u32.CreateWindowExW(
            0,
            cls_name,
            self.title,
            WS_OVERLAPPEDWINDOW | WS_VISIBLE,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            init_w,
            init_h,
            None,
            None,
            hinst,
            None,
        )
        self._hwnd = int(hwnd or 0)
        if self._hwnd:
            # Exclude spectator window from Desktop Duplication / BitBlt capture to avoid hall-of-mirrors.
            self.capture_excluded = bool(u32.SetWindowDisplayAffinity(self._hwnd, WDA_EXCLUDEFROMCAPTURE))
        self._ready_ev.set()
        if not self._hwnd:
            self._running = False
            if atom:
                try:
                    u32.UnregisterClassW(cls_name, hinst)
                except Exception:
                    pass
            return

        msg = _MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

        self._hwnd = 0
        self._running = False
        if atom:
            try:
                u32.UnregisterClassW(cls_name, hinst)
            except Exception:
                pass
