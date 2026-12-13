"""Phase 13 M2A unit tests: IMA-ADPCM mono decode, WhisperCppEngine, intent router, and VoiceUplinkSession."""

from __future__ import annotations

import math
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from menu_protocol import MessageReader  # noqa: E402
from protocol import (  # noqa: E402
    UPLINK_FLAG_END,
    UPLINK_FLAG_PTT,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_KIND_MIC_ADPCM,
    UPLINK_KIND_MIC_PCM16,
    UPLINK_MAGIC,
    pack_uplink_frame,
)
from voice_whisper import (  # noqa: E402
    VOICE_SAMPLE_RATE,
    VoiceIntent,
    VoiceUplinkSession,
    WhisperCppEngine,
    decode_ima_adpcm_mono,
    encode_ima_adpcm_mono,
    normalize_spoken_url,
    parse_voice_intent,
)


def _make_sine_pcm16(freq_hz: float = 440.0, num_samples: int = 640, amp: float = 14000.0) -> bytes:
    t = np.arange(num_samples, dtype=np.float64) / float(VOICE_SAMPLE_RATE)
    samples = np.rint(np.sin(2.0 * math.pi * freq_hz * t) * amp).clip(-32768, 32767).astype("<i2")
    return samples.tobytes()


def test_ima_adpcm_mono_roundtrip_and_malformed_inputs() -> None:
    pcm = _make_sine_pcm16(freq_hz=520.0, num_samples=640, amp=16000.0)
    encoded = encode_ima_adpcm_mono(pcm)
    assert len(encoded) == 4 + 320  # 4B <hBB header + 640 nibbles (320B)

    decoded = decode_ima_adpcm_mono(encoded)
    assert len(decoded) == len(pcm)

    orig = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    rec = np.frombuffer(decoded, dtype="<i2").astype(np.float64)
    corr = float(np.corrcoef(orig, rec)[0, 1])
    rmse = float(np.sqrt(np.mean((orig - rec) ** 2))) / 32768.0
    assert corr > 0.99
    assert rmse < 0.03

    # Full-scale clamp & silence stability
    silence = b"\x00\x00" * 160
    dec_silence = decode_ima_adpcm_mono(encode_ima_adpcm_mono(silence))
    assert len(dec_silence) == len(silence)
    assert int(np.max(np.abs(np.frombuffer(dec_silence, dtype="<i2")))) < 32

    # Short / malformed / out-of-range step_idx payloads must not raise
    assert decode_ima_adpcm_mono(b"") == b""
    assert decode_ima_adpcm_mono(b"\x01\x02\x03") == b""
    assert decode_ima_adpcm_mono(struct.pack("<hBB", 0, 0, 0)) == b""
    assert decode_ima_adpcm_mono(None) == b""  # type: ignore[arg-type]

    bad_idx_pkt = struct.pack("<hBB", 1234, 255, 0) + b"\x7f\x80\x0f\xf0"
    dec_bad_idx = decode_ima_adpcm_mono(bad_idx_pkt)
    assert len(dec_bad_idx) == 4 * 2 * 2  # 4 bytes -> 8 samples -> 16 bytes


def test_whisper_engine_missing_binary_graceful_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("T8VR_WHISPER_BIN", raising=False)
    monkeypatch.delenv("T8VR_WHISPER_MODEL", raising=False)
    monkeypatch.setattr("voice_whisper.shutil.which", lambda _name: None)

    eng = WhisperCppEngine(base_dir=tmp_path)
    assert eng.available is False
    assert eng.bin_path is None
    assert eng.model_path is None
    assert eng.transcribe_pcm16(_make_sine_pcm16()) == ""

    # Explicit non-existent paths also stay cleanly unavailable
    eng2 = WhisperCppEngine(
        bin_path=tmp_path / "missing.exe",
        model_path=tmp_path / "missing.bin",
        base_dir=tmp_path,
    )
    assert eng2.available is False
    assert eng2.transcribe_pcm16(_make_sine_pcm16()) == ""


