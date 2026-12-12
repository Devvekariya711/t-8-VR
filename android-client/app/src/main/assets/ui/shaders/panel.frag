#version 300 es
precision highp float;

in vec2 vLocal;
in vec2 vUv;
flat in vec4 vParams; // halfW, halfH, cornerRadius, kind
in vec4 vColor;
in vec4 vState;       // hover, press, selected, focus/aux

uniform sampler2D uNoise;
uniform sampler2D uFont;
uniform sampler2D uIconAtlas;
uniform sampler2D uPanelBitmap;
uniform sampler2D uThumbAtlas;

uniform float uPxPerDeg;
uniform float uPanelAlpha;
uniform float uParentDim;
uniform float uSoftDim;
uniform float uSceneLuminance;
uniform int uCbMode;

out vec4 outColor;

float sdRoundBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + r;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

vec3 applyColorBlind(vec3 rgb, int mode) {
    if (mode == 0) return rgb;
    vec3 lms = mat3(
        17.8824, 3.45565, 0.0299566,
        43.5161, 27.1554, 0.184309,
        4.11935, 3.86714, 1.46709
    ) * rgb;
    vec3 sim = lms;
    if (mode == 1) {
        sim.x = 2.02344 * lms.y - 2.52581 * lms.z;
    } else if (mode == 2) {
        sim.y = 0.494207 * lms.x + 1.24827 * lms.z;
    } else {
        sim.z = -0.395913 * lms.x + 0.801109 * lms.y;
    }
    vec3 simRgb = mat3(
         0.080944, -0.0102485, -0.000365294,
        -0.130504,  0.0540193, -0.00412161,
         0.116721, -0.113615,   0.693511
    ) * sim;
    vec3 err = rgb - simRgb;
    vec3 shift = (mode <= 2)
        ? vec3(0.0, 0.7 * err.x + err.y, 0.7 * err.x + err.z)
        : vec3(err.x + 0.7 * err.z, err.y + 0.7 * err.z, 0.0);
    return clamp(rgb + shift, 0.0, 1.0);
}

