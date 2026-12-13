"""Negotiated menu extension; legacy pose/video/calibration layouts remain unchanged."""
from __future__ import annotations

import json
import socket
import struct
import threading
from collections import deque
from typing import Any

from protocol import (
    CALIB_MAGIC,
    INPUT_MAGIC,
    POSE_MAGIC,
    SYNC_MAGIC,
    UPLINK_HEADER_BYTES,
    UPLINK_MAGIC,
    UPLINK_MAX_PAYLOAD_BYTES,
    UPLINK_STRUCT,
)

INPUT_ACTION_MENU_HELLO = 17
MENU_MAGIC = 0x314D5256  # VRM1
MENU_VERSION = 1
HEADER = struct.Struct("<IBBH")
MAX_PAYLOAD = 1016
HELLO, COMMAND, RESULT, STATE, TELEMETRY, CAPTURE, CATALOG, ASSET = range(1, 9)


def pack_message(kind: int, value: dict[str, Any]) -> bytes:
    payload = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("menu payload exceeds 1016 bytes")
    return HEADER.pack(MENU_MAGIC, MENU_VERSION, kind, len(payload)) + payload


class MessageReader:
    """Incremental framing supporting arbitrarily split/coalesced legacy and menu packets."""
    def __init__(self, from_phone: bool = True):
        self.buffer = bytearray()
        self.from_phone = from_phone

    def feed(self, data: bytes) -> list[tuple[int, bytes | dict[str, Any]]]:
        self.buffer.extend(data)
        out = []
        while len(self.buffer) >= 4:
            magic = struct.unpack_from("<I", self.buffer)[0]
            if magic == MENU_MAGIC:
                if len(self.buffer) < HEADER.size:
                    break
                _, version, kind, length = HEADER.unpack_from(self.buffer)
                if version != MENU_VERSION or length > MAX_PAYLOAD:
                    raise ValueError("unsupported menu frame")
                size = HEADER.size + length
                if len(self.buffer) < size:
                    break
                value = json.loads(self.buffer[HEADER.size:size], parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
                if not isinstance(value, dict):
                    raise ValueError("menu payload must be an object")
                out.append((kind, value))
            elif magic == SYNC_MAGIC:
                size = 32
                if len(self.buffer) < size:
                    break
                out.append((SYNC_MAGIC, bytes(self.buffer[:size])))
            elif magic == UPLINK_MAGIC:
                if not self.from_phone:
                    raise ValueError("VRU1 uplink is only accepted when from_phone=True")
                if len(self.buffer) < UPLINK_HEADER_BYTES:
                    break
                _, stream_kind, flags, seq, payload_len, ts_ns = UPLINK_STRUCT.unpack_from(self.buffer)
                if payload_len > UPLINK_MAX_PAYLOAD_BYTES:
                    raise ValueError(f"uplink payload exceeds {UPLINK_MAX_PAYLOAD_BYTES} bytes: {payload_len}")
                size = UPLINK_HEADER_BYTES + payload_len
                if len(self.buffer) < size:
                    break
                out.append((UPLINK_MAGIC, (stream_kind, flags, seq, ts_ns, bytes(self.buffer[UPLINK_HEADER_BYTES:size]))))
            else:
                expected = (POSE_MAGIC, INPUT_MAGIC) if self.from_phone else (CALIB_MAGIC,)
                if magic not in expected:
                    raise ValueError(f"unknown control magic {magic:x}")
                size = 32 if self.from_phone else 44
                if len(self.buffer) < size:
                    break
                out.append((magic, bytes(self.buffer[:size])))
            del self.buffer[:size]
        return out


class ControlChannel:
    """One writer for calibration, state and assets; slow peers never block pose ingestion."""
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._cv = threading.Condition()
        self._high: deque[bytes] = deque()
        self._low: deque[bytes] = deque()
        self.closed = False
        self.thread = threading.Thread(target=self._write, name="ControlWriter", daemon=True)
        self.thread.start()

    def __getattr__(self, name: str):
        return getattr(self.sock, name)

    def sendall(self, data: bytes):
        self.enqueue(data)

    def enqueue(self, data: bytes, low: bool = False) -> bool:
        with self._cv:
            if self.closed:
                raise OSError("control channel closed")
            target = self._low if low else self._high
            if len(target) >= (512 if low else 128):
                if low:
                    return False
                self.close()
                raise OSError("control peer is not reading")
            target.append(data)
            self._cv.notify()
            return True

    def message(self, kind: int, value: dict[str, Any], low: bool = False):
        return self.enqueue(pack_message(kind, value), low)

    def _write(self):
        try:
            while True:
                with self._cv:
                    self._cv.wait_for(lambda: self.closed or self._high or self._low)
                    if self.closed:
                        return
                    data = (self._high if self._high else self._low).popleft()
                self.sock.sendall(data)
        except OSError:
            self.close()

    def close(self):
        with self._cv:
            self.closed = True
            self._high.clear()
            self._low.clear()
            self._cv.notify_all()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
