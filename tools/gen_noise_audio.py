"""Generate 128x128 toroidal blue-noise glass grain & Ogg Vorbis UI cues."""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import wave

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TEX_DIR = ROOT / "android-client" / "app" / "src" / "main" / "assets" / "ui" / "textures"
RAW_DIR = ROOT / "android-client" / "app" / "src" / "main" / "res" / "raw"
SR = 44100


def build_blue_noise(size: int = 128, out_path: Path = TEX_DIR / "noise.png") -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261212)
    # Toroidal Void-and-Cluster approximation via FFT high-pass + rank histogram equalization
    white = rng.normal(size=(size, size))
    fy = np.fft.fftfreq(size)[:, None]
    fx = np.fft.fftfreq(size)[None, :]
    r = np.sqrt(fx * fx + fy * fy)
    hp = 1.0 - np.exp(-(r * r) / (2.0 * (0.14 ** 2)))
    hp[0, 0] = 0.0
    filtered = np.fft.ifft2(np.fft.fft2(white) * hp).real
    order = np.argsort(filtered.ravel(), kind="mergesort")
    ranked = np.empty_like(order, dtype=np.uint8)
    ranked[order] = np.floor(np.linspace(0, 255.999, size * size)).astype(np.uint8)
    img = ranked.reshape(size, size)
    cv2.imwrite(str(out_path), img)


def _write_ogg(samples: np.ndarray, out_ogg: Path) -> None:
    out_ogg.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(samples * 32767.0, -32767.0, 32767.0).astype("<i2")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), "-c:a", "libvorbis", "-q:a", "4", str(out_ogg)],
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        wav_path.unlink(missing_ok=True)


def build_audio_cues() -> None:
    # 1. ui_click.ogg (110 ms, warm glass-wood spatial tap)
    n = int(SR * 0.110)
    t = np.arange(n) / SR
    env = np.minimum(1.0, t / 0.002) * np.exp(-t * 48.0)
    click = env * (0.65 * np.sin(2 * np.pi * (1080 - 280 * t / 0.11) * t) + 0.35 * np.sin(2 * np.pi * 2140 * t)) * 0.28
    _write_ogg(click, RAW_DIR / "ui_click.ogg")

    # 2. ui_open.ogg (210 ms, soft rising translucent fifth)
    n = int(SR * 0.210)
    t = np.arange(n) / SR
    env = np.minimum(1.0, t / 0.012) * np.exp(-t * 14.0)
    f = 440.0 + 220.0 * (1.0 - np.exp(-t * 18.0))
    phase = 2 * np.pi * np.cumsum(f) / SR
    open_sfx = env * (0.72 * np.sin(phase) + 0.28 * np.sin(phase * 1.5)) * 0.24
    _write_ogg(open_sfx, RAW_DIR / "ui_open.ogg")

    # 3. ui_close.ogg (175 ms, gentle falling settle)
    n = int(SR * 0.175)
    t = np.arange(n) / SR
    env = np.minimum(1.0, t / 0.008) * np.exp(-t * 19.0)
    f = 580.0 - 210.0 * (1.0 - np.exp(-t * 16.0))
    phase = 2 * np.pi * np.cumsum(f) / SR
    close_sfx = env * (0.75 * np.sin(phase) + 0.25 * np.sin(phase * 0.5)) * 0.22
    _write_ogg(close_sfx, RAW_DIR / "ui_close.ogg")

    # 4. ui_warn.ogg (250 ms, soft calm double chime)
    n = int(SR * 0.250)
    t = np.arange(n) / SR
    tone1 = np.exp(-t * 20.0) * np.sin(2 * np.pi * 523.25 * t) * np.minimum(1.0, t / 0.006)
    t2 = np.maximum(0.0, t - 0.105)
    tone2 = np.where(t >= 0.105, np.exp(-t2 * 18.0) * np.sin(2 * np.pi * 440.0 * t2) * np.minimum(1.0, t2 / 0.006), 0.0)
    warn_sfx = (tone1 * 0.65 + tone2 * 0.85) * 0.24
    _write_ogg(warn_sfx, RAW_DIR / "ui_warn.ogg")


if __name__ == "__main__":
    build_blue_noise()
    build_audio_cues()
    print("Built blue-noise texture & 4 Ogg Vorbis UI cues cleanly.")
