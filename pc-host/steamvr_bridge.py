"""Bridge between t-8-VR host and native SteamVR OpenVR driver (`driver_t8vr.dll`)."""

from __future__ import annotations

import argparse
import ctypes
import json
import mmap
import os
import struct
import subprocess
from pathlib import Path
from typing import Any

POSE_SHM_NAME = "Local\\T8VR_SteamVR_Pose"
FRAME_SHM_NAME = "Local\\T8VR_SteamVR_Frame"
FRAME_EVENT_NAME = "Local\\T8VR_SteamVR_Ready"

SV_POSE_MAGIC = 0x31505653  # "SVP1"
SV_FRAME_MAGIC = 0x31465653  # "SVF1"

SV_BTN_TRIGGER = 1 << 0
SV_BTN_GRIP = 1 << 1
SV_BTN_SYSTEM = 1 << 2
SV_BTN_A = 1 << 3
SV_BTN_RECENTER = 1 << 4

MAX_SBS_W = 2560
MAX_SBS_H = 1280
SLOT_BYTES = MAX_SBS_W * MAX_SBS_H * 4
FRAME_HEADER_BYTES = 64
TOTAL_FRAME_SHM_BYTES = FRAME_HEADER_BYTES + 2 * SLOT_BYTES

# struct T8VRSteamVRPoseShm (64 bytes): magic, seq, qw, qx, qy, qz, buttons, recenter_seq, ipd_m, px, py, pz, pos_flags, reserved[12]
POSE_SHM_STRUCT = struct.Struct("<IIffffIIffffI12s")
# struct T8VRSteamVRFrameHeader (64 bytes): magic, seq, active_slot, width, height, format, flags, timestamp_us, reserved[28]
FRAME_HDR_STRUCT = struct.Struct("<IIIIIIIQ28s")

DEFAULT_DRIVER_DIR = Path(__file__).resolve().parents[1] / "steamvr-driver" / "t8vr"


class SteamVRBridge:
    """Lock-free shared-memory + Win32 Event bridge to `driver_t8vr.dll`."""

    def __init__(self) -> None:
        self._pose_mm: mmap.mmap | None = None
        self._frame_mm: mmap.mmap | None = None
        self._event_handle: int = 0
        self._pose_seq: int = 0
        self._last_frame_seq: int = -1
        self._kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None
        if self._kernel32 is not None:
            self._kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
            self._kernel32.CreateEventW.restype = ctypes.c_void_p
            self._kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            self._kernel32.WaitForSingleObject.restype = ctypes.c_uint32
            self._kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            self._kernel32.CloseHandle.restype = ctypes.c_bool

    def open(self) -> None:
        if self._pose_mm is None:
            self._pose_mm = mmap.mmap(-1, POSE_SHM_STRUCT.size, tagname=POSE_SHM_NAME)
        if self._frame_mm is None:
            self._frame_mm = mmap.mmap(-1, TOTAL_FRAME_SHM_BYTES, tagname=FRAME_SHM_NAME)
        if not self._event_handle and self._kernel32 is not None:
            self._event_handle = int(self._kernel32.CreateEventW(None, False, False, FRAME_EVENT_NAME) or 0)

    def write_pose(
        self,
        qw: float,
        qx: float,
        qy: float,
        qz: float,
        buttons: int = 0,
        recenter_seq: int = 0,
        ipd_m: float = 0.064,
        px: float = 0.0,
        py: float = 0.0,
        pz: float = 0.0,
        has_6dof: bool = False,
    ) -> None:
        self.open()
        assert self._pose_mm is not None
        self._pose_seq += 1
        packed = POSE_SHM_STRUCT.pack(
            SV_POSE_MAGIC,
            self._pose_seq & 0xFFFFFFFF,
            qw,
            qx,
            qy,
            qz,
            buttons & 0xFFFFFFFF,
            recenter_seq & 0xFFFFFFFF,
            float(ipd_m),
            float(px),
            float(py),
            float(pz),
            1 if has_6dof else 0,
            b"\x00" * 12,
        )
        self._pose_mm.seek(0)
        self._pose_mm.write(packed)

    def wait_for_frame(self, timeout_ms: int = 12) -> bool:
        self.open()
        if not self._event_handle or self._kernel32 is None:
            return False
        res = self._kernel32.WaitForSingleObject(ctypes.c_void_p(self._event_handle), timeout_ms)
        return res == 0

    def read_latest_frame(self) -> tuple[int, int, int, int, bytes] | None:
        """Return `(seq, width, height, fmt_code, raw_bytes)` if a new SBS frame is ready (`fmt_code`: 0=BGRA, 1=RGBA)."""
        self.open()
        assert self._frame_mm is not None
        self._frame_mm.seek(0)
        hdr_bytes = self._frame_mm.read(FRAME_HDR_STRUCT.size)
        magic, seq, active_slot, width, height, fmt_code, _flags, _ts, _pad = FRAME_HDR_STRUCT.unpack(hdr_bytes)
        if magic != SV_FRAME_MAGIC or seq == 0 or seq == self._last_frame_seq:
            return None
        if width == 0 or height == 0 or width > MAX_SBS_W or height > MAX_SBS_H:
            return None
        slot = 1 if active_slot == 1 else 0
        nbytes = width * height * 4
        self._frame_mm.seek(FRAME_HEADER_BYTES + slot * SLOT_BYTES)
        raw = self._frame_mm.read(nbytes)
        self._last_frame_seq = seq
        return (seq, width, height, fmt_code, raw)

    def close(self) -> None:
        if self._pose_mm is not None:
            self._pose_mm.close()
            self._pose_mm = None
        if self._frame_mm is not None:
            self._frame_mm.close()
            self._frame_mm = None
        if self._event_handle and self._kernel32 is not None:
            self._kernel32.CloseHandle(ctypes.c_void_p(self._event_handle))
            self._event_handle = 0


