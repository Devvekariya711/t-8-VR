"""Windows shell discovery, icons and integrity checks, isolated from rendering."""
from __future__ import annotations
import ctypes as c
from ctypes import wintypes as w
import os

import cv2
import numpy as np


def foreground_integrity_blocked() -> bool:
    if os.name != "nt":
        return False
    kernel, adv, user = c.windll.kernel32, c.windll.advapi32, c.windll.user32
    kernel.OpenProcess.restype = w.HANDLE
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    adv.GetSidSubAuthorityCount.restype = c.POINTER(c.c_ubyte)
    adv.GetSidSubAuthorityCount.argtypes = [c.c_void_p]
    adv.GetSidSubAuthority.restype = c.POINTER(w.DWORD)
    adv.GetSidSubAuthority.argtypes = [c.c_void_p, w.DWORD]
    user.GetForegroundWindow.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]

    def level(process):
        token = w.HANDLE()
        if not adv.OpenProcessToken(process, 8, c.byref(token)):
            return None
        try:
            size = w.DWORD()
            adv.GetTokenInformation(token, 25, None, 0, c.byref(size))
            buf = c.create_string_buffer(size.value)
            if not adv.GetTokenInformation(token, 25, buf, size, c.byref(size)):
                return None
            sid = c.cast(buf, c.POINTER(c.c_void_p))[0]
            n = adv.GetSidSubAuthorityCount(sid)[0]
            return adv.GetSidSubAuthority(sid, n-1)[0]
        finally:
            kernel.CloseHandle(token)
    pid = w.DWORD()
    user.GetWindowThreadProcessId(user.GetForegroundWindow(), c.byref(pid))
    process = kernel.OpenProcess(0x1000, False, pid.value)
    if not process:
        return False
    try:
        target, own = level(process), level(kernel.GetCurrentProcess())
        return target is not None and own is not None and target > own
    finally:
        kernel.CloseHandle(process)


def shell_icon(target: str) -> bytes | None:
    if os.name != "nt":
        return None
    shell, ole, user, gdi = c.windll.shell32, c.windll.ole32, c.windll.user32, c.windll.gdi32
    class SHFILEINFO(c.Structure):
        _fields_ = [("hIcon", w.HANDLE), ("iIcon", c.c_int), ("attributes", w.DWORD), ("name", w.WCHAR*260), ("type", w.WCHAR*80)]
    class BI(c.Structure):
        _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                    ("compression", w.DWORD), ("imageSize", w.DWORD), ("x", w.LONG), ("y", w.LONG), ("colors", w.DWORD), ("important", w.DWORD)]
    ole.CoInitializeEx(None, 2)
    pidl = c.c_void_p()
    icon = None
    dc = bmp = old = None
    try:
        shell.SHParseDisplayName.argtypes = [w.LPCWSTR, c.c_void_p, c.POINTER(c.c_void_p), w.DWORD, c.c_void_p]
        if shell.SHParseDisplayName(target, None, c.byref(pidl), 0, None) != 0:
            return None
        info = SHFILEINFO()
        shell.SHGetFileInfoW.argtypes = [c.c_void_p, w.DWORD, c.c_void_p, c.c_uint, c.c_uint]
        shell.SHGetFileInfoW.restype = c.c_size_t
        if not shell.SHGetFileInfoW(pidl, 0, c.byref(info), c.sizeof(info), 0x100 | 0x8):
            return None
        icon = info.hIcon
        gdi.CreateCompatibleDC.argtypes = [w.HDC]
        gdi.CreateCompatibleDC.restype = w.HDC
        gdi.CreateDIBSection.argtypes = [w.HDC, c.c_void_p, w.UINT, c.POINTER(c.c_void_p), w.HANDLE, w.DWORD]
        gdi.CreateDIBSection.restype = w.HANDLE
        gdi.SelectObject.argtypes = [w.HDC, w.HANDLE]
        gdi.SelectObject.restype = w.HANDLE
        gdi.DeleteObject.argtypes = [w.HANDLE]
        gdi.DeleteDC.argtypes = [w.HDC]
        user.DrawIconEx.argtypes = [w.HDC, c.c_int, c.c_int, w.HANDLE, c.c_int, c.c_int, w.UINT, w.HANDLE, w.UINT]
        user.DestroyIcon.argtypes = [w.HANDLE]
        dc = gdi.CreateCompatibleDC(None)
        bi = BI(c.sizeof(BI), 128, -128, 1, 32, 0, 128*128*4, 0, 0, 0, 0)
        bits = c.c_void_p()
        bmp = gdi.CreateDIBSection(dc, c.byref(bi), 0, c.byref(bits), None, 0)
        old = gdi.SelectObject(dc, bmp)
        c.memset(bits, 0, 128*128*4)
        user.DrawIconEx(dc, 0, 0, icon, 128, 128, 0, None, 3)
        pixels = np.frombuffer(c.string_at(bits, 128*128*4), dtype=np.uint8).reshape(128,128,4)
        ok, data = cv2.imencode(".png", pixels)
        return data.tobytes() if ok else None
    finally:
        if old: gdi.SelectObject(dc, old)
        if bmp: gdi.DeleteObject(bmp)
        if dc: gdi.DeleteDC(dc)
        if icon: user.DestroyIcon(icon)
        if pidl: ole.CoTaskMemFree(pidl)
        ole.CoUninitialize()
