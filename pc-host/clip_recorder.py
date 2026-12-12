"""Phase 12 Zero-Overhead Annex-B MP4 Clip Recorder (`F2`)."""

from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from fractions import Fraction
from pathlib import Path

import av

CAPTURES_DIR = Path(__file__).resolve().parent.parent / "captures"


class ClipRecorder:
    """Writes live encoded Annex-B video packets cleanly to an MP4 file on a background thread."""

    def __init__(self, output_dir: Path = CAPTURES_DIR) -> None:
        self.output_dir = Path(output_dir)
        self._lock = threading.Lock()
        self._active = False
        self._waiting_keyframe = True
        self._codec = "hevc"
        self._width = 3840
        self._height = 1776
        self._fps = 60
        self._raw_path: Path | None = None
        self._mp4_path: Path | None = None
        self._last_saved_path: str = ""
        self._frames_written = 0
        self._queue: queue.Queue[bytes | None] = queue.Queue(maxsize=240)
        self._worker: threading.Thread | None = None
        self._started_at = 0.0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def snapshot(self) -> dict:
        with self._lock:
            dur = (time.monotonic() - self._started_at) if self._active else 0.0
            return {
                "recording": self._active,
                "recordSec": round(dur, 1),
                "lastClip": self._last_saved_path,
                "frames": self._frames_written,
            }

    def start(self, codec: str = "hevc", width: int = 3840, height: int = 1776, fps: int = 60) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if self._active and self._mp4_path is not None:
                return self._mp4_path
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            stem = f"t8vr_{stamp}"
            clean_codec = "hevc" if str(codec).lower().startswith("hevc") else "h264"
            ext = ".hevc" if clean_codec == "hevc" else ".h264"
            self._codec = clean_codec
            self._width = int(width)
            self._height = int(height)
            self._fps = max(1, int(fps))
            self._raw_path = self.output_dir / f"{stem}{ext}"
            self._mp4_path = self.output_dir / f"{stem}.mp4"
            self._waiting_keyframe = True
            self._frames_written = 0
            self._started_at = time.monotonic()
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            self._active = True
            raw_path = self._raw_path
            mp4_path = self._mp4_path
        self._worker = threading.Thread(
            target=self._writer_loop,
            args=(raw_path, mp4_path, clean_codec, self._fps),
            name="ClipRecorderWriter",
            daemon=True,
        )
        self._worker.start()
        return mp4_path

    def submit_packet(self, payload: bytes, is_keyframe: bool) -> None:
        if not payload:
            return
        with self._lock:
            if not self._active:
                return
            if self._waiting_keyframe:
                if not is_keyframe:
                    return
                self._waiting_keyframe = False
            self._frames_written += 1
        try:
            self._queue.put_nowait(bytes(payload))
        except queue.Full:
            pass

    def stop(self) -> str:
        with self._lock:
            if not self._active:
                return self._last_saved_path
            self._active = False
            worker = self._worker
            self._worker = None
            out_path = self._mp4_path
            raw_path = self._raw_path
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if worker is not None:
            worker.join(timeout=8.0)
        with self._lock:
            if out_path is not None and out_path.is_file():
                self._last_saved_path = str(out_path)
            elif raw_path is not None and raw_path.is_file():
                self._last_saved_path = str(raw_path)
            return self._last_saved_path

    def _writer_loop(self, raw_path: Path, mp4_path: Path, codec: str, fps: int) -> None:
        wrote_bytes = 0
        try:
            with raw_path.open("wb") as f:
                while True:
                    chunk = self._queue.get()
                    if chunk is None:
                        break
                    f.write(chunk)
                    wrote_bytes += len(chunk)
        except OSError:
            return

        if wrote_bytes <= 0:
            try:
                raw_path.unlink(missing_ok=True)
            except OSError:
                pass
            return

        if self._remux_raw_to_mp4(raw_path, mp4_path, codec, fps):
            try:
                raw_path.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _remux_raw_to_mp4(raw_path: Path, mp4_path: Path, codec: str, fps: int) -> bool:
        try:
            in_fmt = "hevc" if codec == "hevc" else "h264"
            with av.open(str(raw_path), mode="r", format=in_fmt) as inp:
                in_stream = inp.streams.video[0]
                with av.open(str(mp4_path), mode="w") as out:
                    out_stream = out.add_stream(codec, rate=fps)
                    out_stream.width = in_stream.width
                    out_stream.height = in_stream.height
                    out_stream.pix_fmt = "yuv420p"
                    if in_stream.codec_context.extradata:
                        out_stream.codec_context.extradata = in_stream.codec_context.extradata
                    tb = Fraction(1, max(1, fps))
                    pts = 0
                    for packet in inp.demux(in_stream):
                        if packet.dts is None and packet.size == 0:
                            continue
                        packet.stream = out_stream
                        packet.pts = pts
                        packet.dts = pts
                        packet.duration = 1
                        packet.time_base = tb
                        out.mux(packet)
                        pts += 1
            return mp4_path.is_file() and mp4_path.stat().st_size > 0
        except Exception:
            try:
                mp4_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False
