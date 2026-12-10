"""End-to-end GPU renderer + NVENC pipeline verification test."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nvenc_encoder import NvencZeroLatencyEncoder  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402


def test_gpu_stereo_render_and_nvenc_roundtrip() -> None:
    renderer = StereoTestRenderer(width=2560, height=1280, fov_y_deg=110.0)
    encoder = NvencZeroLatencyEncoder(width=2560, height=1280, fps=60, bitrate_mbps=30.0, codec="hevc", preset="p1")
    decoder = av.CodecContext.create("hevc", "r")
    try:
        assert "NVIDIA" in renderer.gl_renderer.upper()

        t0 = time.perf_counter()
        encoded_frames: list[tuple[bytes, bool]] = []
        for i in range(5):
            renderer.show_grid = (i == 4)
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, encoder.y_staging, encoder.uv_staging)
            payload, is_key = encoder.encode_staging(force_idr=(i == 0))
            assert len(payload) > 0, f"Zero-delay encoder dropped frame {i}"
            encoded_frames.append((payload, is_key))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert encoded_frames[0][1] is True

        # Decode frame 0 and confirm top half (sky) is darker/different from bottom half (grid floor)
        # and left/right eyes are both rendered with parallax difference.
        pkts = [av.Packet(encoded_frames[0][0])]
        decoded = []
        for pkt in pkts:
            decoded.extend(decoder.decode(pkt))
        assert len(decoded) == 1
        img = decoded[0].to_ndarray(format="rgb24")
        assert img.shape == (1280, 2560, 3)

        top_mean = float(np.mean(img[:200, :, :]))
        mid_mean = float(np.mean(img[420:860, :, :]))
        bot_mean = float(np.mean(img[1000:, :, :]))
        left_eye = img[:, :1280, :]
        right_eye = img[:, 1280:, :]
        eye_diff = float(np.mean(np.abs(left_eye.astype(np.int16) - right_eye.astype(np.int16))))

        assert bot_mean > top_mean, f"Expected floor at bottom > sky at top, got top={top_mean:.1f}, bot={bot_mean:.1f}"
        assert mid_mean > top_mean, "Expected hero 3D cubes in center band"
        assert eye_diff > 0.5, f"Expected stereo IPD parallax between left/right eye, got {eye_diff:.3f}"
        print(f"\n[bench] 5 frames 2560x1280 render+NV12+hevc_nvenc={elapsed_ms:.1f}ms ({elapsed_ms/5:.2f}ms/frame), eye_diff={eye_diff:.2f}")
    finally:
        encoder.close()
        renderer.close()
