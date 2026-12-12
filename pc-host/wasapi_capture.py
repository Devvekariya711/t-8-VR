"""WASAPI loopback capture (per-process Win10 21H2+/Win11 + default endpoint) for Phase 12 spatial audio."""

from __future__ import annotations

import ctypes
import threading
import time
from pathlib import Path
from typing import Any, Callable

from media_player import WaveOutAudioSink
from protocol import AUDIO_CODEC_IMA_ADPCM, AUDIO_CODEC_PCM16, AudioFrameHeader
from spatial_audio import BLOCK_FRAMES, SAMPLE_RATE, BinauralAudioMixer, encode_ima_adpcm_stereo

_USER32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
_AUDIO_DLL: Any = None


def _load_audio_dll() -> Any:
    global _AUDIO_DLL
    if _AUDIO_DLL is not None:
        return _AUDIO_DLL
    dll_path = Path(__file__).resolve().parent / "native" / "t8vr_audio.dll"
    if not dll_path.is_file():
        return None
    lib = ctypes.CDLL(str(dll_path))
    lib.t8_audio_create.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.t8_audio_create.restype = ctypes.c_void_p

    lib.t8_audio_is_process_loopback.argtypes = [ctypes.c_void_p]
    lib.t8_audio_is_process_loopback.restype = ctypes.c_int32

    lib.t8_audio_read.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int16),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    lib.t8_audio_read.restype = ctypes.c_int32

    lib.t8_audio_destroy.argtypes = [ctypes.c_void_p]
    lib.t8_audio_destroy.restype = None
    _AUDIO_DLL = lib
    return lib


def get_hwnd_pid(hwnd: int) -> int:
    """Resolve owning PID for a Win32 HWND, returning 0 on failure."""
    if not hwnd or _USER32 is None:
        return 0
    pid = ctypes.c_uint32(0)
    try:
        _USER32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    except Exception:
        return 0
    return int(pid.value)


class WasapiAudioTap:
    """Wraps a single native `t8vr_audio.dll` WASAPI loopback stream (`48 kHz` stereo S16)."""

    def __init__(
        self,
        target_pid: int = 0,
        sample_rate: int = SAMPLE_RATE,
        channels: int = 2,
        allow_fallback: bool = True,
    ) -> None:
        self.target_pid = max(0, int(target_pid))
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self._lib = _load_audio_dll()
        self._handle: int | None = None
        self.is_process_loopback = False

        if self._lib is not None:
            h = self._lib.t8_audio_create(
                ctypes.c_uint32(self.target_pid),
                ctypes.c_uint32(self.sample_rate),
                ctypes.c_uint32(self.channels),
                ctypes.c_uint32(1 if allow_fallback else 0),
            )
            if h:
                self._handle = int(h)
                self.is_process_loopback = bool(self._lib.t8_audio_is_process_loopback(ctypes.c_void_p(self._handle)))
        self._buf = (ctypes.c_int16 * (BLOCK_FRAMES * 4 * 2))()
        self._out_frames = ctypes.c_uint32(0)

    @property
    def active(self) -> bool:
        return self._handle is not None

    def read(self, max_frames: int = BLOCK_FRAMES * 4) -> bytes:
        if self._handle is None or self._lib is None:
            return b""
        cap = min(int(max_frames), len(self._buf) // 2)
        self._out_frames.value = 0
        rc = self._lib.t8_audio_read(
            ctypes.c_void_p(self._handle),
            self._buf,
            ctypes.c_uint32(cap),
            ctypes.byref(self._out_frames),
        )
        n = int(self._out_frames.value)
        if rc != 0 or n <= 0:
            return b""
        return ctypes.string_at(self._buf, n * 4)

    def close(self) -> None:
        if self._handle is not None and self._lib is not None:
            h = self._handle
            self._handle = None
            try:
                self._lib.t8_audio_destroy(ctypes.c_void_p(h))
            except Exception:
                pass


class MultiSourceWasapiManager:
    """Pumps desktop and per-window WASAPI loopback streams into `BinauralAudioMixer`."""

    def __init__(self, mixer: BinauralAudioMixer) -> None:
        self.mixer = mixer
        self._lock = threading.Lock()
        self._targets: dict[str, tuple[int, float, float, float]] = {}
        self._taps: dict[str, tuple[int, WasapiAudioTap]] = {}
        self._enabled = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def dll_available() -> bool:
        return _load_audio_dll() is not None

    def set_enabled(self, enabled: bool) -> None:
        want = bool(enabled)
        if want == self._enabled:
            return
        self._enabled = want
        if want and self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_loop, name="t8vr-wasapi", daemon=True)
            self._thread.start()
        elif not want:
            self.set_targets({})

    def set_targets(self, targets: dict[str, tuple[int, float, float, float]]) -> None:
        """Set desired `{name: (pid, yaw_deg, pitch_deg, gain)}`.

        `pid == 0` captures default Windows desktop output. Two targets with the same non-zero PID
        share one capture stream so audio isn't double-counted.
        """
        with self._lock:
            self._targets = {k: (max(0, int(v[0])), float(v[1]), float(v[2]), float(v[3])) for k, v in targets.items()}

    def _reconcile_taps(self, desired: dict[str, tuple[int, float, float, float]]) -> None:
        # Close taps no longer present or whose PID changed
        for key in list(self._taps.keys()):
            old_pid, tap = self._taps[key]
            want = desired.get(key)
            if want is None or want[0] != old_pid:
                tap.close()
                del self._taps[key]
                self.mixer.clear_source(key)

        seen_pids: set[int] = set()
        for key, (pid, _yaw, _pitch, _gain) in desired.items():
            if pid > 0 and pid in seen_pids:
                continue
            if pid > 0:
                seen_pids.add(pid)
            if key not in self._taps:
                tap = WasapiAudioTap(target_pid=pid, allow_fallback=(pid == 0))
                if tap.active:
                    self._taps[key] = (pid, tap)
                else:
                    tap.close()

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            if not self._enabled:
                with self._lock:
                    desired = {}
                self._reconcile_taps(desired)
                time.sleep(0.05)
                continue

            with self._lock:
                desired = dict(self._targets)
            self._reconcile_taps(desired)

            did_read = False
            for key, (_pid, tap) in list(self._taps.items()):
                info = desired.get(key)
                if info is None:
                    continue
                _, yaw, pitch, gain = info
                pcm = tap.read(BLOCK_FRAMES * 2)
                if pcm:
                    did_read = True
                    # Avoid pumping complete digital zeros constantly if silent
                    self.mixer.push_source(key, pcm, yaw_deg=yaw, pitch_deg=pitch, gain=gain)
                else:
                    self.mixer.update_source_pose(key, yaw_deg=yaw, pitch_deg=pitch, gain=gain)

            time.sleep(0.008 if did_read else 0.015)

    def stop(self) -> None:
        self._stop.set()
        self._enabled = False
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        for _key, (_pid, tap) in list(self._taps.items()):
            tap.close()
        self._taps.clear()


