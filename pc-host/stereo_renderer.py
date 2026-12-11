"""RTX 4060 ModernGL 2-eye side-by-side stereo 3D renderer with GPU NV12 conversion."""

from __future__ import annotations

import math
import os

# Request discrete NVIDIA GPU on Windows Optimus hybrid laptops before GL context creation.
os.environ.setdefault("SHIM_MCCOMPAT", "0x800000001")

import moderngl  # noqa: E402
import numpy as np  # noqa: E402

from protocol import quat_to_rot_mat3, quat_to_view_mat4  # noqa: E402

SCENE_VERT = """
#version 330 core
in vec3 in_pos;
in vec3 in_normal;
uniform mat4 u_mvp;
uniform mat4 u_model;
out vec3 v_world_pos;
out vec3 v_world_normal;
void main() {
    vec4 wp = u_model * vec4(in_pos, 1.0);
    v_world_pos = wp.xyz;
    v_world_normal = mat3(u_model) * in_normal;
    gl_Position = u_mvp * vec4(in_pos, 1.0);
}
"""

SCENE_FRAG = """
#version 330 core
in vec3 v_world_pos;
in vec3 v_world_normal;
uniform vec3 u_color;
uniform int u_is_floor;
uniform float u_floor_brightness;
out vec4 frag_color;

void main() {
    if (u_is_floor == 1) {
        vec2 coord = v_world_pos.xz;
        vec2 grid = abs(fract(coord - 0.5) - 0.5) / max(fwidth(coord), vec2(0.001));
        float line = min(grid.x, grid.y);
        float minor_line = 1.0 - clamp(line, 0.0, 1.0);

        vec2 major_coord = coord * 0.2;
        vec2 mgrid = abs(fract(major_coord - 0.5) - 0.5) / max(fwidth(major_coord), vec2(0.001));
        float major_line = 1.0 - clamp(min(mgrid.x, mgrid.y), 0.0, 1.0);

        float dist = length(v_world_pos.xz);
        float fade = exp(-dist * 0.045);

        vec3 base = vec3(0.03, 0.04, 0.065);
        vec3 col = base + vec3(0.08, 0.26, 0.42) * minor_line * 0.55 + vec3(0.18, 0.72, 0.95) * major_line * 0.85;
        // Highlight cardinal X (red) and Z (green/blue) axes on the floor
        if (abs(v_world_pos.z) < 0.04 && dist < 24.0) col = mix(col, vec3(0.95, 0.25, 0.25), 0.8);
        if (abs(v_world_pos.x) < 0.04 && dist < 24.0) col = mix(col, vec3(0.25, 0.90, 0.45), 0.8);
        col *= fade * u_floor_brightness;
        frag_color = vec4(col, 1.0);
        return;
    }

    vec3 n = normalize(v_world_normal);
    vec3 light_dir = normalize(vec3(0.45, 0.85, 0.35));
    float diff = max(dot(n, light_dir), 0.0);
    float rim = pow(1.0 - max(dot(n, vec3(0.0, 1.0, 0.0)), 0.0), 2.0) * 0.15;
    vec3 lit = u_color * (0.28 + 0.72 * diff) + vec3(0.15, 0.22, 0.32) * rim;
    frag_color = vec4(lit, 1.0);
}
"""

NV12_VERT = """
#version 330 core
const vec2 POS[3] = vec2[](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 v_uv;
void main() {
    vec2 p = POS[gl_VertexID];
    // Flip Y here so OpenGL FBO readback returns top-to-bottom rows for NVENC.
    v_uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5);
    gl_Position = vec4(p, 0.0, 1.0);
}
"""

Y_FRAG = """
#version 330 core
uniform sampler2D u_tex;
in vec2 v_uv;
out float out_y;
void main() {
    vec3 rgb = texture(u_tex, v_uv).rgb;
    out_y = 0.062745 + dot(rgb, vec3(0.182586, 0.614231, 0.062007));
}
"""

UV_FRAG = """
#version 330 core
uniform sampler2D u_tex;
in vec2 v_uv;
out vec2 out_uv;
void main() {
    vec3 rgb = texture(u_tex, v_uv).rgb;
    float u = 0.501961 + dot(rgb, vec3(-0.100644, -0.338572, 0.439216));
    float v = 0.501961 + dot(rgb, vec3(0.439216, -0.398942, -0.040274));
    out_uv = vec2(u, v);
}
"""

SUB_VERT = """
#version 330 core
const vec2 POS[4] = vec2[](
    vec2(-0.56, -0.74),
    vec2( 0.56, -0.74),
    vec2(-0.56, -0.46),
    vec2( 0.56, -0.46)
);
const vec2 UVS[4] = vec2[](
    vec2(0.0, 1.0),
    vec2(1.0, 1.0),
    vec2(0.0, 0.0),
    vec2(1.0, 0.0)
);
uniform int u_eye_index;
out vec2 v_uv;
void main() {
    float conv = (u_eye_index == 0) ? 0.012 : -0.012;
    vec2 p = POS[gl_VertexID];
    v_uv = UVS[gl_VertexID];
    gl_Position = vec4(p.x + conv, p.y, 0.0, 1.0);
}
"""

SUB_FRAG = """
#version 330 core
uniform sampler2D u_sub_tex;
in vec2 v_uv;
out vec4 frag_color;
void main() {
    vec4 sub = texture(u_sub_tex, v_uv);
    if (sub.a < 0.01) discard;
    frag_color = sub;
}
"""

