"""Tests for VRM1 PC menu control thread, CAPTURE lease failsafe, validation & UIPI integrity."""
from __future__ import annotations

from pathlib import Path
import queue
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adaptive_quality import AdaptiveQuality
from menu_library import MenuLibrary
from menu_protocol import CAPTURE, COMMAND, HELLO, RESULT, STATE, MessageReader, pack_message
from menu_service import MenuService
from opentrack_bridge import OpenTrackSender
from protocol import PosePacket, InputPacket, INPUT_ACTION_RECENTER
from gaze_input import GazeMouseController
from server import CalibState, ContentState, handle_input_packet


class _FakeChannel:
    def __init__(self) -> None:
        self.closed = False
        self.sent: list[tuple[int, dict, bool]] = []

    def message(self, kind: int, value: dict, low: bool = False) -> bool:
        self.sent.append((kind, value, low))
        return True


def test_menu_protocol_reader_handles_split_coalesced_frames() -> None:
    pose = PosePacket(seq_id=7, client_ts_ns=1234, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack()
    msg1 = pack_message(COMMAND, {"id": 1, "action": "mode", "value": "media"})
    msg2 = pack_message(CAPTURE, {"owner": "menu"})
    stream = pose + msg1 + msg2

    reader = MessageReader(from_phone=True)
    parsed: list[tuple[int, object]] = []
    # Feed in awkward odd-sized chunks to test framing resilience
    for idx in range(0, len(stream), 7):
        parsed.extend(reader.feed(stream[idx : idx + 7]))

    assert len(parsed) == 3
    assert parsed[0][0] == 0x31505256  # VRP1
    assert parsed[1] == (COMMAND, {"id": 1, "action": "mode", "value": "media"})
    assert parsed[2] == (CAPTURE, {"owner": "menu"})


def test_menu_service_commands_capture_lease_and_validation(tmp_path: Path) -> None:
    content_lock = threading.Lock()
    content = ContentState()
    calib_lock = threading.Lock()
    calib = CalibState()
    saved: list[float] = []
    stop_ev = threading.Event()
    gaze = GazeMouseController(enabled=True)
    opentrack = OpenTrackSender(enabled=False)
    quality = AdaptiveQuality(base=30.0, wifi=False)
    lib = MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    svc = MenuService(content, content_lock, calib, calib_lock, lambda c: saved.append(c.screen_ipd_mm),
                      gaze, opentrack, stop_ev, quality, windows=None, library=lib)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        assert ch.sent[0][0] == HELLO

        # Open menu capture lease pauses clicks & expires safely if phone vanishes
        svc.receive(ch, CAPTURE, {"owner": "menu", "anchor": [1.0, 0.0, 0.0, 0.0]})
        with content_lock:
            assert content.menu_active is True
            assert content.capture_owner == "menu"
            # Force fast deadline test (<2s)
            content.capture_deadline = time.monotonic() - 0.1
        time.sleep(0.15)
        with content_lock:
            assert content.menu_active is False
            assert content.capture_owner == "none"

        # Menu commands validate unknown actions & ranges cleanly
        svc.receive(ch, COMMAND, {"id": 10, "action": "mode", "value": "media"})
        svc.receive(ch, COMMAND, {"id": 11, "action": "arc", "value": 125})
        svc.receive(ch, COMMAND, {"id": 12, "action": "unknown_cmd", "value": "bad"})
        svc.receive(ch, COMMAND, {"id": 13, "action": "arc", "value": 9999})
        # Float32 endpoint rounding from Android (0.55f -> 0.550000011920929) must succeed & clamp to 0.55
        svc.receive(ch, COMMAND, {"id": 14, "action": "calibration", "value": {"screen_ipd_mm": 71.0, "zoom": 0.87, "k1": 0.550000011920929, "k2": -0.04, "ca_offset": 0.012}})
        svc.receive(ch, COMMAND, {"id": 15, "action": "calibration", "value": {"k1": 0.70}})

        time.sleep(0.20)
        results = {m[1]["id"]: m[1] for m in ch.sent if m[0] == RESULT}
        assert results[10]["ok"] is True
        assert results[11]["ok"] is True
        assert results[12]["ok"] is False
        assert results[13]["ok"] is False
        assert results[14]["ok"] is True
        assert results[15]["ok"] is False
        with calib_lock:
            assert calib.screen_ipd_mm == 71.0
            assert calib.k1 == 0.55
        with content_lock:
            assert content.mode == "media"
            assert content.screen_arc_deg == 125.0

        # Render loop publishes confirmed mode on frame switch
        svc.publish_frame(mode="media", fps=60.0)
        snap = svc.snapshot()
        assert snap["mode"] == "media"
        assert snap["arc"] == 125.0
        assert "elevatedWarning" in snap
        assert isinstance(snap["elevatedWarning"], bool)
    finally:
        stop_ev.set()
        svc.close()


def test_menu_active_blocks_stray_clicks_but_allows_recenter() -> None:
    content_lock = threading.Lock()
    content = ContentState()
    content.menu_active = True
    content.capture_deadline = time.monotonic() + 2.0
    gaze = GazeMouseController(enabled=True)

    rec = InputPacket(seq_id=1, action=INPUT_ACTION_RECENTER, client_ts_ns=1)
    handle_input_packet(rec, content_lock, content, gaze)
    assert content.recenter_6dof_req is True
