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
uniform sampler2D u_ambient_tex;
uniform float u_ambient_strength;
uniform float u_screen_dist;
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

        if (u_ambient_strength > 0.001) {
            vec2 screen_xz = vec2(0.0, -u_screen_dist * 0.72);
            vec3 amb = max(texture(u_ambient_tex, vec2(0.5)).rgb - vec3(0.08), vec3(0.0)) * 1.15;
            float d_scr = length(v_world_pos.xz - screen_xz);
            float fwd_mask = smoothstep(0.6, -1.2, v_world_pos.z);
            float spill = exp(-d_scr * 0.24) * fwd_mask * u_ambient_strength;
            float bounce = (u_floor_brightness > 0.001) ? (0.28 + 0.14 * minor_line) : 0.13;
            col += amb * spill * bounce;
        }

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
uniform sampler2D u_depth_tex;
uniform int u_depth_active;
uniform float u_depth_scale;
uniform int u_eye_index;
out vec2 v_tex_uv;

void main() {
    float theta = in_uv.x * u_arc_rad;
    vec2 tex_uv = vec2(in_uv.x + 0.5, 0.5 - in_uv.y);
    float r_disp = u_radius;
    vec3 tangent_shift = vec3(0.0);
    if (u_depth_active == 1) {
        float depth = texture(u_depth_tex, tex_uv).r;
        r_disp = max(0.3, u_radius - depth * u_depth_scale);
        float eye_shift = (u_eye_index == 0 ? 1.0 : -1.0) * depth * 0.008;
        tangent_shift = vec3(eye_shift * cos(theta), 0.0, eye_shift * sin(theta));
    }
    vec3 wp = vec3(
        r_disp * sin(theta),
        u_center_y + in_uv.y * u_height_m,
        -r_disp * cos(theta)
    ) + tangent_shift;
    v_tex_uv = tex_uv;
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
uniform int u_cam_backdrop;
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
    if (u_cam_backdrop == 1) {
        rgb = max(rgb, vec3(0.035));
    }
    frag_color = vec4(rgb, 1.0);
}
"""

WINDOW_VERT = """
#version 330 core
in vec2 in_uv;  // [-0.5 .. +0.5] across panel
uniform mat4 u_vp;
uniform float u_arc_rad;
uniform float u_radius;
uniform float u_height_m;
uniform float u_center_y;
uniform float u_yaw;
uniform float u_pitch;
uniform int u_flat;
out vec2 v_panel_uv;
out vec2 v_tex_uv;

void main() {
    const float PAD = 0.045;
    vec2 p_uv = in_uv * (1.0 + 2.0 * PAD);
    float theta = p_uv.x * u_arc_rad;
    vec3 local_p = (u_flat == 1)
        ? vec3(u_radius * theta, p_uv.y * u_height_m, -u_radius)
        : vec3(u_radius * sin(theta), p_uv.y * u_height_m, -u_radius * cos(theta));
    float cp = cos(u_pitch);
    float sp = sin(u_pitch);
    vec3 pitched = vec3(local_p.x, local_p.y * cp - local_p.z * sp, local_p.y * sp + local_p.z * cp);
    float c = cos(u_yaw);
    float s = sin(u_yaw);
    vec3 wp = vec3(c * pitched.x - s * pitched.z, u_center_y + pitched.y, s * pitched.x + c * pitched.z);
    vec2 uv = vec2(p_uv.x + 0.5, 0.5 - p_uv.y);
    v_panel_uv = uv;
    v_tex_uv = uv;
    gl_Position = u_vp * vec4(wp, 1.0);
}
"""

WINDOW_FRAG = "#version 330 core\n" + COMMON_SAMPLE_GLSL + """
uniform vec2 u_gaze_uv;
uniform float u_gaze_active;
uniform float u_sharpen;
uniform vec4 u_atlas;
uniform int u_pass;
uniform int u_cam_backdrop;
in vec2 v_panel_uv;
in vec2 v_tex_uv;
out vec4 frag_color;

float sdRoundBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + r;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