OVERLAY_FRAG = """
#version 330 core
uniform sampler2D u_peek_tex;
uniform int u_peek_active;
uniform int u_eye_index;
uniform float u_boundary_warn;
in vec2 v_ndc;
out vec4 frag_color;

void main() {
    vec3 col = vec3(0.0);
    float alpha = 0.0;

    if (u_peek_active == 1) {
        float conv = (u_eye_index == 0) ? 0.016 : -0.016;
        float hw = 0.56;
        float hh = 0.45;
        vec2 dx = vec2(abs(v_ndc.x - conv), abs(v_ndc.y));
        if (dx.x <= hw && dx.y <= hh) {
            float border = max(step(hw - 0.014, dx.x), step(hh - 0.014, dx.y));
            vec2 puv = vec2((v_ndc.x - conv) / (2.0 * hw) + 0.5, 0.5 - v_ndc.y / (2.0 * hh));
            col = mix(texture(u_peek_tex, puv).rgb, vec3(0.22, 0.90, 1.0), border);
            alpha = 0.94;
        } else {
            col = vec3(0.0);
            alpha = 0.58;
        }
    }

    if (u_boundary_warn > 0.01) {
        float edge = smoothstep(0.55, 1.04, length(v_ndc));
        float b_alpha = edge * 0.48 * u_boundary_warn;
        col = mix(col, vec3(1.0, 0.36, 0.08), clamp(b_alpha / max(0.001, alpha + b_alpha), 0.0, 1.0));
        alpha = max(alpha, b_alpha);
    }

    if (alpha < 0.005) discard;
    frag_color = vec4(col, alpha);
}
"""

GRID_VERT = """
#version 330 core
const vec2 POS[3] = vec2[](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 v_ndc;
void main() {
    v_ndc = POS[gl_VertexID];
    gl_Position = vec4(POS[gl_VertexID], 0.0, 1.0);
}
"""

GRID_FRAG = """
#version 330 core
uniform float u_aspect;
uniform int u_eye_index;
in vec2 v_ndc;
out vec4 frag_color;

void main() {
    // Eye-space calibration grid (straight lines, concentric circles, central crosshair)
    vec2 m = vec2(v_ndc.x * u_aspect, v_ndc.y);
    float gx = abs(fract(m.x * 4.0 + 0.5) - 0.5) / max(fwidth(m.x * 4.0), 0.001);
    float gy = abs(fract(m.y * 4.0 + 0.5) - 0.5) / max(fwidth(m.y * 4.0), 0.001);
    float grid_line = 1.0 - clamp(min(gx, gy), 0.0, 1.0);

    float r = length(m);
    float c1 = 1.0 - clamp(abs(r - 0.45) / max(fwidth(r), 0.002), 0.0, 1.0);
    float c2 = 1.0 - clamp(abs(r - 0.78) / max(fwidth(r), 0.002), 0.0, 1.0);

    // Center crosshair
    float cross_h = step(abs(m.y), 0.006) * step(abs(m.x), 0.07);
    float cross_v = step(abs(m.x), 0.006) * step(abs(m.y), 0.07);
    float cross = max(cross_h, cross_v);

    // Eye-specific dot inside center ring to verify convergence (Left=Cyan, Right=Amber)
    float dot_mask = 1.0 - smoothstep(0.015, 0.022, length(m));
    vec3 dot_col = (u_eye_index == 0) ? vec3(0.15, 0.95, 1.0) : vec3(1.0, 0.65, 0.15);

    vec3 col = vec3(0.92, 0.96, 1.0) * max(grid_line * 0.75, max(c1, c2) * 0.9);
    col = mix(col, vec3(1.0), cross);
    col = mix(col, dot_col, dot_mask);
    float alpha = clamp(max(max(grid_line * 0.75, max(c1, c2)), max(cross, dot_mask)), 0.0, 1.0);
    if (alpha < 0.02) discard;
    frag_color = vec4(col, alpha);
}
"""

COMMON_SAMPLE_GLSL = """
uniform sampler2D u_src_tex;
uniform sampler2D u_y_tex;
uniform sampler2D u_u_tex;
uniform sampler2D u_v_tex;
uniform int u_tex_mode;  // 0 = BGRA texture, 1 = YUV420p planar textures

vec3 sample_media_rgb(vec2 uv) {
    if (u_tex_mode == 1) {
        float y = texture(u_y_tex, uv).r;
        float u = texture(u_u_tex, uv).r - 0.5;
        float v = texture(u_v_tex, uv).r - 0.5;
        float yy = (y - 0.062745) * 1.164384;
        return clamp(vec3(
            yy + 1.792741 * v,
            yy - 0.213249 * u - 0.532909 * v,
            yy + 2.112402 * u
        ), 0.0, 1.0);
    }
    return texture(u_src_tex, uv).rgb;
}
"""

CINEMA_VERT = """
#version 330 core
in vec2 in_uv;  // [-0.5 .. +0.5] across curved cinema panel
uniform mat4 u_vp;
uniform float u_arc_rad;
uniform float u_radius;
uniform float u_height_m;
uniform float u_center_y;
out vec2 v_tex_uv;

void main() {
    float theta = in_uv.x * u_arc_rad;
    vec3 wp = vec3(
        u_radius * sin(theta),
        u_center_y + in_uv.y * u_height_m,
        -u_radius * cos(theta)
    );
    v_tex_uv = vec2(in_uv.x + 0.5, 0.5 - in_uv.y);
    gl_Position = u_vp * vec4(wp, 1.0);
}
"""

