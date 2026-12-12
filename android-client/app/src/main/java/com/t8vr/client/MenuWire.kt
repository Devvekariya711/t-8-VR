package com.t8vr.client

import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder

object MenuWire {
    const val MAGIC = 0x314D5256
    const val HELLO_ACTION = 17
    const val HELLO = 1
    const val COMMAND = 2
    const val RESULT = 3
    const val STATE = 4
    const val TELEMETRY = 5
    const val CAPTURE = 6
    const val CATALOG = 7
    const val ASSET = 8
    fun pack(kind: Int, value: JSONObject): ByteArray {
        val body = value.toString().toByteArray(Charsets.UTF_8)
        require(body.size <= 1016)
        return ByteBuffer.allocate(8 + body.size).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(MAGIC).put(1.toByte()).put(kind.toByte()).putShort(body.size.toShort()).put(body).array()
    }
}
