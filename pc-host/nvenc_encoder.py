"""Zero-delay NVENC hardware encoder wrapper using PyAV."""

from __future__ import annotations

from fractions import Fraction

import av
from av.video.frame import PictureType


class NvencZeroLatencyEncoder:
    """Encodes NV12 frames into raw Annex-B HEVC or H.264 NAL units with 0-frame delay."""

    def __init__(
        self,
        width: int = 3840,
        height: int = 1776,
        fps: int = 60,
        bitrate_mbps: float = 30.0,
        codec: str = "hevc",
        preset: str = "p1",
        gop_sec: float = 2.0,
        spatial_aq: bool = False,
        maximum_bitrate_mbps: float = 60.0,
    ) -> None:
        if codec not in ("hevc", "h264"):
            raise ValueError(f"Unsupported codec: {codec!r}")
        self.codec = codec
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate_mbps = float(bitrate_mbps)
        self.maximum_bitrate_mbps = float(maximum_bitrate_mbps)

        codec_name = "hevc_nvenc" if codec == "hevc" else "h264_nvenc"
        self.ctx = av.CodecContext.create(codec_name, "w")
        self.ctx.width = width
        self.ctx.height = height
        self.ctx.pix_fmt = "nv12"
        self.ctx.time_base = Fraction(1, fps)
        self.ctx.framerate = Fraction(fps, 1)
        self.ctx.bit_rate = int(bitrate_mbps * 1_000_000)
        self.ctx.max_b_frames = 0
        self.ctx.gop_size = max(15, int(fps * gop_sec))
        opts = {
            "preset": preset,
            "tune": "ull",
            "rc": "cbr",
            "zerolatency": "1",
            "delay": "0",
            "rc-lookahead": "0",
            "no-scenecut": "1",
            "aud": "1",
            "forced-idr": "1",
        }
        if spatial_aq:
            opts["spatial-aq"] = "1"
            opts["aq-strength"] = "8"
        self.ctx.options = opts
        try:
            self.ctx.open()
        except Exception:
            if spatial_aq:
                opts.pop("spatial-aq", None)
                opts.pop("aq-strength", None)
                self.ctx.options = opts
                self.ctx.open()
            else:
                raise

        self.frame = av.VideoFrame(width, height, "nv12")
        self._y_stride = self.frame.planes[0].line_size
        self._uv_stride = self.frame.planes[1].line_size
        self._pts = 0

        # Pre-allocate staging buffers when NV12 pitch is packed (normal case)
        self.y_staging = bytearray(width * height)
        self.uv_staging = bytearray(width * (height // 2))

    def encode_buffers(
        self,
        y_buf: bytearray | bytes | memoryview,
        uv_buf: bytearray | bytes | memoryview,
        force_idr: bool = False,
    ) -> tuple[bytes, bool]:
        """Copy NV12 `y_buf` and `uv_buf` into AVFrame and emit Annex-B frame bytes."""
        y_plane = memoryview(self.frame.planes[0])
        uv_plane = memoryview(self.frame.planes[1])

        if self._y_stride == self.width:
            y_plane[: len(y_buf)] = y_buf
        else:
            src_y = memoryview(y_buf)
            for row in range(self.height):
                s0 = row * self.width
                d0 = row * self._y_stride
                y_plane[d0 : d0 + self.width] = src_y[s0 : s0 + self.width]

        uv_h = self.height // 2
        if self._uv_stride == self.width:
            uv_plane[: len(uv_buf)] = uv_buf
        else:
            src_uv = memoryview(uv_buf)
            for row in range(uv_h):
                s0 = row * self.width
                d0 = row * self._uv_stride
                uv_plane[d0 : d0 + self.width] = src_uv[s0 : s0 + self.width]

        self.frame.pts = self._pts
        self._pts += 1
        self.frame.pict_type = PictureType.I if force_idr else PictureType.NONE

        packets = self.ctx.encode(self.frame)
        if not packets:
            return b"", False

        is_key = any(pkt.is_keyframe for pkt in packets)
        if len(packets) == 1:
            return bytes(packets[0]), is_key
        return b"".join(bytes(p) for p in packets), is_key

    def set_bitrate_mbps(self, bitrate_mbps: float) -> float:
        """Dynamically update NVENC target CBR bitrate without closing the codec context."""
        import math
        if not math.isfinite(float(bitrate_mbps)):
            raise ValueError("Bitrate must be finite")
        clamped = max(4.0, min(self.maximum_bitrate_mbps, float(bitrate_mbps)))
        self.bitrate_mbps = clamped
        self.ctx.bit_rate = int(clamped * 1_000_000)
        return clamped

    def encode_staging(self, force_idr: bool = False) -> tuple[bytes, bool]:
        """Copy `y_staging` and `uv_staging` into AVFrame and emit Annex-B frame bytes."""
        return self.encode_buffers(self.y_staging, self.uv_staging, force_idr=force_idr)

    def close(self) -> None:
        try:
            self.ctx.encode(None)
        except Exception:
            pass