CINEMA_FRAG = "#version 330 core\n" + COMMON_SAMPLE_GLSL + """
uniform sampler2D u_sub_tex;
uniform int u_eye_index;
uniform int u_stereo_mode;  // 0 = flat, 1 = sbs, 2 = ou
uniform vec2 u_gaze_uv;
uniform float u_gaze_active;
uniform float u_sharpen;
uniform int u_sub_active;
in vec2 v_tex_uv;
out vec4 frag_color;

void main() {
    vec2 uv = v_tex_uv;
    if (u_stereo_mode == 1) {
        uv.x = (float(u_eye_index) + uv.x) * 0.5;
    } else if (u_stereo_mode == 2) {
        uv.y = (float(u_eye_index) + uv.y) * 0.5;
    }
    vec3 rgb = sample_media_rgb(uv);
    if (u_sharpen > 0.01) {
        vec2 ts = (u_tex_mode == 1) ? vec2(textureSize(u_y_tex, 0)) : vec2(textureSize(u_src_tex, 0));
        vec2 step_uv = 1.0 / max(ts, vec2(320.0, 180.0));
        vec3 n = sample_media_rgb(uv + vec2(0.0, step_uv.y));
        vec3 s = sample_media_rgb(uv - vec2(0.0, step_uv.y));
        vec3 e = sample_media_rgb(uv + vec2(step_uv.x, 0.0));
        vec3 w = sample_media_rgb(uv - vec2(step_uv.x, 0.0));
        vec3 mn = min(rgb, min(min(n, s), min(e, w)));
        vec3 mx = max(rgb, max(max(n, s), max(e, w)));
        vec3 amp = clamp(min(mn, 1.0 - mx) / max(mx, vec3(0.0001)), 0.0, 1.0);
        float wt = -u_sharpen * 0.14 * sqrt((amp.r + amp.g * 2.0 + amp.b) * 0.25);
        rgb = clamp((rgb + wt * (n + s + e + w)) / (1.0 + 4.0 * wt), 0.0, 1.0);
    }
    // Crisp 1% bezel edge vignette cleanly frames curved desktop/movie edge against dark room
    float edge = min(min(v_tex_uv.x, 1.0 - v_tex_uv.x), min(v_tex_uv.y, 1.0 - v_tex_uv.y));
    float bezel = smoothstep(0.0, 0.004, edge);
    rgb = mix(vec3(0.06, 0.08, 0.12), rgb, bezel);

    if (u_sub_active == 1 && v_tex_uv.x >= 0.08 && v_tex_uv.x <= 0.92 && v_tex_uv.y >= 0.77 && v_tex_uv.y <= 0.97) {
        vec2 suv = vec2((v_tex_uv.x - 0.08) / 0.84, (v_tex_uv.y - 0.77) / 0.20);
        vec4 sub = texture(u_sub_tex, suv);
        rgb = mix(rgb, sub.rgb, sub.a);
    }

    if (u_gaze_active > 0.01) {
        vec2 d = (v_tex_uv - u_gaze_uv) * vec2(1.777, 1.0);
        float dist = length(d);
        float ring = smoothstep(0.012, 0.009, dist) * smoothstep(0.005, 0.007, dist);
        float dot_c = smoothstep(0.0045, 0.002, dist);
        float ga = clamp(u_gaze_active, 0.0, 1.0);
        rgb = mix(rgb, vec3(0.15, 0.92, 1.0), ring * 0.9 * ga);
        rgb = mix(rgb, vec3(1.0), dot_c * 0.95 * ga);
    }
    frag_color = vec4(rgb, 1.0);
}
"""

SPHERE_VERT = """
#version 330 core
const vec2 POS[3] = vec2[](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 v_ndc;
void main() {
    v_ndc = POS[gl_VertexID];
    gl_Position = vec4(v_ndc, 0.0, 1.0);
}
"""

SPHERE_FRAG = "#version 330 core\n" + COMMON_SAMPLE_GLSL + """
uniform mat3 u_head_rot;
uniform vec2 u_tan_half;
uniform int u_eye_index;
uniform int u_proj_mode;  // 0 = vr180 (sbs hemi), 1 = vr360 (mono), 2 = vr360_tb, 3 = sbs_immersive
in vec2 v_ndc;
out vec4 frag_color;

const float PI = 3.14159265359;

void main() {
    if (u_proj_mode == 3) {
        vec2 uv = vec2((float(u_eye_index) + (v_ndc.x * 0.5 + 0.5)) * 0.5, 0.5 - v_ndc.y * 0.5);
        frag_color = vec4(sample_media_rgb(uv), 1.0);
        return;
    }

    vec3 local_dir = normalize(vec3(v_ndc.x * u_tan_half.x, v_ndc.y * u_tan_half.y, -1.0));
    vec3 dir = normalize(u_head_rot * local_dir);
    float lon = atan(dir.x, -dir.z);
    float lat = asin(clamp(dir.y, -1.0, 1.0));

    if (u_proj_mode == 0) {
        if (abs(lon) > PI * 0.5) {
            frag_color = vec4(0.012, 0.016, 0.028, 1.0);
            return;
        }
        float u_eye = lon / PI + 0.5;
        vec2 uv = vec2((float(u_eye_index) + u_eye) * 0.5, 0.5 - lat / PI);
        frag_color = vec4(sample_media_rgb(uv), 1.0);
        return;
    }

    float u = lon / (2.0 * PI) + 0.5;
    float v_eye = 0.5 - lat / PI;
    if (u_proj_mode == 2) {
        v_eye = (float(u_eye_index) + v_eye) * 0.5;
    }
    frag_color = vec4(sample_media_rgb(vec2(u, v_eye)), 1.0);
}
"""

