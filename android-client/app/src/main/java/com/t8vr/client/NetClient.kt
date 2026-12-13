package com.t8vr.client

import android.content.Context
import android.net.wifi.WifiManager
import java.io.BufferedInputStream
import java.io.DataInputStream
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.SocketTimeoutException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.abs
import org.json.JSONObject

class NetClient(
    host: String = Protocol.DEFAULT_HOST,
    pairPin: String = "",
    private val onVideoFrame: (VideoFramePacket) -> Unit,
    private val onConnectionChanged: (poseConnected: Boolean, videoConnected: Boolean) -> Unit,
    private val onVideoReconnect: () -> Unit,
    private val onCalibrationReceived: (CalibrationPacket) -> Unit,
    private val onAuthRequired: ((rejected: Boolean) -> Unit)? = null,
    private val onMenuMessage: ((Int, JSONObject) -> Unit)? = null,
    private val onAudioPacket: ((seq: Int, codecFlags: Int, payload: ByteArray) -> Unit)? = null,
    private val onClockSync: ((offsetNs: Long, rttMs: Float) -> Unit)? = null,
) {
    private val running = AtomicBoolean(false)
    private var poseThread: Thread? = null
    private var videoThread: Thread? = null

    @Volatile var targetHost: String = host
        private set
    @Volatile var authPin: String = pairPin
        private set
    @Volatile private var authPromptSent = false
    @Volatile private var activePoseSock: Socket? = null
    @Volatile private var activeVideoSock: Socket? = null

    @Volatile var poseConnected = false
    @Volatile var videoConnected = false
    @Volatile var streamMbps = 0f
    @Volatile var jitterMs = 0f
    @Volatile var syncRttMs = 0f
    @Volatile var clockOffsetNs = 0L
    @Volatile var statusHint = "Connecting..."
    @Volatile var authNeeded = false
    @Volatile var menuReady = false
        private set
    @Volatile var lastVideoReceivedNs = 0L
        private set
    private val pendingMenu = ArrayDeque<ByteArray>()

    // Single-slot latest pose mailbox + lossless input event queue + separated mic/cam uplink queues
    private val poseLock = Object()
    private var hasPendingPose = false
    private val pendingInputs = ArrayDeque<ByteArray>()
    private val pendingUplink = UplinkSendQueue()
    private var inputSeq = 0
    private var pendingSeq = 0
    private var pendingTsNs = 0L
    private var pendingW = 1f
    private var pendingX = 0f
    private var pendingY = 0f
    private var pendingZ = 0f

    fun start() {
        if (!running.compareAndSet(false, true)) return
        poseThread = Thread({ poseLoop() }, "NetPoseThread").apply { start() }
        videoThread = Thread({ videoLoop() }, "NetVideoThread").apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
    }

    fun stop() {
        if (!running.compareAndSet(true, false)) return
        synchronized(poseLock) {
            poseLock.notifyAll()
        }
        poseThread?.interrupt()
        videoThread?.interrupt()
        closeActiveSockets()
        poseThread?.join(500)
        videoThread?.join(500)
        poseThread = null
        videoThread = null
        poseConnected = false
        videoConnected = false
    }

    fun reconnectNow() = closeActiveSockets()

    fun setTargetHost(newHost: String, newPin: String? = null) {
        val clean = newHost.trim().ifEmpty { Protocol.DEFAULT_HOST }
        val pinChanged = newPin != null && normalizePin(newPin) != normalizePin(authPin)
        if (newPin != null) {
            authPin = newPin.trim()
            authPromptSent = false
            authNeeded = false
        }
        if (clean == targetHost && !pinChanged) return
        targetHost = clean
        authPromptSent = false
        authNeeded = false
        jitterMs = 0f
        statusHint = if (clean == Protocol.DEFAULT_HOST) "Waiting for USB PC..." else "Connecting Wi-Fi $clean..."
        closeActiveSockets()
    }

    fun setAuthPin(newPin: String) {
        val clean = newPin.trim()
        if (normalizePin(clean) == normalizePin(authPin)) return
        authPin = clean
        authPromptSent = false
        authNeeded = false
        if (targetHost != Protocol.DEFAULT_HOST) {
            statusHint = "Authenticating Wi-Fi..."
            closeActiveSockets()
        }
    }

    private fun normalizePin(raw: String): String =
        raw.trim().uppercase().filter { it.isLetterOrDigit() }

    private fun performClientAuth(sock: Socket, role: Int): Boolean {
        if (targetHost == Protocol.DEFAULT_HOST) return true
        val norm = normalizePin(authPin)
        if (norm.isEmpty()) {
            authNeeded = true
            statusHint = "Enter PC Wi-Fi Pair Code in Setup"
            if (!authPromptSent) {
                authPromptSent = true
                onAuthRequired?.invoke(false)
            }
            return false
        }
        val prevTimeout = sock.soTimeout
        return try {
            sock.soTimeout = 3000
            val dis = DataInputStream(sock.getInputStream())
            val out = sock.getOutputStream()
            val chal = ByteArray(Protocol.AUTH_CHALLENGE_BYTES)
            dis.readFully(chal)
            val cBuf = ByteBuffer.wrap(chal).order(ByteOrder.LITTLE_ENDIAN)
            if (cBuf.int != Protocol.AUTH_CHALLENGE_MAGIC) return false
            cBuf.int // version
            val nonce = ByteArray(16)
            cBuf.get(nonce)

            val keyBytes = MessageDigest.getInstance("SHA-256")
                .digest("t8vr-pair-v1:$norm".toByteArray(Charsets.UTF_8))
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(keyBytes, "HmacSHA256"))
            mac.update("T8VR_AUTH_V1".toByteArray(Charsets.US_ASCII))
            mac.update((role and 0xFF).toByte())
            mac.update(nonce)
            val digest = mac.doFinal()

            val resp = ByteArray(Protocol.AUTH_RESPONSE_BYTES)
            val rBuf = ByteBuffer.wrap(resp).order(ByteOrder.LITTLE_ENDIAN)
            rBuf.putInt(Protocol.AUTH_RESPONSE_MAGIC)
            rBuf.put(digest, 0, 32)
            out.write(resp)
            out.flush()

            val resBytes = ByteArray(Protocol.AUTH_RESULT_BYTES)
            dis.readFully(resBytes)
            val resBuf = ByteBuffer.wrap(resBytes).order(ByteOrder.LITTLE_ENDIAN)
            val ok = resBuf.int == Protocol.AUTH_RESULT_MAGIC && resBuf.int == 1
            if (ok) {
                authNeeded = false
            } else {
                authNeeded = true
                statusHint = "Wrong Wi-Fi Pair Code"
                if (!authPromptSent) {
                    authPromptSent = true
                    onAuthRequired?.invoke(true)
                }
            }
            ok
        } catch (_: Exception) {
            false
        } finally {
            try {
                sock.soTimeout = prevTimeout
            } catch (_: Exception) {
            }
        }
    }

    private fun closeActiveSockets() {
        try {
            activePoseSock?.close()
        } catch (_: Exception) {
        }
        try {
            activeVideoSock?.close()
        } catch (_: Exception) {
        }
    }

    fun sendInputAction(action: Int, arg0: Float = 0f, arg1: Float = 0f, flags: Int = 0) {
        if (!poseConnected) return
        val pkt = ByteArray(Protocol.INPUT_PACKET_BYTES)
        synchronized(poseLock) {
            inputSeq += 1
            Protocol.packInput(pkt, inputSeq, action, System.nanoTime(), arg0, arg1, flags)
            if (pendingInputs.size >= 32) pendingInputs.removeFirst()
            pendingInputs.addLast(pkt)
            poseLock.notifyAll()
        }
    }

    fun sendMenu(kind: Int, value: JSONObject): Boolean {
        if (!menuReady || !poseConnected) return false
        val bytes = MenuWire.pack(kind, value)
        synchronized(poseLock) {
            if (pendingMenu.size >= 64) return false
            pendingMenu.addLast(bytes)
            poseLock.notifyAll()
        }
        return true
    }

    fun submitPose(seqId: Int, tsNs: Long, qw: Float, qx: Float, qy: Float, qz: Float) {
        if (!poseConnected) return
        synchronized(poseLock) {
            pendingSeq = seqId
            pendingTsNs = tsNs
            pendingW = qw
            pendingX = qx
            pendingY = qy
            pendingZ = qz
            hasPendingPose = true
            poseLock.notify()
        }
    }

    fun submitUplink(
        streamKind: Int,
        flags: Int,
        seq: Int,
        payload: ByteArray,
        tsNs: Long = System.nanoTime(),
    ) {
        if (!poseConnected || payload.size > Protocol.UPLINK_MAX_PAYLOAD_BYTES) return
        val pkt = Protocol.packUplink(streamKind, flags, seq, tsNs, payload)
        synchronized(poseLock) {
            pendingUplink.enqueue(streamKind, flags, pkt)
            poseLock.notifyAll()
        }
    }

    private fun poseLoop() {
        val pktBuf = ByteBuffer.allocate(Protocol.POSE_PACKET_BYTES)
        val raw = pktBuf.array()

        while (running.get()) {
            var sock: Socket? = null
            var calibReader: Thread? = null
            try {
                sock = Socket()
                sock.tcpNoDelay = true
                sock.connect(InetSocketAddress(targetHost, Protocol.POSE_PORT), 1000)
                activePoseSock = sock
                if (!performClientAuth(sock, Protocol.AUTH_ROLE_POSE)) {
                    throw IOException("Pose auth failed")
                }
                poseConnected = true
                menuReady = false
                synchronized(poseLock) { pendingMenu.clear(); pendingInputs.clear(); pendingUplink.clear() }
                authNeeded = false
                statusHint = if (videoConnected) "Connected" else "Waiting for video stream..."
                onConnectionChanged(poseConnected, videoConnected)
                sendInputAction(MenuWire.HELLO_ACTION, flags = 1)
                val activeSock = sock
                val out = activeSock.getOutputStream()
                val dis = DataInputStream(activeSock.getInputStream())

                calibReader = Thread({
                    val prefix = ByteArray(4)
                    try {
                        while (running.get() && !activeSock.isClosed) {
                            dis.readFully(prefix)
                            val magic = ByteBuffer.wrap(prefix).order(ByteOrder.LITTLE_ENDIAN).int
                            if (magic == Protocol.CALIB_MAGIC) {
                                val packet = ByteArray(Protocol.CALIB_PACKET_BYTES)
                                prefix.copyInto(packet)
                                dis.readFully(packet, 4, packet.size - 4)
                                Protocol.unpackCalibration(packet)?.let(onCalibrationReceived)
                            } else if (magic == Protocol.SYNC_MAGIC) {
                                val rem = ByteArray(Protocol.SYNC_PACKET_BYTES - 4)
                                dis.readFully(rem)
                                val sb = ByteBuffer.wrap(rem).order(ByteOrder.LITTLE_ENDIAN)
                                @Suppress("UNUSED_VARIABLE")
                                val syncSeq = sb.int
                                val t1 = sb.long
                                val t2 = sb.long
                                val t3 = sb.long
                                val t4 = System.nanoTime()
                                if (t1 > 0L && t2 > 0L && t3 >= t2 && t4 >= t1) {
                                    val rttNs = (t4 - t1 - (t3 - t2)).coerceAtLeast(0L)
                                    val rtt = rttNs / 1_000_000f
                                    val off = ((t2 - t1) + (t3 - t4)) / 2L
                                    syncRttMs = if (syncRttMs <= 0f) rtt else (syncRttMs * 0.8f + rtt * 0.2f)
                                    clockOffsetNs = off
                                    onClockSync?.invoke(off, syncRttMs)
                                }
                            } else if (magic == MenuWire.MAGIC) {
                                val version = dis.readUnsignedByte()
                                val kind = dis.readUnsignedByte()
                                val length = dis.readUnsignedByte() or (dis.readUnsignedByte() shl 8)
                                if (version != 1 || length > 1016) throw IOException("Unsupported menu packet")
                                val payload = ByteArray(length)
                                dis.readFully(payload)
                                val value = JSONObject(String(payload, Charsets.UTF_8))
                                if (kind == MenuWire.HELLO) menuReady = true
                                onMenuMessage?.invoke(kind, value)
                            } else throw IOException("Unknown control packet")
                        }
                    } catch (_: Exception) {
                        try { activeSock.close() } catch (_: Exception) { }
                    }
                }, "NetCalibReadThread").apply { start() }

                var lastPoseTxNs = 0L
                var lastSyncTxNs = 0L
                var syncSeq = 1
                val syncRaw = ByteArray(Protocol.SYNC_PACKET_BYTES)
                val flushedInputs = ArrayList<ByteArray>(4)
                val flushedMic = ArrayList<ByteArray>(8)
                while (running.get()) {
                    var sendPose = false
                    var seq = 0
                    var ts = 0L
                    var w = 1f
                    var x = 0f
                    var y = 0f
                    var z = 0f
                    flushedInputs.clear()
                    flushedMic.clear()
                    var menuPacket: ByteArray? = null
                    var camUplinkPacket: ByteArray? = null
                    synchronized(poseLock) {
                        while (running.get() && !hasPendingPose && pendingInputs.isEmpty() && pendingMenu.isEmpty() && pendingUplink.isEmpty()) {
                            poseLock.wait(200)
                        }
                        if (!running.get()) break
                        while (pendingInputs.isNotEmpty()) {
                            flushedInputs.add(pendingInputs.removeFirst())
                        }
                        val urgentCapture = pendingMenu.firstOrNull {
                            it.size >= 6 && (it[5].toInt() and 0xff) == MenuWire.CAPTURE
                        }
                        menuPacket = urgentCapture?.also { pendingMenu.remove(it) }
                            ?: if (pendingMenu.isNotEmpty()) pendingMenu.removeFirst() else null
                        pendingUplink.drainMic(flushedMic)
                        camUplinkPacket = pendingUplink.pollLatestCam()
                        if (hasPendingPose) {
                            sendPose = true
                            seq = pendingSeq
                            ts = pendingTsNs
                            w = pendingW
                            x = pendingX
                            y = pendingY
                            z = pendingZ
                            hasPendingPose = false
                        }
                    }
                    // Pose is always written before menu/catalog/uplink traffic on this socket.
                    // On Wi-Fi, cap TCP pose upload to ~80 Hz so reverse-channel ACKs do not choke video airtime.
                    if (sendPose && targetHost != Protocol.DEFAULT_HOST) {
                        val nowNs = System.nanoTime()
                        if (nowNs - lastPoseTxNs < 12_500_000L) {
                            sendPose = false
                        } else {
                            lastPoseTxNs = nowNs
                        }
                    }
                    if (sendPose) {
                        Protocol.packPose(pktBuf, seq, ts, w, x, y, z)
                        out.write(raw, 0, Protocol.POSE_PACKET_BYTES)
                    }
                    val capturePacket = menuPacket
                    if (capturePacket != null && capturePacket.size >= 6 &&
                        (capturePacket[5].toInt() and 0xff) == MenuWire.CAPTURE) {
                        out.write(capturePacket)
                        menuPacket = null
                    }
                    for (inPkt in flushedInputs) out.write(inPkt)
                    menuPacket?.let { out.write(it) }
                    for (micPkt in flushedMic) out.write(micPkt)
                    camUplinkPacket?.let { out.write(it) }
                    val nowSyncNs = System.nanoTime()
                    if (nowSyncNs - lastSyncTxNs >= 500_000_000L) {
                        lastSyncTxNs = nowSyncNs
                        Protocol.packClockSync(syncRaw, syncSeq++, nowSyncNs)
                        out.write(syncRaw)
                    }
                }
            } catch (_: Exception) {
                poseConnected = false
                if (!authNeeded) {
                    statusHint = if (targetHost == Protocol.DEFAULT_HOST) {
                        "Waiting for USB PC (run server.py)"
                    } else {
                        "Wi-Fi link disconnected ($targetHost)"
                    }
                }
                onConnectionChanged(poseConnected, videoConnected)
                try {
                    Thread.sleep(400)
                } catch (_: InterruptedException) {
                    break
                }
            } finally {
                menuReady = false
                try {
                    sock?.close()
                } catch (_: IOException) {
                }
                if (activePoseSock === sock) activePoseSock = null
                calibReader?.interrupt()
            }
        }
    }

    private fun videoLoop() {
        val hdrBytes = ByteArray(Protocol.FRAME_HEADER_BYTES)
        val hdrBuf = ByteBuffer.wrap(hdrBytes).order(ByteOrder.LITTLE_ENDIAN)

        while (running.get()) {
            var sock: Socket? = null
            try {
                sock = Socket()
                sock.tcpNoDelay = true
                sock.receiveBufferSize = if (targetHost == Protocol.DEFAULT_HOST) 2 * 1024 * 1024 else 512 * 1024
                sock.soTimeout = if (targetHost == Protocol.DEFAULT_HOST) 3000 else 2000
                sock.connect(InetSocketAddress(targetHost, Protocol.VIDEO_PORT), 1000)
                activeVideoSock = sock
                if (!performClientAuth(sock, Protocol.AUTH_ROLE_VIDEO)) {
                    throw IOException("Video auth failed")
                }
                onVideoReconnect()

                val dis = DataInputStream(BufferedInputStream(sock.getInputStream(), 256 * 1024))
                val magicBytes = ByteArray(4)
                val magicBuf = ByteBuffer.wrap(magicBytes).order(ByteOrder.LITTLE_ENDIAN)
                val audioHdrBytes = ByteArray(12)
                val audioHdrBuf = ByteBuffer.wrap(audioHdrBytes).order(ByteOrder.LITTLE_ENDIAN)
                var bwStartNs = System.nanoTime()
                var bwBytes = 0L
                var prevRecvNs = 0L
                var avgFrameMs = 16.67f
                var firstFrameSeen = false

                while (running.get()) {
                    dis.readFully(magicBytes)
                    magicBuf.position(0)
                    val magic = magicBuf.int
                    if (magic == Protocol.AUDIO_MAGIC) {
                        dis.readFully(audioHdrBytes)
                        audioHdrBuf.position(0)
                        val seq = audioHdrBuf.int
                        val codecFlags = audioHdrBuf.int
                        val payloadLen = audioHdrBuf.int
                        if (payloadLen <= 0 || payloadLen > 65536) {
                            throw IOException("Invalid audio payload length: $payloadLen")
                        }
                        val payload = ByteArray(payloadLen)
                        dis.readFully(payload)
                        bwBytes += (Protocol.AUDIO_HEADER_BYTES + payloadLen).toLong()
                        onAudioPacket?.invoke(seq, codecFlags, payload)
                        continue
                    }
                    if (magic != Protocol.VIDEO_MAGIC) {
                        throw IOException("Desynced magic: 0x${magic.toString(16)}")
                    }
                    dis.readFully(hdrBytes, 4, Protocol.FRAME_HEADER_BYTES - 4)
                    hdrBuf.position(4)
                    if (!firstFrameSeen) {
                        firstFrameSeen = true
                        videoConnected = true
                        onConnectionChanged(poseConnected, videoConnected)
                    }
                    val frameId = hdrBuf.int
                    val echoSeqId = hdrBuf.int
                    val flags = hdrBuf.int
                    val echoClientTsNs = hdrBuf.long
                    val qw = hdrBuf.float
                    val qx = hdrBuf.float
                    val qy = hdrBuf.float
                    val qz = hdrBuf.float
                    val payloadLen = hdrBuf.int

                    if (payloadLen <= 0 || payloadLen > 8 * 1024 * 1024) {
                        throw IOException("Invalid payload length: $payloadLen")
                    }

                    val payload = ByteArray(payloadLen)
                    dis.readFully(payload)
                    val recvDoneNs = System.nanoTime()
                    lastVideoReceivedNs = recvDoneNs
                    if (prevRecvNs > 0L) {
                        val dtMs = ((recvDoneNs - prevRecvNs) / 1_000_000f).coerceIn(0.1f, 250f)
                        avgFrameMs = avgFrameMs * 0.9f + dtMs * 0.1f
                        jitterMs = jitterMs * 0.85f + abs(dtMs - avgFrameMs) * 0.15f
                    }
                    prevRecvNs = recvDoneNs

                    bwBytes += (Protocol.FRAME_HEADER_BYTES + payloadLen).toLong()
                    val dt = recvDoneNs - bwStartNs
                    if (dt >= 1_000_000_000L) {
                        streamMbps = (bwBytes * 8f) / (dt * 1e-3f)
                        bwBytes = 0L
                        bwStartNs = recvDoneNs
                    }

                    onVideoFrame(
                        VideoFramePacket(
                            frameId = frameId,
                            echoSeqId = echoSeqId,
                            flags = flags,
                            echoClientTsNs = echoClientTsNs,
                            poseQw = qw,
                            poseQx = qx,
                            poseQy = qy,
                            poseQz = qz,
                            payload = payload,
                            recvDoneNs = recvDoneNs,
                        ),
                    )
                }
            } catch (_: Exception) {
                videoConnected = false
                streamMbps = 0f
                onConnectionChanged(poseConnected, videoConnected)
                try {
                    Thread.sleep(400)
                } catch (_: InterruptedException) {
                    break
                }
            } finally {
                try {
                    sock?.close()
                } catch (_: IOException) {
                }
                if (activeVideoSock === sock) activeVideoSock = null
            }
        }
    }

    companion object {
        fun discoverPcHost(context: Context, timeoutMs: Int = 2200): Pair<String, String>? {
            val wifiMgr = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            val lock = try {
                wifiMgr?.createMulticastLock("t8vr_discovery")?.apply {
                    setReferenceCounted(false)
                    acquire()
                }
            } catch (_: Exception) {
                null
            }
            var sock: DatagramSocket? = null
            return try {
                sock = try {
                    DatagramSocket(null).apply {
                        reuseAddress = true
                        broadcast = true
                        soTimeout = 350
                        bind(InetSocketAddress(Protocol.DISCOVERY_PORT))
                    }
                } catch (_: Exception) {
                    DatagramSocket().apply {
                        broadcast = true
                        soTimeout = 350
                    }
                }

                val targets = linkedSetOf<InetAddress>()
                try {
                    targets.add(InetAddress.getByName("255.255.255.255"))
                    val ifaces = NetworkInterface.getNetworkInterfaces()
                    while (ifaces.hasMoreElements()) {
                        val ni = ifaces.nextElement()
                        if (!ni.isUp || ni.isLoopback) continue
                        for (ia in ni.interfaceAddresses) {
                            ia.broadcast?.let { targets.add(it) }
                        }
                    }
                } catch (_: Exception) {
                }

                val probe = Protocol.DISCOVERY_PROBE.toByteArray(Charsets.UTF_8)
                val rxBuf = ByteArray(256)
                val rxPkt = DatagramPacket(rxBuf, rxBuf.size)
                val deadline = System.currentTimeMillis() + timeoutMs
                var lastSend = 0L

                while (System.currentTimeMillis() < deadline) {
                    val now = System.currentTimeMillis()
                    if (now - lastSend >= 450L) {
                        lastSend = now
                        for (dst in targets) {
                            try {
                                sock.send(DatagramPacket(probe, probe.size, dst, Protocol.DISCOVERY_PORT))
                            } catch (_: Exception) {
                            }
                        }
                    }
                    try {
                        rxPkt.length = rxBuf.size
                        sock.receive(rxPkt)
                        val msg = String(rxPkt.data, 0, rxPkt.length, Charsets.UTF_8).trim()
                        if (msg.startsWith("${Protocol.DISCOVERY_PREFIX}|")) {
                            val parts = msg.split('|')
                            val ip = rxPkt.address?.hostAddress ?: continue
                            val name = parts.getOrNull(3) ?: "PC"
                            return ip to name
                        }
                    } catch (_: SocketTimeoutException) {
                    }
                }
                null
            } catch (_: Exception) {
                null
            } finally {
                try {
                    sock?.close()
                } catch (_: Exception) {
                }
                try {
                    if (lock?.isHeld == true) lock.release()
                } catch (_: Exception) {
                }
            }
        }
    }
}

