"""OpenTrack 6DoF UDP head-tracking bridge for cockpit sims and non-SteamVR 3D PC games."""

from __future__ import annotations

import math
import socket
import struct

from protocol import quat_to_rot_mat3

# OpenTrack UDP packet format: 6 little-endian IEEE 754 doubles (48 bytes)
# [x_cm, y_cm, z_cm, yaw_deg, pitch_deg, roll_deg]
OPENTRACK_STRUCT = struct.Struct("<6d")


def quat_to_opentrack_euler_deg(qw: float, qx: float, qy: float, qz: float) -> tuple[float, float, float]:
    """Convert head-to-world quaternion into OpenTrack `(yaw_deg, pitch_deg, roll_deg)`."""
    r00, r10, r20, r01, r11, r21, r02, r12, r22 = quat_to_rot_mat3(qw, qx, qy, qz)
    # Local forward in OpenGL head space is (0, 0, -1) -> world forward is -col2 = (-r02, -r12, -r22).
    fx = -r02
    fy = max(-1.0, min(1.0, -r12))
    fz = -r22

    # Looking right (+X) yields positive yaw; looking left (-X) yields negative yaw.
    yaw_deg = math.degrees(math.atan2(fx, -fz))
    pitch_deg = math.degrees(math.asin(fy))
    # Tilting right ear down makes local +X right vector dip (-Y -> r10 < 0).
    roll_deg = math.degrees(math.atan2(-r10, r11))
    return (yaw_deg, pitch_deg, roll_deg)


class OpenTrackSender:
    """Streams real-time 3DoF orientation to OpenTrack or compatible sim listeners over UDP."""

    def __init__(self, host: str = "127.0.0.1", port: int = 4242, enabled: bool = False) -> None:
        self.host = host
        self.port = port
        self.enabled = enabled
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.packets_sent = 0

    def send_quat(
        self,
        qw: float,
        qx: float,
        qy: float,
        qz: float,
        pos_x_m: float = 0.0,
        pos_y_m: float = 0.0,
        pos_z_m: float = 0.0,
    ) -> bytes | None:
        if not self.enabled:
            return None
        yaw, pitch, roll = quat_to_opentrack_euler_deg(qw, qx, qy, qz)
        pkt = OPENTRACK_STRUCT.pack(
            pos_x_m * 100.0,
            pos_y_m * 100.0,
            pos_z_m * 100.0,
            yaw,
            pitch,
            roll,
        )
        try:
            self._sock.sendto(pkt, (self.host, self.port))
            self.packets_sent += 1
        except OSError:
            pass
        return pkt

    def toggle(self) -> bool:
        self.enabled = not self.enabled
        return self.enabled

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