MTP_FRAG = """
#version 330 core
uniform mat3 u_head_rot;
uniform vec2 u_tan_half;
uniform float u_time_s;
uniform int u_frame_parity;
in vec2 v_ndc;
out vec4 frag_color;

void main() {
    // High-contrast world-locked vernier bar (rotation MTP) + moving sweep bar (60Hz vs 120Hz blur)
    vec3 local_dir = normalize(vec3(v_ndc.x * u_tan_half.x, v_ndc.y * u_tan_half.y, -1.0));
    vec3 dir = normalize(u_head_rot * local_dir);
    float yaw_deg = degrees(atan(dir.x, -dir.z));
    float pitch_deg = degrees(asin(clamp(dir.y, -1.0, 1.0)));

    vec3 col = vec3(0.0);
    // Crisp stationary world-locked white vertical bar at yaw=0° (+ 15° flanking ticks)
    if (abs(yaw_deg) < 1.2 && abs(pitch_deg) < 28.0) {
        col = vec3(1.0);
    } else if (abs(abs(yaw_deg) - 15.0) < 0.5 && abs(pitch_deg) < 16.0) {
        col = vec3(0.25, 0.85, 1.0);
    }

    // Smooth horizontal sweep bar across lower field to film persistence blur at 60Hz vs 120Hz
    float sweep_x = sin(u_time_s * 3.14159) * 0.65;
    if (v_ndc.y < -0.25 && v_ndc.y > -0.60 && abs(v_ndc.x - sweep_x) < 0.025) {
        col = vec3(1.0, 0.92, 0.2);
    }

    // Alternating upper corner PC frame parity marker for 240fps camera frame-counting
    if (v_ndc.y > 0.72 && abs(v_ndc.x) > 0.72) {
        col = (u_frame_parity == 0) ? vec3(0.0, 1.0, 0.35) : vec3(1.0, 0.15, 0.75);
    }
    frag_color = vec4(col, 1.0);
}
"""


def _perspective_mat4(fov_y_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_y_deg) * 0.5)
    nf = 1.0 / (near - far)
    # Column-major 4x4 stored as shape (4, 4) Fortran-order / transposed for @
    return np.array(
        [
            [f / aspect, 0.0, 0.0, 0.0],
            [0.0, f, 0.0, 0.0],
            [0.0, 0.0, (far + near) * nf, 2.0 * far * near * nf],
            [0.0, 0.0, -1.0, 0.0],
        ],
        dtype=np.float32,
    )