def find_steamvr_runtime() -> Path | None:
    """Locate SteamVR runtime directory from openvrpaths or Steam install registry."""
    openvr_cfg = Path(os.environ.get("LOCALAPPDATA", "")) / "openvr" / "openvrpaths.vrpath"
    if openvr_cfg.is_file():
        try:
            data = json.loads(openvr_cfg.read_text(encoding="utf-8"))
            for rt in data.get("runtime", []) or []:
                p = Path(rt)
                if p.exists():
                    return p
        except Exception:
            pass

    if os.name == "nt":
        try:
            import winreg

            for root_key, subkey in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
            ):
                try:
                    with winreg.OpenKey(root_key, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, "SteamPath")
                        cand = Path(val) / "steamapps" / "common" / "SteamVR"
                        if cand.exists():
                            return cand
                except OSError:
                    continue
        except ImportError:
            pass
    return None


def register_steamvr_driver(
    driver_dir: Path | None = None,
    vrpath_file: Path | None = None,
) -> tuple[bool, str]:
    """Register `driver_t8vr` in OpenVR `openvrpaths.vrpath` (and invoke `vrpathreg.exe` if SteamVR exists)."""
    drv = (driver_dir or DEFAULT_DRIVER_DIR).resolve()
    manifest = drv / "driver.vrdrivermanifest"
    dll = drv / "bin" / "win64" / "driver_t8vr.dll"
    if not manifest.is_file() or not dll.is_file():
        return (False, f"Driver files incomplete in {drv} (run steamvr-driver/build_driver.ps1 first).")

    cfg_path = vrpath_file or (Path(os.environ.get("LOCALAPPDATA", "")) / "openvr" / "openvrpaths.vrpath")
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {}

    ext = [str(x) for x in (data.get("external_drivers") or []) if x]
    norm_drv = os.path.normcase(str(drv))
    if not any(os.path.normcase(os.path.abspath(p)) == norm_drv for p in ext):
        ext.append(str(drv))
    data["external_drivers"] = ext
    if "version" not in data:
        data["version"] = 1
    cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    rt = find_steamvr_runtime()
    if rt is not None:
        vrpathreg = rt / "bin" / "win64" / "vrpathreg.exe"
        if vrpathreg.is_file():
            subprocess.run(
                [str(vrpathreg), "adddriver", str(drv)],
                check=False,
                capture_output=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return (True, f"Registered t8vr SteamVR driver into {cfg_path} (SteamVR found at {rt}).")

    return (
        True,
        f"Pre-registered t8vr SteamVR driver in {cfg_path}. "
        "Note: SteamVR is not installed yet — once you install Steam & SteamVR from Steam, t8vr will activate automatically.",
    )


def check_steamvr_setup(
    driver_dir: Path | None = None,
    vrpath_file: Path | None = None,
) -> dict[str, Any]:
    """Inspect `driver_t8vr.dll` build, OpenVR registration, and live SteamVR installation."""
    drv = (driver_dir or DEFAULT_DRIVER_DIR).resolve()
    manifest = drv / "driver.vrdrivermanifest"
    dll = drv / "bin" / "win64" / "driver_t8vr.dll"
    cfg_path = vrpath_file or (Path(os.environ.get("LOCALAPPDATA", "")) / "openvr" / "openvrpaths.vrpath")

    registered = False
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            ext = [str(x) for x in (data.get("external_drivers") or []) if x]
            norm_drv = os.path.normcase(str(drv))
            registered = any(os.path.normcase(os.path.abspath(p)) == norm_drv for p in ext)
        except Exception:
            registered = False

    rt = find_steamvr_runtime()
    vrserver = (rt / "bin" / "win64" / "vrserver.exe") if rt is not None else None
    vrstartup = (rt / "bin" / "win64" / "vrstartup.exe") if rt is not None else None
    steamvr_installed = bool(rt is not None and (vrserver.is_file() if vrserver else False))
    ready = manifest.is_file() and dll.is_file() and registered and steamvr_installed
    return {
        "driver_dir": str(drv),
        "dll_exists": dll.is_file(),
        "manifest_exists": manifest.is_file(),
        "vrpath_file": str(cfg_path),
        "openvr_registered": registered,
        "steamvr_installed": steamvr_installed,
        "runtime_path": str(rt) if rt is not None else None,
        "vrstartup_path": str(vrstartup) if (vrstartup and vrstartup.is_file()) else None,
        "ready": ready,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect or register the t-8-VR SteamVR virtual HMD driver.")
    parser.add_argument("--register", action="store_true", help="Register driver_t8vr in openvrpaths.vrpath")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print pre-flight status JSON and exit 0 if ready for live validation or 2 if SteamVR is not installed yet",
    )
    args = parser.parse_args()

    if args.register:
        ok, msg = register_steamvr_driver()
        print(msg)
        if not ok:
            return 1

    status = check_steamvr_setup()
    print(json.dumps(status, indent=2))
    if args.check:
        return 0 if status["ready"] else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
