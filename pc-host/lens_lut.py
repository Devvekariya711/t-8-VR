"""Phase 12 Measured Lens Distortion LUT Mesh JSON generator, loader, and third-party lens presets."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

LENS_LUT_PATH = Path(__file__).resolve().with_name("lens_lut.json")


@dataclass(slots=True)
class LensPreset:
    id: str
    name: str
    screen_ipd_mm: float
    zoom: float
    k1: float
    k2: float
    ca_offset: float
    render_fov_deg: float
    view_fov_deg: float


LENS_PRESETS: dict[str, LensPreset] = {
    "jiodive_stock": LensPreset(
        id="jiodive_stock",
        name="JioDive Stock",
        screen_ipd_mm=71.5,
        zoom=0.87,
        k1=0.55,
        k2=-0.04,
        ca_offset=0.012,
        render_fov_deg=110.0,
        view_fov_deg=96.0,
    ),
    "aspheric_42mm": LensPreset(
        id="aspheric_42mm",
        name="42mm Aspheric",
        screen_ipd_mm=71.5,
        zoom=0.94,
        k1=0.34,
        k2=0.08,
        ca_offset=0.008,
        render_fov_deg=112.0,
        view_fov_deg=102.0,
    ),
}


def get_lens_preset(preset_id: str) -> LensPreset:
    key = str(preset_id or "jiodive_stock").strip().lower()
    if key not in LENS_PRESETS:
        raise ValueError(f"Unknown lens preset: {preset_id}")
    return LENS_PRESETS[key]


def build_distortion_lut_mesh(
    grid_n: int = 17,
    k1: float = 0.55,
    k2: float = -0.04,
    zoom: float = 0.87,
    eye_aspect: float = 1.15,
    asym_per_eye: bool = True,
) -> dict[str, Any]:
    """Generate a bilinear-ready normalized `(u, v)` -> `(src_u, src_v)` per-eye distortion mesh.

    Matches `VrGlRenderer.kt` radial warp formula so camera-measured overrides refine smoothly
    around the analytic Brown-Conrady model.
    """
    n = max(3, min(33, int(grid_n)))
    eyes: dict[str, list[list[float]]] = {}
    safe_zoom = max(0.4, float(zoom))
    safe_aspect = max(0.5, float(eye_aspect))

    for eye_name, sign in (("left", -1.0), ("right", 1.0)):
        pts: list[list[float]] = []
        # Optional slight nasal/temporal asymmetry tweak when calibrated empirically
        asym_x = 0.006 * sign if asym_per_eye else 0.0
        for j in range(n):
            v = j / float(n - 1)
            for i in range(n):
                u = i / float(n - 1)
                c_u = (u - 0.5) * 2.0
                c_v = (v - 0.5) * 2.0
                dx = (c_u / safe_zoom) * safe_aspect + asym_x
                dy = c_v / safe_zoom
                r2 = dx * dx + dy * dy
                warp = 1.0 + k1 * r2 + k2 * r2 * r2
                sx = (c_u / safe_zoom) * warp
                sy = (c_v / safe_zoom) * warp
                su = max(-0.25, min(1.25, sx * 0.5 + 0.5))
                sv = max(-0.25, min(1.25, sy * 0.5 + 0.5))
                pts.append([round(su, 5), round(sv, 5)])
        eyes[eye_name] = pts

    return {
        "version": 1,
        "gridN": n,
        "k1": float(k1),
        "k2": float(k2),
        "zoom": float(zoom),
        "eyeAspect": float(eye_aspect),
        "left": eyes["left"],
        "right": eyes["right"],
    }


def sample_lut_bilinear(
    mesh: dict[str, Any],
    eye: str,
    u: float,
    v: float,
) -> tuple[float, float]:
    """Evaluate bilinear distortion lookup `(u, v) in [0, 1]` for `"left"` or `"right"`."""
    n = int(mesh["gridN"])
    pts = mesh["left" if eye == "left" else "right"]
    fx = max(0.0, min(1.0, float(u))) * (n - 1)
    fy = max(0.0, min(1.0, float(v))) * (n - 1)
    x0 = min(n - 2, int(math.floor(fx)))
    y0 = min(n - 2, int(math.floor(fy)))
    tx = fx - x0
    ty = fy - y0

    p00 = pts[y0 * n + x0]
    p10 = pts[y0 * n + (x0 + 1)]
    p01 = pts[(y0 + 1) * n + x0]
    p11 = pts[(y0 + 1) * n + (x0 + 1)]

    top_u = p00[0] * (1.0 - tx) + p10[0] * tx
    top_v = p00[1] * (1.0 - tx) + p10[1] * tx
    bot_u = p01[0] * (1.0 - tx) + p11[0] * tx
    bot_v = p01[1] * (1.0 - tx) + p11[1] * tx
    return (
        top_u * (1.0 - ty) + bot_u * ty,
        top_v * (1.0 - ty) + bot_v * ty,
    )


def save_distortion_lut(mesh: dict[str, Any], path: Path = LENS_LUT_PATH) -> Path:
    path.write_text(json.dumps(mesh, indent=2), encoding="utf-8")
    return path


def load_distortion_lut(path: Path = LENS_LUT_PATH) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        n = int(data.get("gridN", 0))
        if n >= 3 and len(data.get("left", [])) == n * n and len(data.get("right", [])) == n * n:
            return data
    except Exception:
        return None
    return None


def export_lens_presets_json() -> list[dict[str, Any]]:
    return [asdict(p) for p in LENS_PRESETS.values()]
