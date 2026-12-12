"""Phase 12 Multi-GPU Hardware Encoder Probing (NVENC / AMD AMF / Intel QSV / x264)."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

import av

# Ranked low-latency candidates for HEVC and H.264
CANDIDATE_ENCODERS: tuple[tuple[str, str, str], ...] = (
    ("hevc_nvenc", "hevc", "NVIDIA NVENC"),
    ("h264_nvenc", "h264", "NVIDIA NVENC"),
    ("hevc_amf", "hevc", "AMD AMF"),
    ("h264_amf", "h264", "AMD AMF"),
    ("hevc_qsv", "hevc", "Intel QSV"),
    ("h264_qsv", "h264", "Intel QSV"),
    ("libx264", "h264", "CPU x264"),
)


@dataclass(slots=True)
class EncoderProbeResult:
    name: str
    family: str
    vendor: str
    listed: bool
    usable: bool
    detail: str = ""


def _test_encoder_usable(codec_name: str, width: int = 640, height: int = 360) -> tuple[bool, str]:
    try:
        ctx = av.CodecContext.create(codec_name, "w")
        ctx.width = width
        ctx.height = height
        ctx.pix_fmt = "nv12" if ("nvenc" in codec_name or "qsv" in codec_name or "amf" in codec_name) else "yuv420p"
        ctx.time_base = Fraction(1, 60)
        ctx.framerate = Fraction(60, 1)
        ctx.bit_rate = 4_000_000
        if codec_name.endswith("_nvenc"):
            ctx.options = {"preset": "p1", "tune": "ull", "zerolatency": "1"}
        elif codec_name == "libx264":
            ctx.options = {"preset": "ultrafast", "tune": "zerolatency"}
        ctx.open(strict=False)
        if hasattr(ctx, "close"):
            ctx.close()
        return True, "ok"
    except Exception as exc:
        return False, str(exc)[:120]


def probe_encoders(active_verify: bool = False) -> list[EncoderProbeResult]:
    """Return available and optionally hardware-verified video encoders ranked by speed."""
    avail = set(getattr(av, "codecs_available", set()) or set())
    results: list[EncoderProbeResult] = []
    for name, family, vendor in CANDIDATE_ENCODERS:
        listed = name in avail
        if not listed:
            results.append(EncoderProbeResult(name=name, family=family, vendor=vendor, listed=False, usable=False, detail="not built in FFmpeg"))
            continue
        if active_verify:
            ok, detail = _test_encoder_usable(name)
            results.append(EncoderProbeResult(name=name, family=family, vendor=vendor, listed=True, usable=ok, detail=detail))
        else:
            results.append(EncoderProbeResult(name=name, family=family, vendor=vendor, listed=True, usable=True, detail="listed"))
    return results


def select_best_encoder(preferred_codec: str = "hevc", active_verify: bool = True) -> str:
    """Pick the best usable encoder matching `preferred_codec` (`hevc` or `h264`), else fallback."""
    pref = "hevc" if str(preferred_codec).lower().startswith("hevc") else "h264"
    probed = probe_encoders(active_verify=active_verify)
    for item in probed:
        if item.usable and item.family == pref:
            return item.name
    for item in probed:
        if item.usable:
            return item.name
    return "libx264"