class AudioRouter:
    """Routes mixed binaural audio blocks to PC WaveOut (media mode) and/or Phone VRAU socket."""

    def __init__(
        self,
        mixer: BinauralAudioMixer,
        wasapi_mgr: MultiSourceWasapiManager,
        pose_getter: Callable[[], tuple[float, float, float, float]],
        send_packet: Callable[[bytes], bool],
        use_adpcm: bool = False,
        enable_pc_waveout: bool = True,
    ) -> None:
        self.mixer = mixer
        self.wasapi_mgr = wasapi_mgr
        self.pose_getter = pose_getter
        self.send_packet = send_packet
        self.use_adpcm = bool(use_adpcm)
        self._mode = "desktop"
        self._audio_output = "pc"  # "pc", "phone", "both"
        self._seq = 0
        self._waveout: WaveOutAudioSink | None = WaveOutAudioSink(sample_rate=SAMPLE_RATE, channels=2) if enable_pc_waveout else None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="t8vr-audio-router", daemon=True)
        self._thread.start()

    def configure(
        self,
        *,
        mode: str,
        spatial_enabled: bool,
        audio_output: str,
        use_adpcm: bool,
        targets: dict[str, tuple[int, float, float, float]],
        media_yaw_deg: float = 0.0,
        media_pitch_deg: float = 0.0,
    ) -> None:
        self._mode = mode
        self._audio_output = audio_output if audio_output in ("pc", "phone", "both") else "pc"
        self.use_adpcm = bool(use_adpcm)
        self.mixer.spatial_enabled = bool(spatial_enabled)
        if mode == "media":
            self.wasapi_mgr.set_enabled(False)
            self.mixer.update_source_pose("media", yaw_deg=media_yaw_deg, pitch_deg=media_pitch_deg, gain=1.0)
        elif self._audio_output in ("phone", "both") and mode in ("desktop", "windows", "steamvr"):
            self.wasapi_mgr.set_targets(targets)
            self.wasapi_mgr.set_enabled(True)
        else:
            self.wasapi_mgr.set_enabled(False)

    def flush(self) -> None:
        self.mixer.clear_all()
        if self._waveout is not None:
            self._waveout.flush()

    def _run(self) -> None:
        while not self._stop.is_set():
            pose_q = self.pose_getter()
            mixed = self.mixer.pop_mixed_block(pose_quat=pose_q, block_frames=BLOCK_FRAMES)
            if mixed is None:
                time.sleep(0.006)
                continue
            pcm_s16, rms = mixed
            output_mode = self._audio_output
            mode = self._mode

            # Media mode uses internal WaveOut so spatialized PC headphones work without loopback echo.
            # Desktop/Windows/SteamVR already play on Windows speakers, so PC WaveOut stays off there.
            if mode == "media" and output_mode in ("pc", "both") and self._waveout is not None:
                self._waveout.write_pcm(pcm_s16)

            if output_mode in ("phone", "both") and rms > 1e-4:
                self._seq += 1
                if self.use_adpcm:
                    payload = encode_ima_adpcm_stereo(pcm_s16)
                    codec = AUDIO_CODEC_IMA_ADPCM
                else:
                    payload = pcm_s16
                    codec = AUDIO_CODEC_PCM16
                if payload:
                    hdr = AudioFrameHeader(seq=self._seq, codec_flags=codec, payload_len=len(payload)).pack()
                    self.send_packet(hdr + payload)

    def stop(self) -> None:
        self._stop.set()
        self.wasapi_mgr.stop()
        self._thread.join(timeout=1.5)
        if self._waveout is not None:
            self._waveout.close()
            self._waveout = None