/**
 * Pure-JVM uplink send queue separating:
 * - `camQueue`: 2-slot drop-oldest mailbox for `CAM_GRAY8` / `CAM_JPEG`
 * - `micQueue`: bounded FIFO queue (capacity 64) for `MIC_PCM16` / `MIC_ADPCM` that never evicts `UPLINK_FLAG_END`
 */
class UplinkSendQueue(
    private val camCapacity: Int = 2,
    private val micCapacity: Int = 64,
) {
    private data class QueuedMicPacket(
        val flags: Int,
        val bytes: ByteArray,
    )

    private val camQueue = ArrayDeque<ByteArray>(camCapacity)
    private val micQueue = ArrayDeque<QueuedMicPacket>(micCapacity)

    val camSize: Int
        get() = camQueue.size

    val micSize: Int
        get() = micQueue.size

    fun isEmpty(): Boolean = camQueue.isEmpty() && micQueue.isEmpty()

    fun clear() {
        camQueue.clear()
        micQueue.clear()
    }

    fun enqueue(streamKind: Int, flags: Int, packet: ByteArray) {
        when (streamKind) {
            Protocol.UPLINK_KIND_MIC_PCM16, Protocol.UPLINK_KIND_MIC_ADPCM -> {
                val isEnd = (flags and Protocol.UPLINK_FLAG_END) != 0
                if (micQueue.size < micCapacity) {
                    micQueue.addLast(QueuedMicPacket(flags, packet))
                } else if (isEnd) {
                    var dropIdx = -1
                    for (i in micQueue.size - 1 downTo 0) {
                        if ((micQueue[i].flags and Protocol.UPLINK_FLAG_END) == 0) {
                            dropIdx = i
                            break
                        }
                    }
                    if (dropIdx >= 0) {
                        micQueue.removeAt(dropIdx)
                        micQueue.addLast(QueuedMicPacket(flags, packet))
                    }
                }
            }
            Protocol.UPLINK_KIND_CAM_GRAY8, Protocol.UPLINK_KIND_CAM_JPEG -> {
                while (camQueue.size >= camCapacity) {
                    camQueue.removeFirst()
                }
                camQueue.addLast(packet)
            }
            else -> {
                while (camQueue.size >= camCapacity) {
                    camQueue.removeFirst()
                }
                camQueue.addLast(packet)
            }
        }
    }

    fun drainMic(out: MutableList<ByteArray>) {
        while (micQueue.isNotEmpty()) {
            out.add(micQueue.removeFirst().bytes)
        }
    }

    fun pollLatestCam(): ByteArray? {
        if (camQueue.isEmpty()) return null
        val latest = camQueue.removeLast()
        camQueue.clear()
        return latest
    }
}