void main() {
    vec2 p = v_panel_uv - 0.5;
    const float radius = 0.024;
    float d = sdRoundBox(p, vec2(0.5), radius);

    if (u_pass == 0) {
        vec2 sp = p - vec2(0.0, 0.010);
        float sd = sdRoundBox(sp, vec2(0.5), radius);
        float shadow = exp(-max(sd, 0.0) * 65.0) * 0.50;
        float quadEdge = max(abs(p.x) - 0.5, abs(p.y) - 0.5);
        shadow *= 1.0 - smoothstep(0.032, 0.045, quadEdge);
        if (shadow < 0.002) discard;
        frag_color = vec4(0.0, 0.0, 0.0, shadow);
        return;
    }

    float px = max(length(vec2(dFdx(d), dFdy(d))), 1e-4);
    float aa = px;
    if (d > aa) discard;

    vec2 ts = (u_tex_mode == 1) ? vec2(textureSize(u_y_tex, 0)) : vec2(textureSize(u_src_tex, 0));
    vec2 halfTexel = 0.5 / max(ts, vec2(1.0));
    vec2 lo = u_atlas.xy + halfTexel;
    vec2 hi = u_atlas.xy + u_atlas.zw - halfTexel;
    vec2 uv = clamp(u_atlas.xy + v_tex_uv * u_atlas.zw, lo, hi);

    vec3 rgb = sample_media_rgb(uv);
    if (u_sharpen > 0.01) {
        vec2 step_uv = 1.0 / max(ts, vec2(320.0, 180.0));
        vec3 n = sample_media_rgb(clamp(uv + vec2(0.0, step_uv.y), lo, hi));
        vec3 s = sample_media_rgb(clamp(uv - vec2(0.0, step_uv.y), lo, hi));
        vec3 e = sample_media_rgb(clamp(uv + vec2(step_uv.x, 0.0), lo, hi));
        vec3 w = sample_media_rgb(clamp(uv - vec2(step_uv.x, 0.0), lo, hi));
        vec3 mn = min(rgb, min(min(n, s), min(e, w)));
        vec3 mx = max(rgb, max(max(n, s), max(e, w)));
        vec3 amp = clamp(min(mn, 1.0 - mx) / max(mx, vec3(0.0001)), 0.0, 1.0);
        float wt = -u_sharpen * 0.14 * sqrt((amp.r + amp.g * 2.0 + amp.b) * 0.25);
        rgb = clamp((rgb + wt * (n + s + e + w)) / (1.0 + 4.0 * wt), 0.0, 1.0);
    }

    if (u_gaze_active > 0.01) {
        vec2 gd = (v_tex_uv - u_gaze_uv) * vec2(1.777, 1.0);
        float gdist = length(gd);
        float ring = smoothstep(0.012, 0.009, gdist) * smoothstep(0.005, 0.007, gdist);
        float dot_c = smoothstep(0.0045, 0.002, gdist);
        float ga = clamp(u_gaze_active, 0.0, 1.0);
        rgb = mix(rgb, vec3(0.15, 0.92, 1.0), ring * 0.9 * ga);
        rgb = mix(rgb, vec3(1.0), dot_c * 0.95 * ga);
    }

    float bezelWidth = 1.5 * px;
    float bezelMask = smoothstep(-bezelWidth - aa, -bezelWidth + aa * 0.5, d);
    float topLeft = clamp(0.5 - (p.x + p.y) * 0.7, 0.0, 1.0);
    vec3 bezelCol = mix(vec3(0.22, 0.27, 0.34), vec3(0.75, 0.85, 0.95), topLeft);
    if (u_gaze_active > 0.5) {
        bezelCol = vec3(0.36, 0.88, 1.0);
    }
    rgb = mix(rgb, bezelCol, bezelMask);

    if (u_cam_backdrop == 1) {
        rgb = max(rgb, vec3(0.035));
    }
    float edgeAlpha = 1.0 - smoothstep(-aa, aa, d);
    frag_color = vec4(rgb, edgeAlpha);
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

SKYBOX_VERT = """
#version 330 core
const vec2 POS[3] = vec2[](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 v_ndc;
void main() {
    v_ndc = POS[gl_VertexID];
    gl_Position = vec4(v_ndc, 0.0, 1.0);
}
"""

SKYBOX_FRAG = """
#version 330 core
uniform mat3 u_head_rot;
uniform vec2 u_tan_half;
uniform sampler2D u_skybox_tex;
uniform float u_sky_gain;
uniform sampler2D u_ambient_tex;
uniform float u_ambient_strength;
uniform float u_eff_immersion;
in vec2 v_ndc;
out vec4 frag_color;

const float PI = 3.14159265359;

void main() {
    vec3 local_dir = normalize(vec3(v_ndc.x * u_tan_half.x, v_ndc.y * u_tan_half.y, -1.0));
    vec3 dir = normalize(u_head_rot * local_dir);
    vec3 col = vec3(0.0);
    if (u_sky_gain > 0.001) {
        float lon = atan(dir.x, -dir.z);
        float lat = asin(clamp(dir.y, -1.0, 1.0));
        vec2 uv = vec2(lon / (2.0 * PI) + 0.5, 0.5 - lat / PI);
        col = texture(u_skybox_tex, uv).rgb * u_sky_gain;
    }
    if (u_ambient_strength > 0.001) {
        float fwd_dot = max(dot(dir, vec3(0.0, 0.0, -1.0)), 0.0);
        if (fwd_dot > 0.0) {
            vec3 amb = max(texture(u_ambient_tex, vec2(0.5)).rgb - vec3(0.08), vec3(0.0)) * 1.15;
            float cone = fwd_dot * fwd_dot * fwd_dot;
            col += amb * cone * (1.0 - u_eff_immersion * 0.75) * u_ambient_strength * 0.18;
        }
    }
    frag_color = vec4(col, 1.0);
}
"""

AMBIENT_SAMPLE_FRAG = "#version 330 core\n" + COMMON_SAMPLE_GLSL + """
uniform int u_stereo_mode;
uniform int u_is_windows;
uniform vec3 u_slot_mask;
in vec2 v_ndc;
out vec4 frag_color;

void main() {
    vec2 uv = v_ndc * 0.5 + 0.5;
    if (u_is_windows == 1) {
        vec3 acc = vec3(0.0);
        float cnt = 0.0;
        vec2 origins[3] = vec2[](vec2(0.0, 0.0), vec2(0.5, 0.0), vec2(0.0, 0.5));
        for (int i = 0; i < 3; ++i) {
            if (u_slot_mask[i] > 0.5) {
                vec2 q_uv = origins[i] + (0.06 + uv * 0.88) * 0.5;
                acc += sample_media_rgb(q_uv);
                cnt += 1.0;
            }
        }
        frag_color = vec4(cnt > 0.5 ? acc / cnt : vec3(0.0), 1.0);
        return;
    }
    vec2 suv = 0.04 + uv * 0.92;
    if (u_stereo_mode == 1) {
        suv.x *= 0.5;
    } else if (u_stereo_mode == 2) {
        suv.y *= 0.5;
    }
    frag_color = vec4(sample_media_rgb(suv), 1.0);
}
"""

AMBIENT_EMA_FRAG = """
#version 330 core
uniform sampler2D u_cur_amb;
uniform sampler2D u_prev_amb;
uniform float u_amb_alpha;
in vec2 v_ndc;
out vec4 frag_color;

void main() {
    vec3 acc = vec3(0.0);
    float wsum = 0.0;
    for (int iy = 0; iy < 8; ++iy) {
        for (int ix = 0; ix < 8; ++ix) {
            vec2 uv = (vec2(float(ix), float(iy)) + 0.5) / 8.0;
            float edge = max(abs(uv.x - 0.5), abs(uv.y - 0.5)) * 2.0;
            float w = 0.75 + 0.75 * edge;
            acc += texture(u_cur_amb, uv).rgb * w;
            wsum += w;
        }
    }
    vec3 cur = acc / max(wsum, 0.001);
    vec3 prev = texture(u_prev_amb, vec2(0.5)).rgb;
    frag_color = vec4(mix(prev, cur, u_amb_alpha), 1.0);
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


def _curved_panel_grid_mesh(segs_x: int = 32, segs_y: int = 18) -> np.ndarray:
    """Return subdivided grid triangle vertices in `(u, v)` in `[-0.5, 0.5]^2` for 2.5D depth displacement."""
    verts: list[float] = []
    for iy in range(segs_y):
        v0 = -0.5 + iy / float(segs_y)
        v1 = -0.5 + (iy + 1) / float(segs_y)
        for ix in range(segs_x):
            u0 = -0.5 + ix / float(segs_x)
            u1 = -0.5 + (ix + 1) / float(segs_x)
            for u, v in (
                (u0, v0), (u1, v0), (u1, v1),
                (u0, v0), (u1, v1), (u0, v1),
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


def sample_luma_01(y_buf: bytes | bytearray | memoryview | np.ndarray | None) -> float:
    """Compute strided average scene luminance in [0.0, 1.0] from TV-range [16..235] NV12 Y plane."""
    if y_buf is None:
        return 0.0
    if isinstance(y_buf, np.ndarray):
        flat = y_buf.ravel()
    else:
        flat = np.frombuffer(y_buf, dtype=np.uint8)
    if flat.size == 0:
        return 0.0
    avg_y = float(flat[::4099].mean())
    return max(0.0, min(1.0, (avg_y - 16.0) / 219.0))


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
        self.ultrawide_desktop = False
        self.src_aspect = 16.0 / 9.0
        self.gaze_uv = (0.5, 0.5)
        self.gaze_active: float | bool = 0.0
        self.theater_mode = False
        self.cam_backdrop = False
        self.environment = "studio"
        self.immersion = 0.0
        self.ambient_lighting = True
        self.ambient_intensity = 0.35
        self.depth_card_active = False
        self.depth_scale = 0.18
        self.menu_blur = False
        self.menu_anchor = (1., 0., 0., 0.)
        self.menu_rect: tuple[float, float, float, float] = (68.0, 42.0, -4.0, 3.2)
        self.window_slots = []
        self.window_sizes = (0, 0, 0, 0, 0, 0)
        self.window_hover = (-1, .5, .5)
        self._blur_resources = None
        self._blur_last = -1.
        self.pc_sharpen = 0.0
        self.sub_active = False
        self._sub_tex_w = 0
        self._sub_tex_h = 0
        self.peek_active = False
        self._peek_tex_w = 0
        self._peek_tex_h = 0
        self.boundary_warn = 0.0
        self._media_is_yuv = False
        self._media_bgra_w = 0
        self._media_bgra_h = 0
        self._media_yuv_w = 0
        self._media_yuv_h = 0
        self._media_swizzle = "BGRA"
        self._mtp_frame_id = 0
        self.proj = _perspective_mat4(fov_y_deg, self.eye_w / float(height), 0.1, 100.0)

        self.ctx = moderngl.create_standalone_context()
        self.gl_renderer = self.ctx.info.get("GL_RENDERER", "Unknown")
        self.max_tex_size = int(self.ctx.info.get("GL_MAX_TEXTURE_SIZE", 16384))

        # Permanent 1x1 black/zero fallback textures for unused dedicated texture units
        self._fallback_black_tex = self.ctx.texture((1, 1), 4, data=b"\x00\x00\x00\xff")
        self._fallback_black_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._fallback_black_tex.repeat_x = False
        self._fallback_black_tex.repeat_y = False
        self._fallback_depth_tex = self.ctx.texture((1, 1), 1, data=b"\x00")
        self._fallback_depth_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._fallback_depth_tex.repeat_x = False
        self._fallback_depth_tex.repeat_y = False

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

        # Theater dynamic ambient lighting GPU downsample + temporal EMA FBOs (zero readback)
        self._amb_8x8_tex = self.ctx.texture((8, 8), 4)
        self._amb_8x8_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._amb_8x8_tex.repeat_x = False
        self._amb_8x8_tex.repeat_y = False
        self._amb_8x8_fbo = self.ctx.framebuffer([self._amb_8x8_tex])
        self._amb_hist_a = self.ctx.texture((1, 1), 4, data=b"\x00\x00\x00\xff")
        self._amb_hist_b = self.ctx.texture((1, 1), 4, data=b"\x00\x00\x00\xff")
        for t in (self._amb_hist_a, self._amb_hist_b):
            t.filter = (moderngl.LINEAR, moderngl.LINEAR)
            t.repeat_x = False
            t.repeat_y = False
        self._amb_hist_texs = (self._amb_hist_a, self._amb_hist_b)
        self._amb_hist_fbos = (
            self.ctx.framebuffer([self._amb_hist_a]),
            self.ctx.framebuffer([self._amb_hist_b]),
        )
        self._amb_hist_idx = 0
        self._amb_last_t: float | None = None
        self._amb_has_history = False
        self._amb_active_strength = 0.0

        self.scene_prog = self.ctx.program(vertex_shader=SCENE_VERT, fragment_shader=SCENE_FRAG)
        self.y_prog = self.ctx.program(vertex_shader=NV12_VERT, fragment_shader=Y_FRAG)
        self.uv_prog = self.ctx.program(vertex_shader=NV12_VERT, fragment_shader=UV_FRAG)
        self.grid_prog = self.ctx.program(vertex_shader=GRID_VERT, fragment_shader=GRID_FRAG)
        self.cinema_prog = self.ctx.program(vertex_shader=CINEMA_VERT, fragment_shader=CINEMA_FRAG)
        self.window_prog = self.ctx.program(vertex_shader=WINDOW_VERT, fragment_shader=WINDOW_FRAG)
        self.sphere_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=SPHERE_FRAG)
        self.skybox_prog = self.ctx.program(vertex_shader=SKYBOX_VERT, fragment_shader=SKYBOX_FRAG)
        self.amb_sample_prog = self.ctx.program(vertex_shader=GRID_VERT, fragment_shader=AMBIENT_SAMPLE_FRAG)
        self.amb_ema_prog = self.ctx.program(vertex_shader=GRID_VERT, fragment_shader=AMBIENT_EMA_FRAG)
        self.mtp_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=MTP_FRAG)
        self.sub_prog = self.ctx.program(vertex_shader=SUB_VERT, fragment_shader=SUB_FRAG)
        self.overlay_prog = self.ctx.program(vertex_shader=SPHERE_VERT, fragment_shader=OVERLAY_FRAG)

        cube_vbo = self.ctx.buffer(_cube_mesh().tobytes())
        floor_vbo = self.ctx.buffer(_floor_mesh().tobytes())
        panel_vbo = self.ctx.buffer(_curved_panel_uv_mesh().tobytes())
        depth_panel_vbo = self.ctx.buffer(_curved_panel_grid_mesh(32, 18).tobytes())
        self.cube_vao = self.ctx.vertex_array(self.scene_prog, [(cube_vbo, "3f 3f", "in_pos", "in_normal")])
        self.floor_vao = self.ctx.vertex_array(self.scene_prog, [(floor_vbo, "3f 3f", "in_pos", "in_normal")])
        self.panel_vao = self.ctx.vertex_array(self.cinema_prog, [(panel_vbo, "2f", "in_uv")])
        self.depth_panel_vao = self.ctx.vertex_array(self.cinema_prog, [(depth_panel_vbo, "2f", "in_uv")])
        self.window_vao = self.ctx.vertex_array(self.window_prog, [(panel_vbo, "2f", "in_uv")])
        self.quad_y_vao = self.ctx.vertex_array(self.y_prog, [])
        self.quad_uv_vao = self.ctx.vertex_array(self.uv_prog, [])
        self.quad_grid_vao = self.ctx.vertex_array(self.grid_prog, [])
        self.quad_sphere_vao = self.ctx.vertex_array(self.sphere_prog, [])
        self.quad_skybox_vao = self.ctx.vertex_array(self.skybox_prog, [])
        self.quad_amb_sample_vao = self.ctx.vertex_array(self.amb_sample_prog, [])
        self.quad_amb_ema_vao = self.ctx.vertex_array(self.amb_ema_prog, [])
        self.quad_mtp_vao = self.ctx.vertex_array(self.mtp_prog, [])
        self.quad_sub_vao = self.ctx.vertex_array(self.sub_prog, [])
        self.quad_overlay_vao = self.ctx.vertex_array(self.overlay_prog, [])

        # Lazy-allocated external media/desktop/subtitle/peek/skybox/depth GPU textures
        self.media_bgra_tex: moderngl.Texture | None = None
        self.media_y_tex: moderngl.Texture | None = None
        self.media_u_tex: moderngl.Texture | None = None
        self.media_v_tex: moderngl.Texture | None = None
        self.sub_rgba_tex: moderngl.Texture | None = None
        self.peek_rgb_tex: moderngl.Texture | None = None
        self.depth_tex: moderngl.Texture | None = None
        self._depth_tex_w = 0
        self._depth_tex_h = 0
        self._skybox_cache: dict[str, moderngl.Texture] = {}
        self._skybox_builtin_failed: set[str] = set()
        self._custom_skybox_tex: moderngl.Texture | None = None
        self._custom_skybox_w = 0
        self._custom_skybox_h = 0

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

    def _effective_immersion(self) -> float:
        if self.theater_mode or self.environment == "cinema":
            return 1.0
        return max(0.0, min(1.0, float(self.immersion)))

    def _get_active_skybox_tex(self) -> moderngl.Texture | None:
        eff_imm = self._effective_immersion()
        if eff_imm >= 0.999 or self.environment == "cinema":
            return None
        target_env = self.environment
        if target_env == "custom":
            if self._custom_skybox_tex is not None:
                return self._custom_skybox_tex
            target_env = "lounge"
        if target_env in ("studio", "lounge"):
            tex = self._skybox_cache.get(target_env)
            if tex is not None:
                return tex
            if target_env not in self._skybox_builtin_failed:
                try:
                    from skybox_env import load_builtin_skybox

                    w, h, bgra = load_builtin_skybox(target_env)
                    self.upload_skybox_bgra(w, h, bgra, env_name=target_env)
                    return self._skybox_cache.get(target_env)
                except Exception:
                    self._skybox_builtin_failed.add(target_env)
        return None

    def _update_ambient(self, t_sec: float) -> None:
        has_media = (
            (self._media_yuv_w > 0 and self.media_y_tex is not None)
            if self._media_is_yuv
            else (self._media_bgra_w > 0 and self.media_bgra_tex is not None)
        )
        if not self.ambient_lighting or self.content_mode not in ("cinema", "windows") or not has_media:
            self._amb_active_strength = 0.0
            self._amb_has_history = False
            self._amb_last_t = None
            return

        is_windows = 1 if self.content_mode == "windows" else 0
        slot_mask = [0.0, 0.0, 0.0]
        if is_windows:
            for slot in self.window_slots:
                i = slot.get("slot", -1)
                if 0 <= i < 3 and 2 * i + 1 < len(self.window_sizes):
                    sw, sh = self.window_sizes[2 * i : 2 * i + 2]
                    if slot.get("id") and sw and sh:
                        slot_mask[i] = 1.0
            if sum(slot_mask) < 0.5:
                self._amb_active_strength = 0.0
                return

        self._amb_active_strength = float(max(0.0, min(1.0, self.ambient_intensity)))
        if self._amb_active_strength <= 0.001:
            return

        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE | moderngl.BLEND)

        # Pass 1: 8x8 downsample from active media/desktop/windows texture
        self._amb_8x8_fbo.use()
        self.ctx.viewport = (0, 0, 8, 8)
        self._bind_media_textures(self.amb_sample_prog)
        self.amb_sample_prog["u_stereo_mode"].value = self.cinema_stereo if not is_windows else 0
        self.amb_sample_prog["u_is_windows"].value = is_windows
        self.amb_sample_prog["u_slot_mask"].value = tuple(slot_mask)
        self.quad_amb_sample_vao.render(moderngl.TRIANGLES, vertices=3)

        # Pass 2: 1x1 ping-pong temporal EMA
        if not self._amb_has_history:
            alpha = 1.0
            self._amb_has_history = True
        else:
            dt = (t_sec - self._amb_last_t) if (self._amb_last_t is not None and t_sec > self._amb_last_t) else (1.0 / 60.0)
            alpha = max(0.02, min(0.35, 1.0 - math.exp(-dt * 4.5)))
        self._amb_last_t = t_sec

        src_idx = self._amb_hist_idx
        dst_idx = 1 - src_idx
        self._amb_hist_fbos[dst_idx].use()
        self.ctx.viewport = (0, 0, 1, 1)
        self._amb_8x8_tex.use(location=0)
        self._amb_hist_texs[src_idx].use(location=1)
        self.amb_ema_prog["u_cur_amb"].value = 0
        self.amb_ema_prog["u_prev_amb"].value = 1
        self.amb_ema_prog["u_amb_alpha"].value = float(alpha)
        self.quad_amb_ema_vao.render(moderngl.TRIANGLES, vertices=3)
        self._amb_hist_idx = dst_idx

    def _bind_ambient_tex(self, prog: moderngl.Program, strength: float) -> None:
        tex = self._amb_hist_texs[self._amb_hist_idx] if strength > 0.001 else self._fallback_black_tex
        tex.use(location=6)
        prog["u_ambient_tex"].value = 6
        prog["u_ambient_strength"].value = float(strength)

    def _draw_skybox_for_eye(self, head_rot_bytes: bytes) -> None:
        if self.cam_backdrop:
            return
        eff_imm = self._effective_immersion()
        sky_gain = 1.0 - eff_imm
        sky_tex = self._get_active_skybox_tex()
        amb_strength = self._amb_active_strength if self.content_mode in ("cinema", "windows") else 0.0
        if (sky_tex is None or sky_gain <= 0.001) and amb_strength <= 0.001:
            return

        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self.scene_fbo.depth_mask = False
        try:
            tan_y = math.tan(math.radians(self.fov_y_deg) * 0.5)
            tan_x = tan_y * (self.eye_w / float(self.height))
            tex_to_use = sky_tex if (sky_tex is not None and sky_gain > 0.001) else self._fallback_black_tex
            tex_to_use.use(location=7)
            self.skybox_prog["u_skybox_tex"].value = 7
            self.skybox_prog["u_head_rot"].write(head_rot_bytes)
            self.skybox_prog["u_tan_half"].value = (tan_x, tan_y)
            self.skybox_prog["u_sky_gain"].value = float(sky_gain if sky_tex is not None else 0.0)
            self.skybox_prog["u_eff_immersion"].value = float(eff_imm)
            self._bind_ambient_tex(self.skybox_prog, amb_strength)
            self.quad_skybox_vao.render(moderngl.TRIANGLES, vertices=3)
        finally:
            self.scene_fbo.depth_mask = True
            self.ctx.enable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)

    def _draw_scene_for_eye(
        self,
        view_col_major: tuple[float, ...],
        t_sec: float,
        head_rot_bytes: bytes | None = None,
    ) -> None:
        if head_rot_bytes is not None:
            self._draw_skybox_for_eye(head_rot_bytes)

        view = np.array(view_col_major, dtype=np.float32).reshape((4, 4)).T
        vp = self.proj @ view

        eff_imm = self._effective_immersion()
        sky_gain = 1.0 - eff_imm

        if not self.cam_backdrop:
            # Floor grid (dimmed in theater cinema mode, pure OLED black in Theater void)
            floor_model = np.eye(4, dtype=np.float32)
            self.scene_prog["u_is_floor"].value = 1
            base_floor = 1.0 if self.content_mode == "scene" else 0.25
            self.scene_prog["u_floor_brightness"].value = base_floor * sky_gain
            self.scene_prog["u_screen_dist"].value = float(self.screen_distance_m)
            amb_strength = self._amb_active_strength if self.content_mode in ("cinema", "windows") else 0.0
            self._bind_ambient_tex(self.scene_prog, amb_strength)
            self.scene_prog["u_model"].write(floor_model.T.tobytes())
            self.scene_prog["u_mvp"].write((vp @ floor_model).T.tobytes())
            self.floor_vao.render(moderngl.TRIANGLES)

        if self.content_mode == "windows":
            active_slots = []
            for slot in self.window_slots:
                i = slot["slot"]
                if not (0 <= i < 3) or 2 * i + 1 >= len(self.window_sizes):
                    continue
                width, height = self.window_sizes[2 * i : 2 * i + 2]
                if not slot.get("id") or not width or not height:
                    continue
                active_slots.append((i, slot, width, height))
            if not active_slots:
                return

            p = self.window_prog
            self._bind_media_textures(p)
            p["u_vp"].write(vp.T.tobytes())
            p["u_sharpen"].value = float(max(0.0, min(1.0, self.pc_sharpen)))
            p["u_cam_backdrop"].value = 1 if self.cam_backdrop else 0
            p["u_center_y"].value = 1.65
            yaws = (-60.0, 0.0, 60.0)

            self.ctx.disable(moderngl.CULL_FACE)
            self.ctx.enable(moderngl.BLEND)
            self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
            try:
                for pass_idx, depth_write in ((0, False), (1, True)):
                    self.scene_fbo.depth_mask = depth_write
                    p["u_pass"].value = pass_idx
                    for i, slot, width, height in active_slots:
                        dist = max(1.2, min(4.0, float(slot.get("distance", 2.2))))
                        arc = math.radians(45.0 * float(slot["scale"]))
                        p["u_radius"].value = dist
                        p["u_arc_rad"].value = arc
                        p["u_height_m"].value = arc * dist / (width / float(height))
                        p["u_yaw"].value = math.radians(float(slot.get("yaw", yaws[i])))
                        p["u_pitch"].value = math.radians(float(slot.get("pitch", 0.0)))
                        p["u_flat"].value = 0 if slot["curved"] else 1
                        p["u_atlas"].value = ((i % 2) * 0.5, (i // 2) * 0.5, 0.5, 0.5)
                        p["u_gaze_uv"].value = tuple(self.window_hover[1:])
                        p["u_gaze_active"].value = 1.0 if self.window_hover[0] == i else 0.0
                        self.window_vao.render(moderngl.TRIANGLES)
            finally:
                self.scene_fbo.depth_mask = True
                self.ctx.disable(moderngl.BLEND)
                self.ctx.enable(moderngl.CULL_FACE)
            return

        if self.content_mode == "cinema":
            self._bind_media_textures(self.cinema_prog)
            eff_arc_deg = max(self.screen_arc_deg, 132.0) if (self.ultrawide_desktop and self.cinema_stereo == 0) else self.screen_arc_deg
            eff_dist = min(self.screen_distance_m, 2.05) if (self.ultrawide_desktop and self.cinema_stereo == 0) else self.screen_distance_m
            arc_rad = math.radians(eff_arc_deg)
            arc_w_m = max(0.5, arc_rad * eff_dist)
            aspect = self.src_aspect
            if self.cinema_stereo == 1 and aspect >= 2.3:
                aspect *= 0.5
            elif self.cinema_stereo == 2 and aspect <= 1.2:
                aspect *= 2.0
            height_m = arc_w_m / max(0.3, aspect)
            self.cinema_prog["u_vp"].write(vp.T.tobytes())
            self.cinema_prog["u_arc_rad"].value = arc_rad
            self.cinema_prog["u_radius"].value = eff_dist
            self.cinema_prog["u_height_m"].value = height_m
            self.cinema_prog["u_center_y"].value = 1.65
            self.cinema_prog["u_gaze_uv"].value = self.gaze_uv
            self.cinema_prog["u_gaze_active"].value = float(max(0.0, min(1.0, float(self.gaze_active))))
            self.cinema_prog["u_sharpen"].value = float(max(0.0, min(1.0, self.pc_sharpen)))
            self.cinema_prog["u_cam_backdrop"].value = 1 if self.cam_backdrop else 0
            if self.sub_active and self.sub_rgba_tex is not None:
                self.sub_rgba_tex.use(location=4)
                self.cinema_prog["u_sub_tex"].value = 4
                self.cinema_prog["u_sub_active"].value = 1
            else:
                self._fallback_black_tex.use(location=4)
                self.cinema_prog["u_sub_tex"].value = 4
                self.cinema_prog["u_sub_active"].value = 0
            depth_on = self.depth_card_active and self.cinema_stereo == 0 and self.depth_tex is not None
            if depth_on and self.depth_tex is not None:
                self.depth_tex.use(location=8)
                self.cinema_prog["u_depth_tex"].value = 8
                self.cinema_prog["u_depth_active"].value = 1
            else:
                self._fallback_depth_tex.use(location=8)
                self.cinema_prog["u_depth_tex"].value = 8
                self.cinema_prog["u_depth_active"].value = 0
            self.cinema_prog["u_depth_scale"].value = float(self.depth_scale)
            self.ctx.disable(moderngl.CULL_FACE)
            if depth_on:
                self.depth_panel_vao.render(moderngl.TRIANGLES)
            else:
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
        if width > self.max_tex_size or height > self.max_tex_size:
            scale = min(self.max_tex_size / float(width), self.max_tex_size / float(height))
            nw = max(2, int(round(width * scale)) & ~1)
            nh = max(2, int(round(height * scale)) & ~1)
            arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((height, width, 4))
            import cv2

            arr = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA)
            width, height = nw, nh
            bgra_bytes = arr.tobytes()
        if (
            self.media_bgra_tex is None
            or self._media_bgra_w != width
            or self._media_bgra_h != height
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
            self._media_bgra_w = width
            self._media_bgra_h = height
            self._media_swizzle = pixel_format
        self.media_bgra_tex.write(bgra_bytes)
        self.media_bgra_tex.build_mipmaps()

    def upload_skybox_bgra(
        self,
        width: int,
        height: int,
        bgra_bytes: bytes,
        env_name: str | None = None,
    ) -> None:
        """Upload equirectangular BGRA panorama skybox texture with seamless X wrap & mipmaps."""
        if width <= 0 or height <= 0 or not bgra_bytes:
            return
        if width > self.max_tex_size or height > self.max_tex_size:
            scale = min(self.max_tex_size / float(width), self.max_tex_size / float(height))
            nw = max(2, int(round(width * scale)) & ~1)
            nh = max(2, int(round(height * scale)) & ~1)
            arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((height, width, 4))
            import cv2

            arr = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA)
            width, height = nw, nh
            bgra_bytes = arr.tobytes()
        if env_name in ("studio", "lounge"):
            old = self._skybox_cache.pop(env_name, None)
            if old is not None:
                old.release()
            tex = self.ctx.texture((width, height), 4)
            tex.swizzle = "BGRA"
            tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            max_aniso = float(getattr(self.ctx, "max_anisotropy", 1.0) or 1.0)
            if max_aniso > 1.0:
                tex.anisotropy = min(16.0, max_aniso)
            tex.repeat_x = True
            tex.repeat_y = False
            tex.write(bgra_bytes)
            tex.build_mipmaps()
            self._skybox_cache[env_name] = tex
            return
        if (
            self._custom_skybox_tex is None
            or self._custom_skybox_w != width
            or self._custom_skybox_h != height
        ):
            if self._custom_skybox_tex is not None:
                self._custom_skybox_tex.release()
            tex = self.ctx.texture((width, height), 4)
            tex.swizzle = "BGRA"
            tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            max_aniso = float(getattr(self.ctx, "max_anisotropy", 1.0) or 1.0)
            if max_aniso > 1.0:
                tex.anisotropy = min(16.0, max_aniso)
            tex.repeat_x = True
            tex.repeat_y = False
            self._custom_skybox_tex = tex
            self._custom_skybox_w = width
            self._custom_skybox_h = height
        self._custom_skybox_tex.write(bgra_bytes)
        self._custom_skybox_tex.build_mipmaps()

    def clear_custom_skybox(self) -> None:
        if self._custom_skybox_tex is not None:
            self._custom_skybox_tex.release()
            self._custom_skybox_tex = None
        self._custom_skybox_w = 0
        self._custom_skybox_h = 0

    def upload_depth_map(self, width: int, height: int, gray_bytes: bytes) -> None:
        """Upload 8-bit grayscale disparity/depth card texture for 2.5D curved flat photo parallax."""
        if width <= 0 or height <= 0 or not gray_bytes:
            return
        if self.depth_tex is None or self._depth_tex_w != width or self._depth_tex_h != height:
            if self.depth_tex is not None:
                self.depth_tex.release()
            self.depth_tex = self.ctx.texture((width, height), 1)
            self.depth_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self.depth_tex.repeat_x = False
            self.depth_tex.repeat_y = False
            self._depth_tex_w = width
            self._depth_tex_h = height
        self.depth_tex.write(gray_bytes)

    upload_depth_gray = upload_depth_map

    def clear_depth_map(self) -> None:
        if self.depth_tex is not None:
            self.depth_tex.release()
            self.depth_tex = None
        self._depth_tex_w = 0
        self._depth_tex_h = 0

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
        if self.media_y_tex is None or self._media_yuv_w != width or self._media_yuv_h != height:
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
            self._media_yuv_w = width
            self._media_yuv_h = height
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

        if self.content_mode in ("scene", "cinema", "windows"):
            self._update_ambient(t_sec)
        else:
            self._amb_active_strength = 0.0

        self.scene_fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        eff_imm = self._effective_immersion()
        sky_gain = 1.0 - eff_imm
        if self.cam_backdrop or eff_imm >= 0.999:
            clear_col = (0.0, 0.0, 0.0, 1.0)
        elif self.content_mode == "scene":
            clear_col = (0.015 * sky_gain, 0.02 * sky_gain, 0.04 * sky_gain, 1.0)
        else:
            clear_col = (0.008 * sky_gain, 0.01 * sky_gain, 0.018 * sky_gain, 1.0)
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
            head_rot = quat_to_rot_mat3(qw, qx, qy, qz)
            head_rot_bytes = np.array(head_rot, dtype=np.float32).tobytes()
            # Left eye
            self.ctx.viewport = (0, 0, self.eye_w, self.height)
            if self.content_mode == "cinema":
                self.cinema_prog["u_eye_index"].value = 0
                self.cinema_prog["u_stereo_mode"].value = self.cinema_stereo
            self._draw_scene_for_eye(
                quat_to_view_mat4(qw, qx, qy, qz, eye_offset_x=-half_ipd, pos_x=px, pos_y=py, pos_z=pz),
                t_sec,
                head_rot_bytes=head_rot_bytes,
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
                head_rot_bytes=head_rot_bytes,
            )
            self.ctx.disable(moderngl.DEPTH_TEST)
            self._draw_safety_peek_for_eye(1)
            if self.show_grid:
                self._draw_grid_for_eye(1)
            self.ctx.enable(moderngl.DEPTH_TEST)

        # Convert RGBA -> NV12 (Y + interleaved UV) on GPU
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        output_tex = self._blur_backdrop(quat, t_sec, self.menu_rect) if self.menu_blur else self.color_tex
        output_tex.use(location=0)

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

    def _blur_backdrop(
        self,
        quat: tuple[float, float, float, float],
        t_sec: float,
        menu_rect: tuple[float, float, float, float] | None = None,
    ):
        """PC-only blur, masked by the phone menu's world orientation and angular rect; never drawn on Android."""
        if self._blur_resources is None:
            vert = GRID_VERT
            frag = """#version 330 core
                uniform sampler2D src; uniform vec2 stepUV;
                in vec2 v_ndc; out vec4 frag_color;
                void main() {
                    vec2 uv = v_ndc * 0.5 + 0.5;
                    float eye = floor(uv.x * 2.0) * 0.5;
                    vec2 lo = vec2(eye + 0.0001, 0.0), hi = vec2(eye + 0.4999, 1.0);
                    frag_color = texture(src, uv) * 0.40;
                    frag_color += texture(src, clamp(uv + stepUV, lo, hi)) * 0.24;
                    frag_color += texture(src, clamp(uv - stepUV, lo, hi)) * 0.24;
                    frag_color += texture(src, clamp(uv + stepUV * 2.0, lo, hi)) * 0.06;
                    frag_color += texture(src, clamp(uv - stepUV * 2.0, lo, hi)) * 0.06;
                }"""
            mask = """#version 330 core
                uniform sampler2D src;
                uniform sampler2D blurred;
                uniform mat3 relative;
                uniform vec2 tanFov;
                uniform vec2 u_panel_half_rad;
                uniform float u_panel_pitch_rad;
                uniform float u_panel_radius_rad;
                in vec2 v_ndc;
                out vec4 frag_color;
                void main() {
                    vec2 uv = v_ndc * 0.5 + 0.5;
                    vec2 e = vec2(fract(uv.x * 2.0), uv.y) * 2.0 - 1.0;
                    vec3 r = relative * normalize(vec3(e * tanFov, -1.0));
                    vec2 a = vec2(atan(r.x, -r.z), asin(clamp(r.y, -1.0, 1.0)));
                    vec2 p = a - vec2(0.0, u_panel_pitch_rad);
                    vec2 q = abs(p) - u_panel_half_rad + u_panel_radius_rad;
                    float d = min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - u_panel_radius_rad;
                    float m = (1.0 - smoothstep(-0.008, 0.008, d)) * step(0.0, -r.z);
                    frag_color = mix(texture(src, uv), texture(blurred, uv) * vec4(0.85, 0.85, 0.85, 1.0), m);
                }"""
            blur_prog = self.ctx.program(vertex_shader=vert, fragment_shader=frag)
            mask_prog = self.ctx.program(vertex_shader=vert, fragment_shader=mask)
            ta = self.ctx.texture((self.width // 2, self.height // 2), 4)
            tb = self.ctx.texture((self.width // 2, self.height // 2), 4)
            tc = self.ctx.texture((self.width, self.height), 4)
            for tex in (ta, tb, tc):
                tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                tex.repeat_x = False
                tex.repeat_y = False
            self._blur_resources = (
                ta, tb, tc,
                self.ctx.framebuffer([ta]),
                self.ctx.framebuffer([tb]),
                self.ctx.framebuffer([tc]),
                blur_prog, mask_prog,
                self.ctx.vertex_array(blur_prog, []),
                self.ctx.vertex_array(mask_prog, []),
            )
        ta, tb, tc, fa, fb, fc, bp, mp, bv, mv = self._blur_resources
        if t_sec - self._blur_last >= 1.0 / 30.0:
            self._blur_last = t_sec
            self.ctx.viewport = (0, 0, self.width // 2, self.height // 2)
            self.color_tex.use(0)
            fa.use()
            bp["src"].value = 0
            bp["stepUV"].value = (6.0 / self.width, 0.0)
            bv.render(moderngl.TRIANGLES, vertices=3)
            ta.use(0)
            fb.use()
            bp["stepUV"].value = (0.0, 6.0 / self.height)
            bv.render(moderngl.TRIANGLES, vertices=3)
        rect = menu_rect if menu_rect is not None else self.menu_rect
        w_deg, h_deg, pitch_deg, radius_deg = rect
        anchor = np.array(quat_to_rot_mat3(*self.menu_anchor), dtype=np.float32).reshape(3, 3).T
        frame = np.array(quat_to_rot_mat3(*quat), dtype=np.float32).reshape(3, 3).T
        mp["relative"].write((anchor.T @ frame).T.tobytes())
        tf = math.tan(math.radians(self.fov_y_deg) * 0.5)
        mp["tanFov"].value = (tf * self.eye_w / self.height, tf)
        mp["u_panel_half_rad"].value = (math.radians(w_deg * 0.5), math.radians(h_deg * 0.5))
        mp["u_panel_pitch_rad"].value = math.radians(pitch_deg)
        mp["u_panel_radius_rad"].value = math.radians(radius_deg)
        mp["src"].value = 0
        mp["blurred"].value = 1
        self.color_tex.use(0)
        tb.use(1)
        fc.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        mv.render(moderngl.TRIANGLES, vertices=3)
        return tc