def test_whisper_engine_lookup_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("T8VR_WHISPER_BIN", raising=False)
    monkeypatch.delenv("T8VR_WHISPER_MODEL", raising=False)
    monkeypatch.setattr("voice_whisper.shutil.which", lambda name: str(tmp_path / f"path_{name}.exe") if name == "whisper" else None)

    bin_dir = tmp_path / "bin"
    models_dir = tmp_path / "models"
    bin_dir.mkdir()
    models_dir.mkdir()
    local_bin = bin_dir / "whisper-cli.exe"
    local_bin.write_bytes(b"bin")
    local_model = models_dir / "ggml-tiny.en.bin"
    local_model.write_bytes(b"model")

    # 1) Local pc-host/bin + pc-host/models auto-discovery
    eng_local = WhisperCppEngine(base_dir=tmp_path)
    assert eng_local.available is True
    assert eng_local.bin_path == str(local_bin)
    assert eng_local.model_path == str(local_model)

    # 2) Env vars override local bin/models
    env_bin = tmp_path / "env_whisper.exe"
    env_model = tmp_path / "env_model.bin"
    env_bin.write_bytes(b"envbin")
    env_model.write_bytes(b"envmodel")
    monkeypatch.setenv("T8VR_WHISPER_BIN", str(env_bin))
    monkeypatch.setenv("T8VR_WHISPER_MODEL", str(env_model))

    eng_env = WhisperCppEngine(base_dir=tmp_path)
    assert eng_env.bin_path == str(env_bin)
    assert eng_env.model_path == str(env_model)

    # 3) Explicit args override env vars
    exp_bin = tmp_path / "explicit.exe"
    exp_model = tmp_path / "explicit.bin"
    exp_bin.write_bytes(b"expbin")
    exp_model.write_bytes(b"expmodel")

    eng_exp = WhisperCppEngine(bin_path=exp_bin, model_path=exp_model, base_dir=tmp_path)
    assert eng_exp.bin_path == str(exp_bin)
    assert eng_exp.model_path == str(exp_model)