void main() {
    float kind = vParams.w;
    vec4 rgba = vec4(0.0);

    if (kind < 0.5) {
        // Kind 0: SDF Glass Panel / Control with ramp, blue noise, 3px lit rim & 1px top highlight
        vec2 b = vParams.xy;
        float r = clamp(vParams.z, 0.0, min(b.x, b.y));
        float d = sdRoundBox(vLocal, b, r);
        float aa = max(fwidth(d), 1e-4);
        float fillMask = 1.0 - smoothstep(-aa, aa, d);
        if (fillMask <= 0.001) discard;

        float pxDeg = 1.0 / max(uPxPerDeg, 6.0);
        float hover = clamp(vState.x, 0.0, 1.0);
        float press = clamp(vState.y, 0.0, 1.0);
        float selected = clamp(vState.z, 0.0, 1.0);
        float focus = clamp(vState.w, 0.0, 1.0);

        vec3 rgb = vColor.rgb;
        // Adapt glass tint smoothly between dark theater (0.0) and bright desktop (0.5..1.0)
        float lum = clamp(uSceneLuminance, 0.0, 1.0);
        rgb = mix(rgb * 0.86, rgb, smoothstep(0.0, 0.25, lum));
        rgb = mix(rgb, vec3(0.24, 0.29, 0.36), 0.42 * smoothstep(0.25, 0.90, lum));
        // Hover glow: ~12% brighter cool-white highlight without changing layout bounds
        rgb = mix(rgb, vec3(0.92, 0.97, 1.0), 0.14 * hover);
        // Selected: translucent frosted pearl-white surface (kept <0.9 so top specular/rim stay visible)
        rgb = mix(rgb, vec3(0.84, 0.89, 0.94), 0.86 * selected);
        // Directional top-left studio lighting gradient (+5.5% top-left -> -4.5% bottom-right)
        rgb += (0.55 - vUv.y * 0.65 - vUv.x * 0.35) * 0.10;
        // Blue-noise dither (+/- 1.5%) preventing OLED banding
        float noise = texture(uNoise, gl_FragCoord.xy / 128.0).r - 0.5;
        rgb += noise * 0.03;

        // 3.2 px top-left-lit chamfered glass rim (54% top-left -> 18% bottom-right)
        float rimBand = (1.0 - smoothstep(0.0, 3.2 * pxDeg, -d)) * fillMask;
        float topLeftBias = clamp(1.0 - (vUv.x * 0.42 + vUv.y * 0.58), 0.0, 1.0);
        float rimAlpha = mix(0.18, 0.54, topLeftBias) + 0.24 * hover;
        vec3 rimCol = mix(vec3(1.0, 0.99, 0.98), vec3(0.36, 0.88, 1.0), 0.65 * focus);
        rgb = mix(rgb, rimCol, rimBand * clamp(rimAlpha + 0.35 * focus, 0.0, 1.0));

        // 1.3 px inner specular catchlight inset from top edge (+28% white)
        float topInset = b.y - vLocal.y;
        float specMask = smoothstep(0.5 * pxDeg, 1.3 * pxDeg, topInset) *
                         (1.0 - smoothstep(1.3 * pxDeg, 2.7 * pxDeg, topInset));
        rgb += vec3(0.28) * specMask * fillMask * (1.0 - 0.55 * selected);

        // Gamepad focus 2 px accent ring
        if (focus > 0.02) {
            float fRing = (1.0 - smoothstep(0.0, 2.2 * pxDeg, -d)) * fillMask;
            rgb = mix(rgb, vec3(0.36, 0.88, 1.0), fRing * focus * 0.88);
        }

        // Press darker (0.88x) & fade with panel alpha
        rgb *= (1.0 - 0.12 * press);
        float alpha = vColor.a * mix(1.0, 0.94, selected) * fillMask * uPanelAlpha;
        rgba = vec4(rgb, alpha);
    } else if (kind < 1.5) {
        // Kind 1: Drop shadow behind panel (1.8 deg padded quad, soft exponential falloff)
        vec2 b = vParams.xy;
        float r = max(0.1, vParams.z);
        float d = sdRoundBox(vLocal, b, r);
        float sh = exp(-max(d, 0.0) * 1.90) * (1.0 - smoothstep(1.3, 1.85, max(d, 0.0)));
        if (sh <= 0.002) discard;
        rgba = vec4(0.0, 0.0, 0.0, vColor.a * sh * uPanelAlpha);
    } else if (kind < 2.5) {
        // Kind 2: SDF Dot / Dwell Arc / Hold Ring / Loading Spinner
        float radius = vParams.x;
        float innerR = vParams.y;
        float progress = clamp(vParams.z, 0.0, 1.0);
        float len = length(vLocal);
        float pxDeg = 1.0 / max(uPxPerDeg, 6.0);
        float aa = max(fwidth(len), pxDeg * 0.65);

        if (innerR <= 0.01) {
            // Solid head cursor dot with dark contrast halo for bright sunlit windows & white tiles
            float dotMask = 1.0 - smoothstep(radius - aa, radius + aa, len);
            float haloMask = (1.0 - smoothstep(radius, radius + 3.0 * pxDeg, len)) * (1.0 - dotMask);
            float a = max(dotMask, haloMask * 0.78) * vColor.a;
            if (a <= 0.002) discard;
            vec3 c = mix(vec3(0.0), vColor.rgb, dotMask / max(a / vColor.a, 0.001));
            rgba = vec4(c, a);
        } else {
            float mid = (radius + innerR) * 0.5;
            float halfT = (radius - innerR) * 0.5;
            float ringDist = abs(len - mid) - halfT;
            float ringMask = 1.0 - smoothstep(-aa, aa, ringDist);
            if (ringMask <= 0.002) discard;

            float startAng = vState.x;
            float fullCircle = vState.y;
            float arcMask = 1.0;
            if (fullCircle < 0.5) {
                float ang = atan(-vLocal.x, vLocal.y); // 0 at top, clockwise
                if (ang < 0.0) ang += 6.2831853;
                float relAng = mod(ang - startAng + 6.2831853, 6.2831853);
                float sweep = progress * 6.2831853;
                float angAa = max(fwidth(relAng), 0.05);
                arcMask = 1.0 - smoothstep(sweep - angAa, sweep + angAa, relAng);
            }
            if (arcMask <= 0.002) discard;
            rgba = vec4(vColor.rgb, vColor.a * ringMask * arcMask);
        }
    } else if (kind < 3.5) {
        // Kind 3: Bitmap text layer (premultiplied white alpha in uPanelBitmap on unit 5)
        vec4 texel = texture(uPanelBitmap, vUv);
        float a = texel.a * vColor.a * uPanelAlpha;
        if (a <= 0.002) discard;
        rgba = vec4(vColor.rgb, a);
    } else if (kind < 4.5) {
        // Kind 4: Lucide Icon Atlas (white glyph in uIconAtlas on unit 4)
        vec4 texel = texture(uIconAtlas, vUv);
        float a = texel.a * vColor.a * uPanelAlpha;
        if (a <= 0.002) discard;
        rgba = vec4(vColor.rgb, a);
    } else if (kind < 5.5) {
        // Kind 5: Simple flat colored bar / track / progress fill
        vec2 b = vParams.xy;
        float r = clamp(vParams.z, 0.0, min(b.x, b.y));
        float d = sdRoundBox(vLocal, b, r);
        float aa = max(fwidth(d), 1e-4);
        float mask = 1.0 - smoothstep(-aa, aa, d);
        if (mask <= 0.002) discard;
        rgba = vec4(vColor.rgb, vColor.a * mask * uPanelAlpha);
    } else {
        // Kind 6: Cached app icon / video thumbnail atlas (uThumbAtlas on unit 7)
        vec2 b = vParams.xy;
        float r = clamp(vParams.z, 0.0, min(b.x, b.y));
        float d = sdRoundBox(vLocal, b, r);
        float aa = max(fwidth(d), 1e-4);
        float mask = 1.0 - smoothstep(-aa, aa, d);
        if (mask <= 0.002) discard;
        vec4 texel = texture(uThumbAtlas, vUv);
        vec3 rawRgb = clamp(texel.a > 0.001 ? texel.rgb / texel.a : vec3(0.0), 0.0, 1.0);
        float a = texel.a * vColor.a * mask * uPanelAlpha;
        if (a <= 0.002) discard;
        rgba = vec4(rawRgb * vColor.rgb, a);
    }

    vec3 outRgb = applyColorBlind(rgba.rgb, uCbMode) * uParentDim * uSoftDim;
    float outA = clamp(rgba.a, 0.0, 1.0);
    // Premultiplied alpha output for GL_ONE, GL_ONE_MINUS_SRC_ALPHA
    outColor = vec4(outRgb * outA, outA);
}
