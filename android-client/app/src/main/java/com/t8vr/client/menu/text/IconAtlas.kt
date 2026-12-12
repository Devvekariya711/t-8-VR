package com.t8vr.client.menu.text

import android.content.Context
import android.graphics.RectF
import org.json.JSONObject

data class IconGlyph(
    val name: String,
    val u0: Float,
    val v0: Float,
    val u1: Float,
    val v1: Float,
)

/** Loads baked Lucide icon UV atlas from assets/ui/icons/lucide.json. */
class IconAtlas(context: Context, use128: Boolean = true) {
    val texturePath: String = if (use128) "ui/icons/lucide-128.png" else "ui/icons/lucide-64.png"
    val widthPx: Int
    val heightPx: Int
    private val glyphs = HashMap<String, IconGlyph>()

    init {
        val raw = context.assets.open("ui/icons/lucide.json").bufferedReader().use { it.readText() }
        val root = JSONObject(raw)
        val block = root.getJSONObject(if (use128) "size128" else "size64")
        widthPx = block.getInt("width")
        heightPx = block.getInt("height")
        val icons = block.getJSONObject("icons")
        val keys = icons.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val g = icons.getJSONObject(k)
            glyphs[k] = IconGlyph(
                name = k,
                u0 = g.getDouble("u0").toFloat(),
                v0 = g.getDouble("v0").toFloat(),
                u1 = g.getDouble("u1").toFloat(),
                v1 = g.getDouble("v1").toFloat(),
            )
        }
    }

    operator fun get(name: String): IconGlyph? = glyphs[name]

    fun count(): Int = glyphs.size
}
