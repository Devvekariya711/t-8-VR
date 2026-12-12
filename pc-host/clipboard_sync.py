"""Phase 12 Bidirectional PC <-> Phone Clipboard Sync (Win32 CF_UNICODETEXT)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import threading

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
MAX_CLIP_BYTES = 720  # fits comfortably inside 1016 B MenuWire packet with JSON envelope


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _truncate_utf8(text: str, max_bytes: int = MAX_CLIP_BYTES) -> str:
    raw = text.encode("utf-8", errors="ignore")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError as exc:
            cut = cut[: exc.start]
    return ""


def read_win32_clipboard() -> str | None:
    """Read current Unicode text from the Windows clipboard without crashing headless/locked desktops."""
    if not hasattr(ctypes, "windll"):
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
    user32.IsClipboardFormatAvailable.restype = wt.BOOL
    user32.GetClipboardData.argtypes = [wt.UINT]
    user32.GetClipboardData.restype = wt.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wt.BOOL
    kernel32.GlobalLock.argtypes = [wt.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
    kernel32.GlobalUnlock.restype = wt.BOOL

    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return None
    finally:
        user32.CloseClipboard()


def write_win32_clipboard(text: str) -> bool:
    """Write Unicode text to the Windows clipboard cleanly."""
    if not hasattr(ctypes, "windll") or text is None:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wt.BOOL
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HANDLE
    kernel32.GlobalLock.argtypes = [wt.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HANDLE]
    kernel32.GlobalFree.restype = wt.HANDLE

    encoded = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    hmem = None
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            return False
        hmem = None  # ownership moved to OS
        return True
    except Exception:
        if hmem:
            kernel32.GlobalFree(hmem)
        return False
    finally:
        user32.CloseClipboard()


class ClipboardSyncService:
    """Maintains loop-suppressed bidirectional clipboard sync between PC and phone."""

    def __init__(self, reader=read_win32_clipboard, writer=write_win32_clipboard) -> None:
        self._reader = reader
        self._writer = writer
        self._lock = threading.Lock()
        self._last_hash = ""
        self._last_text = ""

    def accept_from_phone(self, text: str) -> str:
        clean = _truncate_utf8(str(text or ""), MAX_CLIP_BYTES)
        digest = _digest(clean)
        with self._lock:
            self._last_hash = digest
            self._last_text = clean
        if clean:
            self._writer(clean)
        return clean

    def pull_pc_clipboard(self) -> tuple[str, str]:
        raw = self._reader()
        clean = _truncate_utf8(raw or "", MAX_CLIP_BYTES)
        digest = _digest(clean)
        with self._lock:
            self._last_hash = digest
            self._last_text = clean
        return clean, digest

    def poll_pc_changed(self) -> tuple[str, str] | None:
        raw = self._reader()
        if raw is None:
            return None
        clean = _truncate_utf8(raw, MAX_CLIP_BYTES)
        digest = _digest(clean)
        with self._lock:
            if not clean or digest == self._last_hash:
                return None
            self._last_hash = digest
            self._last_text = clean
            return clean, digest
