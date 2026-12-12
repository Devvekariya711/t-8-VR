"""Three fixed VR slots. Native WGC capture and geometry stay on the PC."""
from __future__ import annotations
import ctypes as c
from ctypes import wintypes as w
import json
import math
import os
from pathlib import Path
import threading
import time

from menu_library import stable_id
from protocol import quat_to_rot_mat3

ROOT = Path(__file__).resolve().parent
ATLAS_W, ATLAS_H = 2560, 1440
YAW = (-60., 0., 60.)


def list_windows() -> list[dict]:
    if os.name != "nt": return []
    user, dwm = c.windll.user32, c.windll.dwmapi
    user.IsWindowVisible.argtypes = [w.HWND]
    user.GetWindowTextLengthW.argtypes = [w.HWND]
    user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    user.GetWindowLongW.argtypes = [w.HWND, c.c_int]
    user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    dwm.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]
    rows = []
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    @callback
    def visit(hwnd, _):
        if not user.IsWindowVisible(hwnd): return True
        cloaked = c.c_int(0)
        if dwm.DwmGetWindowAttribute(hwnd, 14, c.byref(cloaked), c.sizeof(cloaked)) == 0 and cloaked.value:
            return True
        if user.GetWindowLongW(hwnd, -20) & 0xA0:  # skip WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT overlays
            return True
        length = user.GetWindowTextLengthW(hwnd)
        if length <= 0: return True
        title = c.create_unicode_buffer(length+1)
        user.GetWindowTextW(hwnd, title, len(title))
        text = title.value[:160]
        if text in ("Program Manager", "Task Switching"): return True
        rect, pid = w.RECT(), w.DWORD()
        user.GetWindowRect(hwnd, c.byref(rect))
        user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        if rect.right-rect.left < 100 or rect.bottom-rect.top < 70 or pid.value == os.getpid(): return True
        key = stable_id(f"{pid.value}:{hwnd}")
        rows.append({"id": key, "title": text, "hwnd": int(hwnd), "pid": pid.value,
                     "width": rect.right-rect.left, "height": rect.bottom-rect.top})
        return True
    user.EnumWindows(visit, 0)
    return rows


def slot_hit(quat, slot: dict, aspect: float) -> tuple[bool, float, float]:
    rot = quat_to_rot_mat3(*quat)
    dx, dy, dz = -rot[6], -rot[7], -rot[8]
    yaw = math.radians(YAW[slot["slot"]])
    x, z = math.cos(yaw)*dx + math.sin(yaw)*dz, -math.sin(yaw)*dx + math.cos(yaw)*dz
    arc = math.radians(45. * slot["scale"])
    if slot["curved"]:
        t = 2.2 / max(.0001, math.hypot(x, z))
        u = math.atan2(x, -z) / arc + .5
    else:
        if z >= -.0001: return False, .5, .5
        t = -2.2/z
        u = (x*t)/(arc*2.2)+.5
    v = .5 - dy*t/(arc*2.2/max(.2, aspect))
    return 0 <= u <= 1 and 0 <= v <= 1, u, v


