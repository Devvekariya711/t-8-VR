"""Phase 13 M1 unit tests: VRU1 uplink wire framing, MessageReader validation, and Unicode text input."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController  # noqa: E402
from menu_protocol import COMMAND, MessageReader, pack_message  # noqa: E402
from protocol import (  # noqa: E402
    INPUT_ACTION_RECENTER,
    POSE_MAGIC,
    SYNC_MAGIC,
    UPLINK_FLAG_DIM,
    UPLINK_FLAG_END,
    UPLINK_FLAG_PTT,
    UPLINK_HEADER_BYTES,
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_KIND_MIC_ADPCM,
    UPLINK_KIND_MIC_PCM16,
    UPLINK_MAGIC,
    UPLINK_MAX_PAYLOAD_BYTES,
    UPLINK_STRUCT,
    ClockSyncPacket,
    InputPacket,
    PosePacket,
    UplinkHeader,
    pack_uplink_frame,
)


class _DummyUnicodeBackend:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def get_screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def get_cursor_pos(self) -> tuple[int, int]:
        return (960, 540)

    def move_cursor(self, x: int, y: int) -> None:
        pass

    def left_click(self, x: int, y: int) -> None:
        pass

    def right_click(self, x: int, y: int) -> None:
        pass

    def double_click(self, x: int, y: int) -> None:
        pass

    def scroll(self, delta_ticks: float) -> None:
        pass

    def tap_vk(self, vk_code: int) -> None:
        pass

    def send_unicode_text(self, text: str) -> None:
        self.texts.append(text)

    def tap_hotkey(self, *vk_codes: int) -> None:
        pass


def test_vru1_constants_and_header_roundtrip() -> None:
    assert UPLINK_MAGIC == 0x31555256
    assert UPLINK_HEADER_BYTES == 24 == UPLINK_STRUCT.size
    assert UPLINK_MAX_PAYLOAD_BYTES == 65536
    assert (UPLINK_KIND_MIC_PCM16, UPLINK_KIND_MIC_ADPCM, UPLINK_KIND_CAM_GRAY8, UPLINK_KIND_CAM_JPEG) == (1, 2, 3, 4)
    assert (UPLINK_FLAG_END, UPLINK_FLAG_PTT, UPLINK_FLAG_DIM) == (1, 2, 4)

    for kind, flags, payload in (
        (UPLINK_KIND_MIC_PCM16, UPLINK_FLAG_PTT, b"\x01\x02" * 320),
        (UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT | UPLINK_FLAG_END, b"\xaa" * 324),
        (UPLINK_KIND_CAM_GRAY8, UPLINK_FLAG_DIM, b"\xa0\x00\x78\x00" + b"\x10" * 16),
        (UPLINK_KIND_CAM_JPEG, 0, b"\xff\xd8\xff\xd9"),
        (UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_END, b""),
        (UPLINK_KIND_CAM_JPEG, 0, b"\x7f" * UPLINK_MAX_PAYLOAD_BYTES),
    ):
        ts_ns = 987_654_321_123_456
        hdr = UplinkHeader(stream_kind=kind, flags=flags, seq=42, payload_len=len(payload), ts_ns=ts_ns)
        raw_hdr = hdr.pack()
        assert len(raw_hdr) == UPLINK_HEADER_BYTES
        assert UplinkHeader.unpack(raw_hdr) == hdr

        frame = pack_uplink_frame(kind, flags, seq=42, ts_ns=ts_ns, payload=payload)
        assert len(frame) == UPLINK_HEADER_BYTES + len(payload)
        assert frame[:UPLINK_HEADER_BYTES] == raw_hdr
        assert frame[UPLINK_HEADER_BYTES:] == payload


def test_vru1_header_rejects_bad_magic_size_and_oversize() -> None:
    with pytest.raises(ValueError):
        UplinkHeader.unpack(b"\x00" * 12)
    with pytest.raises(ValueError):
        UplinkHeader.unpack(b"\x00" * UPLINK_HEADER_BYTES)
    oversized_hdr = UPLINK_STRUCT.pack(
        UPLINK_MAGIC, UPLINK_KIND_CAM_JPEG, 0, 1, UPLINK_MAX_PAYLOAD_BYTES + 1, 100
    )
    with pytest.raises(ValueError):
        UplinkHeader.unpack(oversized_hdr)
    with pytest.raises(ValueError):
        UplinkHeader(
            stream_kind=UPLINK_KIND_CAM_JPEG,
            flags=0,
            seq=1,
            payload_len=UPLINK_MAX_PAYLOAD_BYTES + 1,
            ts_ns=100,
        ).pack()


def test_message_reader_vru1_split_coalesced_and_from_phone_enforcement() -> None:
    pose_pkt = PosePacket(seq_id=10, client_ts_ns=111, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack()
    in_pkt = InputPacket(seq_id=11, action=INPUT_ACTION_RECENTER, client_ts_ns=222).pack()
    sync_pkt = ClockSyncPacket(seq=3, t1_client_ns=333).pack()
    menu_pkt = pack_message(COMMAND, {"id": 1, "action": "voice_mode", "value": "ptt"})
    mic_payload = b"\x11\x22\x33\x44" * 81
    cam_payload = b"\xff\xd8" + b"\x55" * 1024 + b"\xff\xd9"
    vru_mic = pack_uplink_frame(
        UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT | UPLINK_FLAG_END, seq=77, ts_ns=444_555_666, payload=mic_payload
    )
    vru_cam = pack_uplink_frame(
        UPLINK_KIND_CAM_JPEG, UPLINK_FLAG_DIM, seq=78, ts_ns=444_777_888, payload=cam_payload
    )

    stream = pose_pkt + vru_mic + menu_pkt + in_pkt + vru_cam + sync_pkt
    reader = MessageReader(from_phone=True)
    parsed: list[tuple[int, object]] = []
    # Split across awkward boundaries (including mid-24B header and mid-payload)
    for off in range(0, len(stream), 13):
        parsed.extend(reader.feed(stream[off : off + 13]))

    assert len(parsed) == 6
    assert parsed[0][0] == POSE_MAGIC
    assert parsed[1] == (
        UPLINK_MAGIC,
        (UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT | UPLINK_FLAG_END, 77, 444_555_666, mic_payload),
    )
    assert parsed[2] == (COMMAND, {"id": 1, "action": "voice_mode", "value": "ptt"})
    assert parsed[3][0] == 0x31495256  # VRI1
    assert parsed[4] == (
        UPLINK_MAGIC,
        (UPLINK_KIND_CAM_JPEG, UPLINK_FLAG_DIM, 78, 444_777_888, cam_payload),
    )
    assert parsed[5][0] == SYNC_MAGIC

    # Strictly reject VRU1 when from_phone=False
    host_reader = MessageReader(from_phone=False)
    with pytest.raises(ValueError):
        host_reader.feed(vru_mic)

    # Reject VRU1 payloads > 65536 bytes immediately upon reading header
    bad_len_hdr = UPLINK_STRUCT.pack(
        UPLINK_MAGIC, UPLINK_KIND_CAM_JPEG, 0, 99, UPLINK_MAX_PAYLOAD_BYTES + 1, 1000
    )
    bad_reader = MessageReader(from_phone=True)
    with pytest.raises(ValueError):
        bad_reader.feed(bad_len_hdr)

    # Reject unknown magic
    unk_reader = MessageReader(from_phone=True)
    with pytest.raises(ValueError):
        unk_reader.feed(struct.pack("<I", 0xDEADBEEF))


def test_gaze_controller_send_unicode_text_delegates_and_validates() -> None:
    backend = _DummyUnicodeBackend()
    gaze = GazeMouseController(backend=backend, enabled=False)

    assert gaze.send_unicode_text("open youtube") is True
    assert gaze.send_unicode_text("café 日本語 🚀") is True
    assert gaze.send_unicode_text("") is False
    assert gaze.send_unicode_text("bad\ud800surrogate") is False
    assert backend.texts == ["open youtube", "café 日本語 🚀"]