def _model_mat4(
    tx: float,
    ty: float,
    tz: float,
    sx: float,
    sy: float,
    sz: float,
    rot_y: float = 0.0,
    rot_x: float = 0.0,
) -> np.ndarray:
    cy, sy_r = math.cos(rot_y), math.sin(rot_y)
    cx, sx_r = math.cos(rot_x), math.sin(rot_x)
    # R = Ry * Rx
    r00, r01, r02 = cy, sy_r * sx_r, sy_r * cx
    r10, r11, r12 = 0.0, cx, -sx_r
    r20, r21, r22 = -sy_r, cy * sx_r, cy * cx
    return np.array(
        [
            [r00 * sx, r01 * sy, r02 * sz, tx],
            [r10 * sx, r11 * sy, r12 * sz, ty],
            [r20 * sx, r21 * sy, r22 * sz, tz],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float32,
    )


def _cube_mesh() -> np.ndarray:
    """Return 36 vertices x (x, y, z, nx, ny, nz) for a unit cube centered at origin."""
    faces = [
        # (normal, v0, v1, v2, v3)
        ((0, 0, 1), (-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5)),
        ((0, 0, -1), (0.5, -0.5, -0.5), (-0.5, -0.5, -0.5), (-0.5, 0.5, -0.5), (0.5, 0.5, -0.5)),
        ((1, 0, 0), (0.5, -0.5, 0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (0.5, 0.5, 0.5)),
        ((-1, 0, 0), (-0.5, -0.5, -0.5), (-0.5, -0.5, 0.5), (-0.5, 0.5, 0.5), (-0.5, 0.5, -0.5)),
        ((0, 1, 0), (-0.5, 0.5, 0.5), (0.5, 0.5, 0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5)),
        ((0, -1, 0), (-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, -0.5, 0.5), (-0.5, -0.5, 0.5)),
    ]
    verts: list[float] = []
    for n, a, b, c, d in faces:
        for v in (a, b, c, a, c, d):
            verts.extend((*v, *n))
    return np.array(verts, dtype=np.float32)


def _curved_panel_uv_mesh(segs: int = 48) -> np.ndarray:
    """Return triangle vertices in `(u, v)` in `[-0.5, 0.5]^2` for curved cinema strips."""
    verts: list[float] = []
    for i in range(segs):
        u0 = -0.5 + i / float(segs)
        u1 = -0.5 + (i + 1) / float(segs)
        for u, v in (
            (u0, -0.5), (u1, -0.5), (u1, 0.5),
            (u0, -0.5), (u1, 0.5), (u0, 0.5),
        ):
            verts.extend((u, v))
    return np.array(verts, dtype=np.float32)


def _floor_mesh() -> np.ndarray:
    s = 40.0
    pts = [(-s, 0.0, -s), (-s, 0.0, s), (s, 0.0, s), (-s, 0.0, -s), (s, 0.0, s), (s, 0.0, -s)]
    verts: list[float] = []
    for x, y, z in pts:
        verts.extend((x, y, z, 0.0, 1.0, 0.0))
    return np.array(verts, dtype=np.float32)


class StereoTestRenderer:
    """Renders 2-eye SBS 3D VR test scene on GPU and outputs top-down NV12 planes."""

    def __init__(
        self,
        width: int = 2560,
        height: int = 1280,
        fov_y_deg: float = 110.0,
        ipd_m: float = 0.0655,
    ) -> None:
        if width % 4 != 0 or height % 2 != 0:
            raise ValueError("width must be divisible by 4 and height divisible by 2 for NV12")
        self.width = width
        self.height = height
        self.eye_w = width // 2
        self.ipd_m = ipd_m
        self.fov_y_deg = fov_y_deg
        self.show_grid = False
        self.content_mode = "scene"   # "scene", "cinema" (Mode A desktop / Mode B flat/SBS/OU), "sphere" (VR180/VR360/sbs_immersive)
        self.cinema_stereo = 0        # 0=flat, 1=sbs, 2=ou
        self.sphere_mode = 0          # 0=vr180, 1=vr360, 2=vr360_tb, 3=sbs_immersive
        self.screen_arc_deg = 95.0
        self.screen_distance_m = 2.2
        self.src_aspect = 16.0 / 9.0
        self.gaze_uv = (0.5, 0.5)
        self.gaze_active: float | bool = 0.0
        self.theater_mode = False
        self.pc_sharpen = 0.0
        self.sub_active = False
        self._sub_tex_w = 0
        self._sub_tex_h = 0
        self.peek_active = False
        self._peek_tex_w = 0
        self._peek_tex_h = 0
        self.boundary_warn = 0.0
        self._media_is_yuv = False
        self._media_tex_w = 0
        self._media_tex_h = 0
        self._media_swizzle = "BGRA"
        self._mtp_frame_id = 0
        self.proj = _perspective_mat4(fov_y_deg, self.eye_w / float(height), 0.1, 100.0)

        self.ctx = moderngl.create_standalone_context()
        self.gl_renderer = self.ctx.info.get("GL_RENDERER", "Unknown")

        # Main stereo color + depth FBO
        self.color_tex = self.ctx.texture((width, height), 4)
        self.color_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self.depth_rb = self.ctx.depth_renderbuffer((width, height))
        self.scene_fbo = self.ctx.framebuffer([self.color_tex], self.depth_rb)

        # NV12 GPU conversion targets (Y: WxH R8, UV: W/2 x H/2 RG8)
        self.y_tex = self.ctx.texture((width, height), 1)
        self.y_fbo = self.ctx.framebuffer([self.y_tex])
        self.uv_tex = self.ctx.texture((width // 2, height // 2), 2)
        self.uv_fbo = self.ctx.framebuffer([self.uv_tex])

        self.scene_prog = self.ctx.program(vertex_shader=SCENE_VERT, fragment_shader=SCENE_FRAG)
        self.y_prog = self.ctx.program(vertex_shader=NV12_VERT, fragment_shader=Y_FRAG)
        self.uv_prog = self.ctx.program(vertex_shader=NV12_VERT, fragment_shader=UV_FRAG)
        self.grid_prog = self.ctx.program(vertex_shader=GRID_VERT, fragment_shader=GRID_FRAG)
        self.cinema_prog = self.ctx.program(vertex_shader=CINEMA_VERT, fragment_shader=CINEMA_FRAG)
        self.sphere_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=SPHERE_FRAG)
        self.mtp_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=MTP_FRAG)
        self.sub_prog = self.ctx.program(vertex_shader=SUB_VERT, fragment_shader=SUB_FRAG)
        self.overlay_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=OVERLAY_FRAG)

        cube_vbo = self.ctx.buffer(_cube_mesh().tobytes())
        floor_vbo = self.ctx.buffer(_floor_mesh().tobytes())
        panel_vbo = self.ctx.buffer(_curved_panel_uv_mesh().tobytes())
        self.cube_vao = self.ctx.vertex_array(self.scene_prog, [(cube_vbo, "3f 3f", "in_pos", "in_normal")])
        self.floor_vao = self.ctx.vertex_array(self.scene_prog, [(floor_vbo, "3f 3f", "in_pos", "in_normal")])
        self.panel_vao = self.ctx.vertex_array(self.cinema_prog, [(panel_vbo, "2f", "in_uv")])
        self.quad_y_vao = self.ctx.vertex_array(self.y_prog, [])
        self.quad_uv_vao = self.ctx.vertex_array(self.uv_prog, [])
        self.quad_grid_vao = self.ctx.vertex_array(self.grid_prog, [])
        self.quad_sphere_vao = self.ctx.vertex_array(self.sphere_prog, [])
        self.quad_mtp_vao = self.ctx.vertex_array(self.mtp_prog, [])
        self.quad_sub_vao = self.ctx.vertex_array(self.sub_prog, [])
        self.quad_overlay_vao = self.ctx.vertex_array(self.overlay_prog, [])

        # Lazy-allocated external media/desktop/subtitle/peek GPU textures
        self.media_bgra_tex: moderngl.Texture | None = None
        self.media_y_tex: moderngl.Texture | None = None
        self.media_u_tex: moderngl.Texture | None = None
        self.media_v_tex: moderngl.Texture | None = None
        self.sub_rgba_tex: moderngl.Texture | None = None
        self.peek_rgb_tex: moderngl.Texture | None = None

        # Static room landmarks + cardinal beacons for obvious orientation cues
        self.pillars = []
        for i in range(8):
            ang = i * (2.0 * math.pi / 8.0)
            r = 5.5
            hue = (
                0.25 + 0.65 * (0.5 + 0.5 * math.sin(ang)),
                0.35 + 0.55 * (0.5 + 0.5 * math.cos(ang)),
                0.85 - 0.55 * (0.5 + 0.5 * math.sin(ang)),
            )
            self.pillars.append((math.sin(ang) * r, 1.5, -math.cos(ang) * r, 0.35, 3.0, 0.35, hue))

    def _draw_scene_for_eye(
        self,
        view_col_major: tuple[float, ...],
        t_sec: float,
    ) -> None:
        view = np.array(view_col_major, dtype=np.float32).reshape((4, 4)).T
        vp = self.proj @ view

        # Floor grid (dimmed in theater cinema mode, pure OLED black in Theater void)
        floor_model = np.eye(4, dtype=np.float32)
        self.scene_prog["u_is_floor"].value = 1
        self.scene_prog["u_floor_brightness"].value = (
            1.0 if self.content_mode == "scene" else (0.0 if self.theater_mode else 0.25)
        )
        self.scene_prog["u_model"].write(floor_model.T.tobytes())
        self.scene_prog["u_mvp"].write((vp @ floor_model).T.tobytes())
        self.floor_vao.render(moderngl.TRIANGLES)

        if self.content_mode == "cinema":
            self._bind_media_textures(self.cinema_prog)
            arc_rad = math.radians(self.screen_arc_deg)
            arc_w_m = max(0.5, arc_rad * self.screen_distance_m)
            aspect = self.src_aspect
            if self.cinema_stereo == 1 and aspect >= 2.3:
                aspect *= 0.5
            elif self.cinema_stereo == 2 and aspect <= 1.2:
                aspect *= 2.0
            height_m = arc_w_m / max(0.3, aspect)
            self.cinema_prog["u_vp"].write(vp.T.tobytes())
            self.cinema_prog["u_arc_rad"].value = arc_rad
            self.cinema_prog["u_radius"].value = self.screen_distance_m
            self.cinema_prog["u_height_m"].value = height_m
            self.cinema_prog["u_center_y"].value = 1.65
            self.cinema_prog["u_gaze_uv"].value = self.gaze_uv
            self.cinema_prog["u_gaze_active"].value = float(max(0.0, min(1.0, float(self.gaze_active))))
            self.cinema_prog["u_sharpen"].value = float(max(0.0, min(1.0, self.pc_sharpen)))
            if self.sub_active and self.sub_rgba_tex is not None:
                self.sub_rgba_tex.use(location=4)
                self.cinema_prog["u_sub_tex"].value = 4
                self.cinema_prog["u_sub_active"].value = 1
            else:
                self.cinema_prog["u_sub_active"].value = 0
            self.ctx.disable(moderngl.CULL_FACE)
            self.panel_vao.render(moderngl.TRIANGLES)
            self.ctx.enable(moderngl.CULL_FACE)
            return

        self.scene_prog["u_is_floor"].value = 0

        # Surrounding pillars
        for px, py, pz, sx, sy, sz, color in self.pillars:
            model = _model_mat4(px, py, pz, sx, sy, sz)
            self.scene_prog["u_color"].value = color
            self.scene_prog["u_model"].write(model.T.tobytes())
            self.scene_prog["u_mvp"].write((vp @ model).T.tobytes())
            self.cube_vao.render(moderngl.TRIANGLES)

        # Hero floating stereo cubes at 1.15m..2.8m forward (-Z), left/center/right
        hero_specs = [
            (0.0, 1.65, -1.15, 0.16, (1.0, 0.92, 0.25), 1.4, 0.9),   # Near stereo calibration cube (1.15m)
            (0.0, 1.65, -2.3, 0.55, (0.15, 0.85, 0.95), 1.0, 0.6),
            (-1.25, 1.85, -2.8, 0.42, (0.98, 0.42, 0.28), -1.3, 0.8),
            (1.25, 1.45, -2.8, 0.42, (0.45, 0.95, 0.38), 1.1, -0.7),
        ]
        for hx, hy, hz, hs, col, wy, wx in hero_specs:
            bob = 0.18 * math.sin(t_sec * 1.8 + hx)
            model = _model_mat4(hx, hy + bob, hz, hs, hs, hs, rot_y=t_sec * wy, rot_x=t_sec * wx)
            self.scene_prog["u_color"].value = col
            self.scene_prog["u_model"].write(model.T.tobytes())
            self.scene_prog["u_mvp"].write((vp @ model).T.tobytes())
            self.cube_vao.render(moderngl.TRIANGLES)

        # Forward N/E/S/W floating marker cubes at 8m
        beacons = [
            (0.0, 3.2, -8.5, (0.2, 0.95, 1.0)),   # North (-Z): Cyan
            (8.5, 3.2, 0.0, (1.0, 0.35, 0.35)),   # East (+X): Red
            (0.0, 3.2, 8.5, (1.0, 0.85, 0.2)),    # South (+Z): Gold
            (-8.5, 3.2, 0.0, (0.4, 1.0, 0.4)),    # West (-X): Green
        ]
        for bx, by, bz, col in beacons:
            model = _model_mat4(bx, by, bz, 0.9, 0.9, 0.9, rot_y=t_sec * 0.8, rot_x=0.4)
            self.scene_prog["u_color"].value = col
            self.scene_prog["u_model"].write(model.T.tobytes())
            self.scene_prog["u_mvp"].write((vp @ model).T.tobytes())
            self.cube_vao.render(moderngl.TRIANGLES)

    def set_fov_y(self, fov_y_deg: float) -> None:
        if abs(fov_y_deg - self.fov_y_deg) > 1e-3:
            self.fov_y_deg = fov_y_deg
            self.proj = _perspective_mat4(fov_y_deg, self.eye_w / float(self.height), 0.1, 100.0)

    def upload_bgra(self, width: int, height: int, bgra_bytes: bytes, pixel_format: str = "BGRA") -> None:
        """Upload top-down BGRA/RGBA image (desktop/cinema/SteamVR) with mipmaps for crisp VR text."""
        self._media_is_yuv = False
        self.src_aspect = width / float(max(1, height))
        if (
            self.media_bgra_tex is None
            or self._media_tex_w != width
            or self._media_tex_h != height
            or self._media_swizzle != pixel_format
        ):
            if self.media_bgra_tex is not None:
                self.media_bgra_tex.release()
            self.media_bgra_tex = self.ctx.texture((width, height), 4)
            self.media_bgra_tex.swizzle = pixel_format
            self.media_bgra_tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            max_aniso = float(getattr(self.ctx, "max_anisotropy", 1.0) or 1.0)
            if max_aniso > 1.0:
                self.media_bgra_tex.anisotropy = min(16.0, max_aniso)
            self.media_bgra_tex.repeat_x = False
            self.media_bgra_tex.repeat_y = False
            self._media_tex_w = width
            self._media_tex_h = height
            self._media_swizzle = pixel_format
        self.media_bgra_tex.write(bgra_bytes)
        self.media_bgra_tex.build_mipmaps()

    def upload_yuv420p(
        self,
        width: int,
        height: int,
        y_bytes: bytes,
        u_bytes: bytes,
        v_bytes: bytes,
    ) -> None:
        """Upload planar YUV420p frames directly to GPU without CPU RGB conversion."""
        self._media_is_yuv = True
        self.src_aspect = width / float(max(1, height))
        cw, ch = width // 2, height // 2
        if self.media_y_tex is None or self._media_tex_w != width or self._media_tex_h != height:
            for t in (self.media_y_tex, self.media_u_tex, self.media_v_tex):
                if t is not None:
                    t.release()
            self.media_y_tex = self.ctx.texture((width, height), 1)
            self.media_u_tex = self.ctx.texture((cw, ch), 1)
            self.media_v_tex = self.ctx.texture((cw, ch), 1)
            for t in (self.media_y_tex, self.media_u_tex, self.media_v_tex):
                t.filter = (moderngl.LINEAR, moderngl.LINEAR)
                t.repeat_x = False
                t.repeat_y = False
            self._media_tex_w = width
            self._media_tex_h = height
        assert self.media_y_tex is not None and self.media_u_tex is not None and self.media_v_tex is not None
        self.media_y_tex.write(y_bytes)
        self.media_u_tex.write(u_bytes)
        self.media_v_tex.write(v_bytes)

    def _bind_media_textures(self, prog: moderngl.Program) -> None:
        prog["u_tex_mode"].value = 1 if self._media_is_yuv else 0
        if self._media_is_yuv and self.media_y_tex is not None:
            self.media_y_tex.use(location=1)
            self.media_u_tex.use(location=2)
            self.media_v_tex.use(location=3)
            prog["u_y_tex"].value = 1
            prog["u_u_tex"].value = 2
            prog["u_v_tex"].value = 3
        elif self.media_bgra_tex is not None:
            self.media_bgra_tex.use(location=0)
            prog["u_src_tex"].value = 0

    def set_subtitle_rgba(self, width: int, height: int, rgba_bytes: bytes) -> None:
        """Upload or update the transparent RGBA subtitle bitmap overlay."""
        if not rgba_bytes:
            self.sub_active = False
            return
        if self.sub_rgba_tex is None or self._sub_tex_w != width or self._sub_tex_h != height:
            if self.sub_rgba_tex is not None:
                self.sub_rgba_tex.release()
            self.sub_rgba_tex = self.ctx.texture((width, height), 4)
            self.sub_rgba_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self.sub_rgba_tex.repeat_x = False
            self.sub_rgba_tex.repeat_y = False
            self._sub_tex_w = width
            self._sub_tex_h = height
        self.sub_rgba_tex.write(rgba_bytes)
        self.sub_active = True

    def clear_subtitle(self) -> None:
        self.sub_active = False

    def upload_peek_rgb(self, width: int, height: int, rgb_bytes: bytes) -> None:
        """Upload laptop webcam RGB24 passthrough frame cleanly."""
        if not rgb_bytes:
            self.peek_active = False
            return
        if self.peek_rgb_tex is None or self._peek_tex_w != width or self._peek_tex_h != height:
            if self.peek_rgb_tex is not None:
                self.peek_rgb_tex.release()
            self.peek_rgb_tex = self.ctx.texture((width, height), 3)
            self.peek_rgb_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self.peek_rgb_tex.repeat_x = False
            self.peek_rgb_tex.repeat_y = False
            self._peek_tex_w = width
            self._peek_tex_h = height
        self.peek_rgb_tex.write(rgb_bytes)
        self.peek_active = True

    def clear_peek(self) -> None:
        self.peek_active = False

    def _draw_safety_peek_for_eye(self, eye_index: int) -> None:
        show_peek = self.peek_active and self.peek_rgb_tex is not None
        if not show_peek and self.boundary_warn <= 0.01:
            return
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        if show_peek and self.peek_rgb_tex is not None:
            self.peek_rgb_tex.use(location=5)
            self.overlay_prog["u_peek_tex"].value = 5
            self.overlay_prog["u_peek_active"].value = 1
        else:
            self.overlay_prog["u_peek_active"].value = 0
        self.overlay_prog["u_boundary_warn"].value = float(max(0.0, min(1.0, self.boundary_warn)))
        self.overlay_prog["u_eye_index"].value = eye_index
        self.quad_overlay_vao.render(moderngl.TRIANGLES, vertices=3)
        self.ctx.disable(moderngl.BLEND)

    def _draw_sub_for_eye(self, eye_index: int) -> None:
        if not self.sub_active or self.sub_rgba_tex is None:
            return
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        self.sub_rgba_tex.use(location=4)
        self.sub_prog["u_sub_tex"].value = 4
        self.sub_prog["u_eye_index"].value = eye_index
        self.quad_sub_vao.render(moderngl.TRIANGLE_STRIP, vertices=4)
        self.ctx.disable(moderngl.BLEND)

    def _draw_sphere_for_eye(
        self,
        head_rot_col_major: tuple[float, ...],
        eye_index: int,
    ) -> None:
        self._bind_media_textures(self.sphere_prog)
        tan_y = math.tan(math.radians(self.fov_y_deg) * 0.5)
        tan_x = tan_y * (self.eye_w / float(self.height))
        self.sphere_prog["u_head_rot"].write(np.array(head_rot_col_major, dtype=np.float32).tobytes())
        self.sphere_prog["u_tan_half"].value = (tan_x, tan_y)
        self.sphere_prog["u_eye_index"].value = eye_index
        self.sphere_prog["u_proj_mode"].value = self.sphere_mode
        self.quad_sphere_vao.render(moderngl.TRIANGLES, vertices=3)

    def _draw_mtp_for_eye(
        self,
        head_rot_col_major: tuple[float, ...],
        t_sec: float,
    ) -> None:
        tan_y = math.tan(math.radians(self.fov_y_deg) * 0.5)
        tan_x = tan_y * (self.eye_w / float(self.height))
        self.mtp_prog["u_head_rot"].write(np.array(head_rot_col_major, dtype=np.float32).tobytes())
        self.mtp_prog["u_tan_half"].value = (tan_x, tan_y)
        self.mtp_prog["u_time_s"].value = float(t_sec)
        self.mtp_prog["u_frame_parity"].value = self._mtp_frame_id & 1
        self.quad_mtp_vao.render(moderngl.TRIANGLES, vertices=3)

    def _draw_grid_for_eye(self, eye_index: int) -> None:
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        self.grid_prog["u_aspect"].value = self.eye_w / float(self.height)
        self.grid_prog["u_eye_index"].value = eye_index
        self.quad_grid_vao.render(moderngl.TRIANGLES, vertices=3)
        self.ctx.disable(moderngl.BLEND)

    def render_nv12(
        self,
        quat: tuple[float, float, float, float],
        t_sec: float,
        y_out: bytearray | memoryview,
        uv_out: bytearray | memoryview,
        pos_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        """Render left + right eye SBS frame for `(quat, pos_xyz)` and write NV12 planes."""
        qw, qx, qy, qz = quat
        half_ipd = self.ipd_m * 0.5

        self.scene_fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        clear_col = (0.015, 0.02, 0.04, 1.0) if self.content_mode == "scene" else (0.008, 0.01, 0.018, 1.0)
        self.ctx.clear(*clear_col)

        if self.content_mode == "mtp":
            self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
            self._mtp_frame_id += 1
            head_rot = quat_to_rot_mat3(qw, qx, qy, qz)
            for eye_idx in (0, 1):
                self.ctx.viewport = (eye_idx * self.eye_w, 0, self.eye_w, self.height)
                self._draw_mtp_for_eye(head_rot, t_sec)
                if self.show_grid:
                    self._draw_grid_for_eye(eye_idx)
        elif self.content_mode == "sphere":
            self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
            head_rot = quat_to_rot_mat3(qw, qx, qy, qz)
            for eye_idx in (0, 1):
                self.ctx.viewport = (eye_idx * self.eye_w, 0, self.eye_w, self.height)
                self._draw_sphere_for_eye(head_rot, eye_idx)
                self._draw_sub_for_eye(eye_idx)
                self._draw_safety_peek_for_eye(eye_idx)
                if self.show_grid:
                    self._draw_grid_for_eye(eye_idx)
        else:
            self.ctx.enable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
            px, py, pz = pos_xyz
            # Left eye
            self.ctx.viewport = (0, 0, self.eye_w, self.height)
            if self.content_mode == "cinema":
                self.cinema_prog["u_eye_index"].value = 0
                self.cinema_prog["u_stereo_mode"].value = self.cinema_stereo
            self._draw_scene_for_eye(
                quat_to_view_mat4(qw, qx, qy, qz, eye_offset_x=-half_ipd, pos_x=px, pos_y=py, pos_z=pz),
                t_sec,
            )
            self.ctx.disable(moderngl.DEPTH_TEST)
            self._draw_safety_peek_for_eye(0)
            if self.show_grid:
                self._draw_grid_for_eye(0)
            self.ctx.enable(moderngl.DEPTH_TEST)

            # Right eye
            self.ctx.viewport = (self.eye_w, 0, self.eye_w, self.height)
            if self.content_mode == "cinema":
                self.cinema_prog["u_eye_index"].value = 1
                self.cinema_prog["u_stereo_mode"].value = self.cinema_stereo
            self._draw_scene_for_eye(
                quat_to_view_mat4(qw, qx, qy, qz, eye_offset_x=half_ipd, pos_x=px, pos_y=py, pos_z=pz),
                t_sec,
            )
            self.ctx.disable(moderngl.DEPTH_TEST)
            self._draw_safety_peek_for_eye(1)
            if self.show_grid:
                self._draw_grid_for_eye(1)
            self.ctx.enable(moderngl.DEPTH_TEST)

        # Convert RGBA -> NV12 (Y + interleaved UV) on GPU
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self.color_tex.use(location=0)

        self.y_fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        self.y_prog["u_tex"].value = 0
        self.quad_y_vao.render(moderngl.TRIANGLES, vertices=3)
        self.y_fbo.read_into(y_out, components=1, alignment=1)

        self.uv_fbo.use()
        self.ctx.viewport = (0, 0, self.width // 2, self.height // 2)
        self.uv_prog["u_tex"].value = 0
        self.quad_uv_vao.render(moderngl.TRIANGLES, vertices=3)
        self.uv_fbo.read_into(uv_out, components=2, alignment=1)

    def close(self) -> None:
        self.ctx.release()