class WindowManager:
    def __init__(self, layout_path: Path | None = None):
        self.layout_path = layout_path or ROOT / "window-layout.json"
        self.lock = threading.RLock()
        self.entries: dict[str, dict] = {}
        self.slots = [{"slot": i, "id": "", "title": "", "scale": 1., "curved": True} for i in range(3)]
        if self.layout_path.is_file():
            try:
                rows = json.loads(self.layout_path.read_text(encoding="utf-8"))
                for i, row in enumerate(rows[:3]):
                    self.slots[i].update({"title": str(row.get("title", "")), "scale": max(.75, min(1.25, float(row.get("scale", 1)))), "curved": bool(row.get("curved", True))})
            except (OSError, ValueError, TypeError): pass
        self.dll_path = ROOT / "native" / "build" / "t8vr_capture.dll"
        self.available = os.name == "nt" and self.dll_path.is_file()
        self._active = False
        self.error = ""
        self._stop = threading.Event()
        self._version = 0
        self._latest = None
        if any(s["title"] for s in self.slots) and os.name == "nt":
            try:
                self.catalog()
            except Exception:
                pass
        self._thread = threading.Thread(target=self._run, daemon=True, name="WindowCapture")
        self._thread.start()

    @property
    def active(self) -> bool:
        return self._active

    @active.setter
    def active(self, value: bool) -> None:
        new_val = bool(value)
        was_active = self._active
        self._active = new_val
        if new_val and not was_active:
            with self.lock:
                needs_resolve = any(s["title"] and s["id"] not in self.entries for s in self.slots)
            if needs_resolve:
                self.catalog()

    def catalog(self):
        rows = list_windows()
        with self.lock:
            self.entries = {r["id"]: r for r in rows}
            for slot in self.slots:
                if slot["id"] in self.entries:
                    slot["title"] = self.entries[slot["id"]]["title"]
                elif slot["title"]:
                    slot["id"] = next((r["id"] for r in rows if r["title"] == slot["title"]), "")
                else:
                    slot["id"] = ""
            return [{"id": r["id"], "title": r["title"]} for r in rows]

    def command(self, cmd):
        if not self.available: raise ValueError("Windows capture helper is unavailable")
        raw_index = cmd.get("slot", -1)
        if isinstance(raw_index, bool):
            raise ValueError("Choose left, center or right slot")
        index = int(raw_index)
        if not 0 <= index < 3: raise ValueError("Choose left, center or right slot")
        with self.lock:
            slot = self.slots[index]
            op = cmd.get("op")
            if op == "assign":
                key = str(cmd.get("value", ""))
                if key not in self.entries: raise ValueError("Window closed; refresh the window list")
                slot["id"], slot["title"] = key, self.entries[key]["title"]
            elif op == "remove": slot.update(id="", title="")
            elif op == "scale":
                raw_v = cmd.get("value")
                if isinstance(raw_v, bool) or raw_v is None:
                    raise ValueError("Size must be 75–125 percent")
                v = float(raw_v)
                if not math.isfinite(v) or not .75 <= v <= 1.25: raise ValueError("Size must be 75–125 percent")
                slot["scale"] = v
            elif op == "curved":
                if not isinstance(cmd.get("value"), bool): raise ValueError("Invalid shape")
                slot["curved"] = cmd["value"]
            elif op == "swap":
                raw_other = cmd.get("value")
                if isinstance(raw_other, bool) or raw_other is None:
                    raise ValueError("Invalid slot")
                other = int(raw_other)
                if not 0 <= other < 3: raise ValueError("Invalid slot")
                self.slots[index], self.slots[other] = self.slots[other], self.slots[index]
                self.slots[index]["slot"], self.slots[other]["slot"] = index, other
            elif op == "focus":
                row = self.entries.get(slot["id"])
                if not row or not self._focus(row): raise ValueError("Windows did not allow this window to take focus")
            else: raise ValueError("Unknown window operation")
            self.layout_path.write_text(json.dumps(self.slots, ensure_ascii=False, indent=2), encoding="utf-8")

    def _focus(self, row):
        user = c.windll.user32
        user.ShowWindow.argtypes = [w.HWND, c.c_int]
        user.SetForegroundWindow.argtypes = [w.HWND]
        user.GetForegroundWindow.restype = w.HWND
        user.ShowWindow(row["hwnd"], 9)
        user.SetForegroundWindow(row["hwnd"])
        return user.GetForegroundWindow() == row["hwnd"]

    def gaze(self, quat, gaze, follow):
        from gaze_input import GazeHit
        with self.lock:
            slots = [dict(s) for s in self.slots]
            entries = dict(self.entries)
        gaze.last_hit = GazeHit(False, .5, .5)
        gaze.target_rect = None
        for slot in slots:
            row = entries.get(slot["id"])
            if not row: continue
            rect = w.RECT()
            user = c.windll.user32
            user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
            user.GetForegroundWindow.restype = w.HWND
            if not user.GetWindowRect(row["hwnd"], c.byref(rect)): continue
            width, height = rect.right-rect.left, rect.bottom-rect.top
            hit, u, v = slot_hit(quat, slot, width/max(1,height))
            if hit:
                # Do not focus on mere head movement. Clicking can explicitly focus first.
                gaze.last_hit = GazeHit(True, u, v)
                gaze.target_rect = (rect.left, rect.top, width, height)
                gaze.window_focus = lambda row=row: self._focus(row)
                if follow and user.GetForegroundWindow() == row["hwnd"]:
                    gaze.backend.move_cursor(*gaze._target_pixel())
                return slot["slot"], u, v
        gaze.window_focus = None
        return -1, .5, .5

    def snapshot(self):
        with self.lock: return [dict(s) for s in self.slots]

    def frame(self):
        with self.lock: return self._latest

    def _run(self):
        if not self.available: return
        dll = None
        handle = None
        try:
            dll = c.CDLL(str(self.dll_path))
            dll.t8_create.restype = c.c_void_p
            dll.t8_set.argtypes = [c.c_void_p, c.c_int, c.c_void_p]
            dll.t8_read.argtypes = [c.c_void_p, c.c_void_p, c.c_int, c.POINTER(c.c_int)]
            dll.t8_destroy.argtypes = [c.c_void_p]
            handle = dll.t8_create()
            if not handle: raise RuntimeError("WGC/D3D11 initialization failed")
            buf = c.create_string_buffer(ATLAS_W*ATLAS_H*4)
            sizes = (c.c_int*6)()
            previous = [None]*3
            seq = 0
            while not self._stop.wait(1/30):
                with self.lock:
                    chosen = [self.entries.get(s["id"], {}).get("hwnd", 0) if self.active else 0 for s in self.slots]
                for i, hwnd in enumerate(chosen):
                    if hwnd != previous[i]:
                        if dll.t8_set(handle, i, c.c_void_p(hwnd)) != 0:
                            self.error = "This window cannot be captured"
                        previous[i] = hwnd
                if not any(chosen): continue
                result = dll.t8_read(handle, buf, len(buf), sizes)
                if result > 0:
                    seq += 1
                    with self.lock:
                        self._latest = (seq, ATLAS_W, ATLAS_H, bytes(buf), tuple(sizes))
                elif result < 0: self.error = "Window capture unavailable"
        except Exception as exc:
            self.error = str(exc)
            self.available = False
        finally:
            if handle and dll: dll.t8_destroy(handle)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=3)
