"""Binary wire protocol and quaternion utilities for t-8-VR."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

POSE_PORT = 9944
VIDEO_PORT = 9945
DISCOVERY_PORT = 9946
DISCOVERY_BEACON_PREFIX = "T8VR1"
DISCOVERY_PROBE = b"T8VR_DISCOVER"

POSE_MAGIC = 0x31505256  # "VRP1" little-endian
VIDEO_MAGIC = 0x31465256  # "VRF1" little-endian
CALIB_MAGIC = 0x31435256  # "VRC1" little-endian
INPUT_MAGIC = 0x31495256  # "VRI1" little-endian
AUDIO_MAGIC = 0x55415256  # "VRAU" little-endian (48 kHz spatial stereo downlink)
SYNC_MAGIC = 0x31535256   # "VRS1" little-endian (32B PTP-style clock sync ping/pong)
UPLINK_MAGIC = 0x31555256 # "VRU1" little-endian (Phase 13 mic + low-FPS camera uplink)
AUTH_CHALLENGE_MAGIC = 0x31415256  # "VRA1" little-endian
AUTH_RESPONSE_MAGIC = 0x32415256   # "VRA2" little-endian
AUTH_RESULT_MAGIC = 0x33415256     # "VRA3" little-endian

UPLINK_HEADER_BYTES = 24
UPLINK_MAX_PAYLOAD_BYTES = 65536
UPLINK_KIND_MIC_PCM16 = 1
UPLINK_KIND_MIC_ADPCM = 2
UPLINK_KIND_CAM_GRAY8 = 3
UPLINK_KIND_CAM_JPEG = 4
UPLINK_FLAG_END = 1 << 0
UPLINK_FLAG_PTT = 1 << 1
UPLINK_FLAG_DIM = 1 << 2

FLAG_KEYFRAME = 1 << 0
FLAG_CODEC_HEVC = 1 << 1

INPUT_ACTION_CLICK = 1
INPUT_ACTION_RIGHT_CLICK = 2
INPUT_ACTION_DOUBLE_CLICK = 3
INPUT_ACTION_SCROLL = 4
INPUT_ACTION_RECENTER = 5
INPUT_ACTION_MENU = 6
INPUT_ACTION_MEDIA_SEEK = 7
INPUT_ACTION_BUTTON_STATE = 8
INPUT_ACTION_THERMAL_HINT = 9
INPUT_ACTION_KEY_UNICODE = 10
INPUT_ACTION_KEY_VK = 11
INPUT_ACTION_DICTATE = 12
INPUT_ACTION_KB_ACTIVE = 13
INPUT_ACTION_PEEK = 14
INPUT_ACTION_THEATER_MODE = 15
INPUT_ACTION_GAZE_AUTOHIDE = 16

INPUT_BTN_TRIGGER = 1 << 0
INPUT_BTN_GRIP = 1 << 1
INPUT_BTN_SYSTEM = 1 << 2
INPUT_BTN_A = 1 << 3

CALIB_ACTION_RECENTER = 1 << 0
CALIB_ACTION_TOGGLE_ATW = 1 << 1
CALIB_ACTION_TOGGLE_WARP = 1 << 2
CALIB_FLAG_SYNC_STATES = 1 << 3
CALIB_STATE_ATW_ON = 1 << 4
CALIB_STATE_WARP_ON = 1 << 5
CALIB_STATE_PREDICT_ON = 1 << 6
CALIB_STATE_GRID_ON = 1 << 7

# PosePacket: magic(I), seq_id(I), client_ts_ns(Q), qw, qx, qy, qz (4f) -> 32 bytes
POSE_STRUCT = struct.Struct("<IIQffff")

# InputPacket (Phone -> PC on pose socket, exact 32 bytes to share framing):
# magic(I), seq_id(I), action(I), client_ts_ns(Q), arg0(f), arg1(f), flags(I) -> 32 bytes
INPUT_STRUCT = struct.Struct("<IIIQffI")

# CalibrationPacket (PC -> Phone on pose socket):
# magic(I), seq(I), screen_ipd_mm(f), zoom(f), k1(f), k2(f), cam_ipd_mm(f),
# render_fov_deg(f), view_fov_deg(f), ca_offset(f), action_flags(I) -> 44 bytes
CALIB_STRUCT = struct.Struct("<IIffffffffI")

# VideoFrameHeader: magic(I), frame_id(I), echo_seq_id(I), flags(I),
# echo_client_ts_ns(Q), pose_qw, pose_qx, pose_qy, pose_qz (4f), payload_len(I) -> 44 bytes
FRAME_HDR_STRUCT = struct.Struct("<IIIIQffffI")

# AudioFrameHeader (downlink on port 9945): magic(I), seq(I), flags_codec(I), payload_len(I) -> 16 bytes
AUDIO_HDR_STRUCT = struct.Struct("<IIII")
AUDIO_CODEC_PCM16 = 0
AUDIO_CODEC_IMA_ADPCM = 1

# ClockSyncPacket (bidirectional on port 9944): magic(I), seq(I), t1_client_ns(Q), t2_host_ns(Q), t3_host_ns(Q) -> 32 bytes
SYNC_STRUCT = struct.Struct("<IIQQQ")

# UplinkPacketHeader (Phone -> PC on port 9944):
# magic(I), stream_kind(H), flags(H), seq(I), payload_len(I), ts_ns(Q) -> 24 bytes
UPLINK_STRUCT = struct.Struct("<IHHIIQ")

# Wi-Fi mutual challenge-response authentication structs:
# Challenge (PC -> Phone): magic(I), version(I), nonce(16s) -> 24 bytes
AUTH_CHALLENGE_STRUCT = struct.Struct("<II16s")
# Response (Phone -> PC): magic(I), hmac_sha256(32s) -> 36 bytes
AUTH_RESPONSE_STRUCT = struct.Struct("<I32s")
# Result (PC -> Phone): magic(I), status(I: 1=ok, 0=fail) -> 8 bytes
AUTH_RESULT_STRUCT = struct.Struct("<II")


@dataclass(slots=True)
class PosePacket:
    """Head-tracking orientation sample sent from Android client to PC host."""

    seq_id: int
    client_ts_ns: int
    qw: float
    qx: float
    qy: float
    qz: float

    def pack(self) -> bytes:
        return POSE_STRUCT.pack(
            POSE_MAGIC,
            self.seq_id & 0xFFFFFFFF,
            self.client_ts_ns & 0xFFFFFFFFFFFFFFFF,
            self.qw,
            self.qx,
            self.qy,
            self.qz,
        )

    @classmethod
    def unpack(cls, data: bytes) -> PosePacket:
        if len(data) != POSE_STRUCT.size:
            raise ValueError(f"Expected {POSE_STRUCT.size} bytes, got {len(data)}")
        magic, seq_id, ts_ns, qw, qx, qy, qz = POSE_STRUCT.unpack(data)
        if magic != POSE_MAGIC:
            raise ValueError(f"Invalid pose magic: 0x{magic:08x}")
        return cls(seq_id=seq_id, client_ts_ns=ts_ns, qw=qw, qx=qx, qy=qy, qz=qz)


@dataclass(slots=True)
class InputPacket:
    """Hands-free JioDive clicker / gamepad action sent from Android client to PC host."""

    seq_id: int
    action: int
    client_ts_ns: int
    arg0: float = 0.0
    arg1: float = 0.0
    flags: int = 0

    def pack(self) -> bytes:
        return INPUT_STRUCT.pack(
            INPUT_MAGIC,
            self.seq_id & 0xFFFFFFFF,
            self.action & 0xFFFFFFFF,
            self.client_ts_ns & 0xFFFFFFFFFFFFFFFF,
            self.arg0,
            self.arg1,
            self.flags & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> InputPacket:
        if len(data) != INPUT_STRUCT.size:
            raise ValueError(f"Expected {INPUT_STRUCT.size} bytes, got {len(data)}")
        magic, seq_id, action, ts_ns, arg0, arg1, flags = INPUT_STRUCT.unpack(data)
        if magic != INPUT_MAGIC:
            raise ValueError(f"Invalid input magic: 0x{magic:08x}")
        return cls(seq_id=seq_id, action=action, client_ts_ns=ts_ns, arg0=arg0, arg1=arg1, flags=flags)


@dataclass(slots=True)
class VideoFrameHeader:
    """Metadata prepended to every encoded Annex-B video frame sent to Android."""

    frame_id: int
    echo_seq_id: int
    flags: int
    echo_client_ts_ns: int
    pose_qw: float
    pose_qx: float
    pose_qy: float
    pose_qz: float
    payload_len: int

    def pack(self) -> bytes:
        return FRAME_HDR_STRUCT.pack(
            VIDEO_MAGIC,
            self.frame_id & 0xFFFFFFFF,
            self.echo_seq_id & 0xFFFFFFFF,
            self.flags & 0xFFFFFFFF,
            self.echo_client_ts_ns & 0xFFFFFFFFFFFFFFFF,
            self.pose_qw,
            self.pose_qx,
            self.pose_qy,
            self.pose_qz,
            self.payload_len & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> VideoFrameHeader:
        if len(data) != FRAME_HDR_STRUCT.size:
            raise ValueError(f"Expected {FRAME_HDR_STRUCT.size} bytes, got {len(data)}")
        (
            magic,
            frame_id,
            echo_seq_id,
            flags,
            echo_ts,
            qw,
            qx,
            qy,
            qz,
            payload_len,
        ) = FRAME_HDR_STRUCT.unpack(data)
        if magic != VIDEO_MAGIC:
            raise ValueError(f"Invalid frame magic: 0x{magic:08x}")
        return cls(
            frame_id=frame_id,
            echo_seq_id=echo_seq_id,
            flags=flags,
            echo_client_ts_ns=echo_ts,
            pose_qw=qw,
            pose_qx=qx,
            pose_qy=qy,
            pose_qz=qz,
            payload_len=payload_len,
        )


@dataclass(slots=True)
class AudioFrameHeader:
    """Metadata prepended to every 48 kHz spatial stereo audio packet sent to Android."""

    seq: int
    codec_flags: int
    payload_len: int

    def pack(self) -> bytes:
        return AUDIO_HDR_STRUCT.pack(
            AUDIO_MAGIC,
            self.seq & 0xFFFFFFFF,
            self.codec_flags & 0xFFFFFFFF,
            self.payload_len & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> AudioFrameHeader:
        if len(data) != AUDIO_HDR_STRUCT.size:
            raise ValueError(f"Expected {AUDIO_HDR_STRUCT.size} bytes, got {len(data)}")
        magic, seq, codec_flags, payload_len = AUDIO_HDR_STRUCT.unpack(data)
        if magic != AUDIO_MAGIC:
            raise ValueError(f"Invalid audio magic: 0x{magic:08x}")
        return cls(seq=seq, codec_flags=codec_flags, payload_len=payload_len)


@dataclass(slots=True)
class ClockSyncPacket:
    """32-byte PTP-style clock offset and RTT measurement packet on port 9944."""

    seq: int
    t1_client_ns: int
    t2_host_ns: int = 0
    t3_host_ns: int = 0

    def pack(self) -> bytes:
        return SYNC_STRUCT.pack(
            SYNC_MAGIC,
            self.seq & 0xFFFFFFFF,
            self.t1_client_ns & 0xFFFFFFFFFFFFFFFF,
            self.t2_host_ns & 0xFFFFFFFFFFFFFFFF,
            self.t3_host_ns & 0xFFFFFFFFFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> ClockSyncPacket:
        if len(data) != SYNC_STRUCT.size:
            raise ValueError(f"Expected {SYNC_STRUCT.size} bytes, got {len(data)}")
        magic, seq, t1, t2, t3 = SYNC_STRUCT.unpack(data)
        if magic != SYNC_MAGIC:
            raise ValueError(f"Invalid sync magic: 0x{magic:08x}")
        return cls(seq=seq, t1_client_ns=t1, t2_host_ns=t2, t3_host_ns=t3)


@dataclass(slots=True)
class UplinkHeader:
    """24-byte VRU1 uplink header for mic audio and low-rate phone camera frames."""

    stream_kind: int
    flags: int
    seq: int
    payload_len: int
    ts_ns: int

    def pack(self) -> bytes:
        if self.payload_len < 0 or self.payload_len > UPLINK_MAX_PAYLOAD_BYTES:
            raise ValueError(f"Uplink payload_len out of range: {self.payload_len}")
        return UPLINK_STRUCT.pack(
            UPLINK_MAGIC,
            self.stream_kind & 0xFFFF,
            self.flags & 0xFFFF,
            self.seq & 0xFFFFFFFF,
            self.payload_len & 0xFFFFFFFF,
            self.ts_ns & 0xFFFFFFFFFFFFFFFF,
        )

    def pack_frame(self, payload: bytes) -> bytes:
        if len(payload) != self.payload_len:
            raise ValueError(f"Payload length {len(payload)} != header payload_len {self.payload_len}")
        return self.pack() + payload

    @classmethod
    def unpack(cls, data: bytes) -> UplinkHeader:
        if len(data) != UPLINK_STRUCT.size:
            raise ValueError(f"Expected {UPLINK_STRUCT.size} bytes, got {len(data)}")
        magic, stream_kind, flags, seq, payload_len, ts_ns = UPLINK_STRUCT.unpack(data)
        if magic != UPLINK_MAGIC:
            raise ValueError(f"Invalid uplink magic: 0x{magic:08x}")
        if payload_len > UPLINK_MAX_PAYLOAD_BYTES:
            raise ValueError(f"Uplink payload_len exceeds {UPLINK_MAX_PAYLOAD_BYTES}: {payload_len}")
        return cls(
            stream_kind=stream_kind,
            flags=flags,
            seq=seq,
            payload_len=payload_len,
            ts_ns=ts_ns,
        )


def pack_uplink_frame(stream_kind: int, flags: int, seq: int, ts_ns: int, payload: bytes) -> bytes:
    """Pack a complete VRU1 uplink packet (24-byte header + payload)."""
    return UplinkHeader(
        stream_kind=stream_kind,
        flags=flags,
        seq=seq,
        payload_len=len(payload),
        ts_ns=ts_ns,
    ).pack_frame(payload)


@dataclass(slots=True)
class CalibrationPacket:
    """Live optical/ATW calibration sent from PC host to Android client."""

    seq: int
    screen_ipd_mm: float
    zoom: float
    k1: float
    k2: float
    cam_ipd_mm: float
    render_fov_deg: float = 110.0
    view_fov_deg: float = 96.0
    ca_offset: float = 0.01
    action_flags: int = 0

    def pack(self) -> bytes:
        return CALIB_STRUCT.pack(
            CALIB_MAGIC,
            self.seq & 0xFFFFFFFF,
            self.screen_ipd_mm,
            self.zoom,
            self.k1,
            self.k2,
            self.cam_ipd_mm,
            self.render_fov_deg,
            self.view_fov_deg,
            self.ca_offset,
            self.action_flags & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> CalibrationPacket:
        if len(data) != CALIB_STRUCT.size:
            raise ValueError(f"Expected {CALIB_STRUCT.size} bytes, got {len(data)}")
        (
            magic,
            seq,
            screen_ipd_mm,
            zoom,
            k1,
            k2,
            cam_ipd_mm,
            render_fov_deg,
            view_fov_deg,
            ca_offset,
            action_flags,
        ) = CALIB_STRUCT.unpack(data)
        if magic != CALIB_MAGIC:
            raise ValueError(f"Invalid calib magic: 0x{magic:08x}")
        return cls(
            seq=seq,
            screen_ipd_mm=screen_ipd_mm,
            zoom=zoom,
            k1=k1,
            k2=k2,
            cam_ipd_mm=cam_ipd_mm,
            render_fov_deg=render_fov_deg,
            view_fov_deg=view_fov_deg,
            ca_offset=ca_offset,
            action_flags=action_flags,
        )


def quat_normalize(qw: float, qx: float, qy: float, qz: float) -> tuple[float, float, float, float]:
    """Return a unit quaternion, falling back to identity if norm is degenerate."""
    norm = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
    if norm < 1e-8 or not math.isfinite(norm):
        return (1.0, 0.0, 0.0, 0.0)
    inv = 1.0 / norm
    return (qw * inv, qx * inv, qy * inv, qz * inv)


def quat_to_rot_mat3(qw: float, qx: float, qy: float, qz: float) -> tuple[float, ...]:
    """Convert unit quaternion (w, x, y, z) to a 3x3 column-major rotation matrix (9 floats)."""
    w, x, y, z = quat_normalize(qw, qx, qy, qz)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    # Column-major 3x3: col0, col1, col2
    return (
        1.0 - 2.0 * (yy + zz),
        2.0 * (xy + wz),
        2.0 * (xz - wy),
        2.0 * (xy - wz),
        1.0 - 2.0 * (xx + zz),
        2.0 * (yz + wx),
        2.0 * (xz + wy),
        2.0 * (yz - wx),
        1.0 - 2.0 * (xx + yy),
    )


def quat_forward_angle_deg(qw: float, qx: float, qy: float, qz: float) -> float:
    """Return off-axis angle in degrees from world forward `(0, 0, -1)` (`0..180`)."""
    _, _, _, _, _, _, r02, r12, r22 = quat_to_rot_mat3(qw, qx, qy, qz)
    # Forward ray = -col2 = (-r02, -r12, -r22); dot with (0, 0, -1) = r22.
    dot = max(-1.0, min(1.0, r22))
    return math.degrees(math.acos(dot))


def quat_to_view_mat4(
    qw: float,
    qx: float,
    qy: float,
    qz: float,
    eye_offset_x: float = 0.0,
    eye_height_y: float = 1.65,
    pos_x: float = 0.0,
    pos_y: float = 0.0,
    pos_z: float = 0.0,
) -> tuple[float, ...]:
    """Build a 4x4 column-major OpenGL view matrix from head pose `(q, pos)`.

    World pose of the head center is at `(pos_x, eye_height_y + pos_y, pos_z)` rotated by R(q).
    The eye position in head-local coordinates is (eye_offset_x, 0, 0), so
    world->eye transform is: V = T(-eye_offset_x, 0, 0) * R^T * T(-hx, -hy, -hz).
    """
    r00, r10, r20, r01, r11, r21, r02, r12, r22 = quat_to_rot_mat3(qw, qx, qy, qz)
    hx = float(pos_x)
    hy = float(eye_height_y + pos_y)
    hz = float(pos_z)
    tx = -eye_offset_x - (r00 * hx + r10 * hy + r20 * hz)
    ty = -(r01 * hx + r11 * hy + r21 * hz)
    tz = -(r02 * hx + r12 * hy + r22 * hz)
    return (
        r00, r01, r02, 0.0,
        r10, r11, r12, 0.0,
        r20, r21, r22, 0.0,
        tx, ty, tz, 1.0,
    )
