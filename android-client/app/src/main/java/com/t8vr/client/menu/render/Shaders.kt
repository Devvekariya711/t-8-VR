package com.t8vr.client.menu.render

import android.content.Context
import android.opengl.GLES30
import android.util.Log

/** Compiles & links assets/ui/shaders/panel.vert + panel.frag once at GL startup. */
class MenuShaderProgram(context: Context) {
    companion object {
        const val THUMB_TEXTURE_UNIT = 7
    }

    val program: Int

    val uRelRotLoc: Int
    val uTanViewLoc: Int
    val uDistortionLoc: Int
    val uZoomLoc: Int
    val uCenterShiftLoc: Int
    val uEyeAspectLoc: Int
    val uEyeIndexLoc: Int
    val uLensWarpEnabledLoc: Int
    val uPanelPitchOffsetLoc: Int
    val uPanelScaleLoc: Int
    val uPanelDepthMLoc: Int
    val uHeadLockedLoc: Int
    val uNoiseLoc: Int
    val uFontLoc: Int
    val uIconAtlasLoc: Int
    val uPanelBitmapLoc: Int
    val uThumbAtlasLoc: Int
    val uPxPerDegLoc: Int
    val uPanelAlphaLoc: Int
    val uParentDimLoc: Int
    val uSoftDimLoc: Int
    val uSceneLuminanceLoc: Int
    val uCbModeLoc: Int

    init {
        val vSrc = context.assets.open("ui/shaders/panel.vert").bufferedReader().use { it.readText() }
        val fSrc = context.assets.open("ui/shaders/panel.frag").bufferedReader().use { it.readText() }
        val vs = compile(GLES30.GL_VERTEX_SHADER, vSrc)
        val fs = compile(GLES30.GL_FRAGMENT_SHADER, fSrc)
        program = GLES30.glCreateProgram()
        GLES30.glAttachShader(program, vs)
        GLES30.glAttachShader(program, fs)
        GLES30.glLinkProgram(program)
        val ok = IntArray(1)
        GLES30.glGetProgramiv(program, GLES30.GL_LINK_STATUS, ok, 0)
        if (ok[0] == 0) {
            Log.e("T8VR", "Menu shader link error: ${GLES30.glGetProgramInfoLog(program)}")
        }
        GLES30.glDeleteShader(vs)
        GLES30.glDeleteShader(fs)

        uRelRotLoc = GLES30.glGetUniformLocation(program, "uRelRot")
        uTanViewLoc = GLES30.glGetUniformLocation(program, "uTanView")
        uDistortionLoc = GLES30.glGetUniformLocation(program, "uDistortion")
        uZoomLoc = GLES30.glGetUniformLocation(program, "uZoom")
        uCenterShiftLoc = GLES30.glGetUniformLocation(program, "uCenterShift")
        uEyeAspectLoc = GLES30.glGetUniformLocation(program, "uEyeAspect")
        uEyeIndexLoc = GLES30.glGetUniformLocation(program, "uEyeIndex")
        uLensWarpEnabledLoc = GLES30.glGetUniformLocation(program, "uLensWarpEnabled")
        uPanelPitchOffsetLoc = GLES30.glGetUniformLocation(program, "uPanelPitchOffset")
        uPanelScaleLoc = GLES30.glGetUniformLocation(program, "uPanelScale")
        uPanelDepthMLoc = GLES30.glGetUniformLocation(program, "uPanelDepthM")
        uHeadLockedLoc = GLES30.glGetUniformLocation(program, "uHeadLocked")
        uNoiseLoc = GLES30.glGetUniformLocation(program, "uNoise")
        uFontLoc = GLES30.glGetUniformLocation(program, "uFont")
        uIconAtlasLoc = GLES30.glGetUniformLocation(program, "uIconAtlas")
        uPanelBitmapLoc = GLES30.glGetUniformLocation(program, "uPanelBitmap")
        uThumbAtlasLoc = GLES30.glGetUniformLocation(program, "uThumbAtlas")
        uPxPerDegLoc = GLES30.glGetUniformLocation(program, "uPxPerDeg")
        uPanelAlphaLoc = GLES30.glGetUniformLocation(program, "uPanelAlpha")
        uParentDimLoc = GLES30.glGetUniformLocation(program, "uParentDim")
        uSoftDimLoc = GLES30.glGetUniformLocation(program, "uSoftDim")
        uSceneLuminanceLoc = GLES30.glGetUniformLocation(program, "uSceneLuminance")
        uCbModeLoc = GLES30.glGetUniformLocation(program, "uCbMode")

        // Never leave uThumbAtlas on default texture unit 0 (samplerExternalOES)
        GLES30.glUseProgram(program)
        GLES30.glUniform1i(uThumbAtlasLoc, THUMB_TEXTURE_UNIT)
        GLES30.glUniform1f(uSceneLuminanceLoc, 0.15f)
    }

    private fun compile(type: Int, src: String): Int {
        val sh = GLES30.glCreateShader(type)
        GLES30.glShaderSource(sh, src)
        GLES30.glCompileShader(sh)
        val ok = IntArray(1)
        GLES30.glGetShaderiv(sh, GLES30.GL_COMPILE_STATUS, ok, 0)
        if (ok[0] == 0) {
            Log.e("T8VR", "Menu shader compile error ($type): ${GLES30.glGetShaderInfoLog(sh)}")
        }
        return sh
    }
}