def test_whisper_engine_mock_subprocess_transcription(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_bin = tmp_path / "whisper-cli.exe"
    fake_model = tmp_path / "ggml-tiny.en.bin"
    fake_bin.write_bytes(b"")
    fake_model.write_bytes(b"")

    captured: dict[str, Any] = {}
    wav_checked: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        wav_path = cmd[cmd.index("-f") + 1]
        wav_checked["path"] = wav_path
        with wave.open(wav_path, "rb") as wf:
            wav_checked["channels"] = wf.getnchannels()
            wav_checked["sampwidth"] = wf.getsampwidth()
            wav_checked["rate"] = wf.getframerate()
            wav_checked["frames"] = wf.getnframes()
        return subprocess.CompletedProcess(cmd, 0, stdout="  open media \n", stderr="")

    monkeypatch.setattr("voice_whisper.subprocess.run", fake_run)

    eng = WhisperCppEngine(bin_path=fake_bin, model_path=fake_model)
    pcm = _make_sine_pcm16(num_samples=800)
    text = eng.transcribe_pcm16(pcm)

    assert text == "open media"
    cmd = captured["cmd"]
    assert cmd[0] == str(fake_bin)
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == str(fake_model)
    assert "--no-timestamps" in cmd
    assert "-l" in cmd and cmd[cmd.index("-l") + 1] == "en"
    assert "-nt" in cmd
    assert captured["kwargs"]["timeout"] == 8.0
    if os.name == "nt":
        assert captured["kwargs"]["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert wav_checked["channels"] == 1
    assert wav_checked["sampwidth"] == 2
    assert wav_checked["rate"] == 16000
    assert wav_checked["frames"] == 800
    assert not Path(wav_checked["path"]).exists()

    # Blank token / error / timeout all return "" cleanly
    monkeypatch.setattr(
        "voice_whisper.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=" [BLANK_AUDIO] \n", stderr=""),
    )
    assert eng.transcribe_pcm16(pcm) == ""

    monkeypatch.setattr(
        "voice_whisper.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="err", stderr="fail"),
    )
    assert eng.transcribe_pcm16(pcm) == ""

    def raise_timeout(cmd: list[str], **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd, 8.0)

    monkeypatch.setattr("voice_whisper.subprocess.run", raise_timeout)
    assert eng.transcribe_pcm16(pcm) == ""


@pytest.mark.parametrize(
    ("phrase", "kind", "action", "value", "ui_action"),
    [
        ("recenter", "shell", "recenter", None, "recenter"),
        ("Recenter view.", "shell", "recenter", None, "recenter"),
        ("center view", "shell", "recenter", None, "recenter"),
        ("open media", "shell", "open_media", None, "open_media"),
        ("Media Library!", "shell", "open_media", None, "open_media"),
        ("open apps", "shell", "open_apps", None, "open_apps"),
        ("app library", "shell", "open_apps", None, "open_apps"),
        ("open windows", "shell", "open_windows", None, "open_windows"),
        ("windows", "shell", "open_windows", None, "open_windows"),
        ("open desktop", "shell", "mode", "desktop", ""),
        ("desktop", "shell", "mode", "desktop", ""),
        ("theater on", "shell", "theater", True, ""),
        ("lights off", "shell", "theater", True, ""),
        ("theater off", "shell", "theater", False, ""),
        ("lights on", "shell", "theater", False, ""),
        ("play", "shell", "play_toggle", None, ""),
        ("resume", "shell", "play_toggle", None, ""),
        ("pause", "shell", "play_toggle", None, ""),
        ("play pause", "shell", "play_toggle", None, ""),
        ("peek on", "shell", "peek", True, "peek_on"),
        ("passthrough on", "shell", "peek", True, "peek_on"),
        ("peek off", "shell", "peek", False, "peek_off"),
        ("passthrough off", "shell", "peek", False, "peek_off"),
        ("click", "shell", "click", None, ""),
        ("select", "shell", "click", None, ""),
    ],
)
def test_parse_voice_intent_all_shell_commands(
    phrase: str,
    kind: str,
    action: str,
    value: Any,
    ui_action: str,
) -> None:
    intent = parse_voice_intent(phrase)
    assert intent.kind == kind
    assert intent.action == action
    assert intent.value == value
    assert intent.ui_action == ui_action


def test_parse_voice_intent_search_url_type_and_fallbacks() -> None:
    assert parse_voice_intent("") == VoiceIntent(kind="none", raw_text="")
    assert parse_voice_intent("   ...  ") == VoiceIntent(kind="none", raw_text="   ...  ")

    # Search command
    s1 = parse_voice_intent("Search lo-fi VR beats.")
    assert s1.kind == "search"
    assert s1.query == "lo-fi VR beats"
    assert s1.ui_action == "search"

    # URL normalization & parsing
    assert normalize_spoken_url("example dot com") == "https://example.com"
    assert normalize_spoken_url("docs dot python dot org slash 3") == "https://docs.python.org/3"
    assert normalize_spoken_url("http colon slash slash localhost colon 8080 slash api") == "http://localhost:8080/api"

    u1 = parse_voice_intent("open example dot com")
    assert u1.kind == "url"
    assert u1.text == "https://example.com"

    u2 = parse_voice_intent("Go to https://github.com/openai.")
    assert u2.kind == "url"
    assert u2.text == "https://github.com/openai"

    u3 = parse_voice_intent("go to docs dot python dot org slash 3 slash library")
    assert u3.kind == "url"
    assert u3.text == "https://docs.python.org/3/library"

    # Non-URL "open ..." phrase must NOT become a URL
    non_url = parse_voice_intent("open the front door")
    assert non_url.kind == "dictation"
    assert non_url.text == "open the front door"

    # Explicit "type <text>"
    t1 = parse_voice_intent("Type Hello VR World")
    assert t1.kind == "dictation"
    assert t1.text == "Hello VR World"

    # Fallback when not a shell command
    f_dict = parse_voice_intent("meeting notes at 3pm", kb_active=True, search_active=False)
    assert f_dict.kind == "dictation"
    assert f_dict.text == "meeting notes at 3pm"

    f_search = parse_voice_intent("interstellar soundtrack.", kb_active=True, search_active=True)
    assert f_search.kind == "search"
    assert f_search.query == "interstellar soundtrack"
    assert f_search.ui_action == "search"


def test_voice_uplink_session_vru1_accumulation_cap_and_inject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("T8VR_WHISPER_BIN", raising=False)
    monkeypatch.delenv("T8VR_WHISPER_MODEL", raising=False)
    monkeypatch.setattr("voice_whisper.shutil.which", lambda _name: None)

    missing_engine = WhisperCppEngine(base_dir=tmp_path)

    # 1) Unavailable backend initially, switches to fallback upon inject_text
    bare_session = VoiceUplinkSession(engine=missing_engine)
    assert bare_session.backend_name == "unavailable"
    assert bare_session.seq == 0

    inj1 = bare_session.inject_text("open windows")
    assert inj1.kind == "shell"
    assert inj1.action == "open_windows"
    assert inj1.ui_action == "open_windows"
    assert bare_session.backend_name == "fallback"
    assert bare_session.seq == 1
    assert bare_session.last_text == "open windows"

    # Blank inject_text does not increment seq
    inj_blank = bare_session.inject_text("   ")
    assert inj_blank.kind == "none"
    assert bare_session.seq == 1

    inj2 = bare_session.inject_text("ambient jazz", search_active=True)
    assert inj2.kind == "search"
    assert inj2.query == "ambient jazz"
    assert bare_session.seq == 2
    snap = bare_session.snapshot()
    assert snap == {
        "backend": "fallback",
        "seq": 2,
        "lastText": "ambient jazz",
        "uiAction": "search",
        "searchQuery": "ambient jazz",
    }

    # 2) VRU1 framing -> MessageReader -> VoiceUplinkSession (ADPCM + PCM16)
    seen_pcm_lengths: list[int] = []

    def mock_transcribe(pcm_bytes: bytes) -> str:
        seen_pcm_lengths.append(len(pcm_bytes))
        return "peek on" if len(seen_pcm_lengths) == 1 else "hello headset"

    session = VoiceUplinkSession(engine=missing_engine, transcriber=mock_transcribe, max_utterance_sec=1.0)
    assert session.backend_name == "fallback"

    pcm_chunk_1 = _make_sine_pcm16(freq_hz=300.0, num_samples=640)
    pcm_chunk_2 = _make_sine_pcm16(freq_hz=500.0, num_samples=640)
    adpcm_1 = encode_ima_adpcm_mono(pcm_chunk_1)
    adpcm_2 = encode_ima_adpcm_mono(pcm_chunk_2)

    wire = (
        pack_uplink_frame(UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT, seq=1, ts_ns=1000, payload=adpcm_1)
        + pack_uplink_frame(UPLINK_KIND_CAM_JPEG, 0, seq=2, ts_ns=1500, payload=b"\xff\xd8\xff\xd9")
        + pack_uplink_frame(UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT | UPLINK_FLAG_END, seq=3, ts_ns=2000, payload=adpcm_2)
    )
    reader = MessageReader(from_phone=True)
    events = reader.feed(wire)
    assert len(events) == 3

    intents = []
    for magic, raw_pkt in events:
        assert magic == UPLINK_MAGIC
        kind, flags, seq, ts_ns, payload = raw_pkt  # type: ignore[misc]
        res = session.feed_frame(kind, flags, seq, ts_ns, payload)
        if res is not None:
            intents.append(res)

    assert len(intents) == 1
    assert intents[0].kind == "shell"
    assert intents[0].action == "peek"
    assert intents[0].value is True
    assert intents[0].ui_action == "peek_on"
    assert seen_pcm_lengths == [len(pcm_chunk_1) + len(pcm_chunk_2)]
    assert session.buffered_bytes == 0
    assert session.seq == 1
    assert session.last_text == "peek on"

    # 3) PCM16 chunks + trailing empty END packet + max_utterance_sec cap (1.0s = 32000B)
    big_pcm = _make_sine_pcm16(num_samples=20000)  # 40000B > 32000B cap
    assert session.feed_uplink(UPLINK_KIND_MIC_PCM16, UPLINK_FLAG_PTT, big_pcm[:20000]) is None
    assert session.feed_uplink(UPLINK_KIND_MIC_PCM16, UPLINK_FLAG_PTT, big_pcm[20000:]) is None
    assert session.buffered_bytes == 32000  # capped cleanly, no OOM

    flushed = session.feed_uplink(UPLINK_KIND_MIC_PCM16, UPLINK_FLAG_END, b"", kb_active=True)
    assert flushed is not None
    assert flushed.kind == "dictation"
    assert flushed.text == "hello headset"
    assert seen_pcm_lengths[-1] == 32000
    assert session.seq == 2
    assert session.buffered_bytes == 0

    # 4) WhisperCppEngine available sets backend_name == "whisper_cpp"
    fake_bin = tmp_path / "whisper-cli.exe"
    fake_model = tmp_path / "ggml-tiny.en.bin"
    fake_bin.write_bytes(b"")
    fake_model.write_bytes(b"")
    avail_session = VoiceUplinkSession(engine=WhisperCppEngine(bin_path=fake_bin, model_path=fake_model))
    assert avail_session.backend_name == "whisper_cpp"
    avail_session.reset()
    assert avail_session.buffered_bytes == 0
