#version 300 es
precision highp float;

layout(location = 0) in vec2 aAngleDeg;
layout(location = 1) in vec2 aLocalDeg;
layout(location = 2) in vec2 aUv;
layout(location = 3) in vec4 aParams; // halfW_deg, halfH_deg, cornerRadius_deg, kind
layout(location = 4) in vec4 aColor;
layout(location = 5) in vec4 aState;  // hover, press, selected, focus/aux

uniform mat3 uRelRot;
uniform vec2 uTanView;
uniform vec2 uDistortion;
uniform float uZoom;
uniform float uCenterShift;
uniform float uEyeAspect;
uniform int uEyeIndex;
uniform int uLensWarpEnabled;
uniform float uPanelPitchOffset;
uniform float uPanelScale;
uniform float uPanelDepthM;
uniform float uHeadLocked;

out vec2 vLocal;
out vec2 vUv;
flat out vec4 vParams;
out vec4 vColor;
out vec4 vState;

void main() {
    vec2 scaledAngle = vec2(
        aAngleDeg.x * uPanelScale,
        uPanelPitchOffset + (aAngleDeg.y - uPanelPitchOffset) * uPanelScale
    );
    float yaw = radians(scaledAngle.x);
    float pitch = radians(clamp(scaledAngle.y, -80.0, 80.0));
    float cp = cos(pitch);
    vec3 dirAnchor = vec3(sin(yaw) * cp, sin(pitch), -cos(yaw) * cp);

    // Subtle per-eye stereo fusion at uPanelDepthM with layered hover depth lift for cards
    float depthLift = (aParams.w < 0.5 || aParams.w > 2.5)
        ? (0.045 * aState.x + ((aParams.w > 5.5) ? 0.025 * aState.x : 0.0))
        : 0.0;
    float depthM = max(0.8, uPanelDepthM - depthLift);
    vec3 dirEye = (uHeadLocked > 0.5) ? dirAnchor : (transpose(uRelRot) * dirAnchor);
    float eyeX = (uEyeIndex == 0) ? -0.032 : 0.032;
    vec3 posEye = dirEye * depthM - vec3(eyeX, 0.0, 0.0);

    float invNegZ = 1.0 / max(0.15, -posEye.z);
    vec2 pU = vec2(
        posEye.x * invNegZ / max(uTanView.x, 0.1),
        posEye.y * invNegZ / max(uTanView.y, 0.1)
    );
    vec2 t = pU * max(uZoom, 0.25);

    vec2 pBase = t;
    if (uLensWarpEnabled == 1) {
        float rTarget = length(vec2(t.x * uEyeAspect, t.y));
        if (rTarget > 1e-5) {
            float rEval = min(rTarget, 4.0);
            float r = min(rEval, 1.8);
            float k1 = uDistortion.x;
            float k2 = uDistortion.y;
            for (int i = 0; i < 5; i++) {
                float r2 = r * r;
                float f = r * (1.0 + k1 * r2 + k2 * r2 * r2) - rEval;
                float df = 1.0 + 3.0 * k1 * r2 + 5.0 * k2 * r2 * r2;
                if (df <= 0.35) break;
                r = clamp(r - f / df, 0.0, 2.2);
            }
            pBase = t * (r / rEval);
        }
    }

    float shiftX = (uEyeIndex == 0) ? uCenterShift : -uCenterShift;
    gl_Position = vec4(pBase.x + shiftX, pBase.y, 0.0, 1.0);

    vLocal = aLocalDeg;
    vUv = aUv;
    vParams = aParams;
    vColor = aColor;
    vState = aState;
}
