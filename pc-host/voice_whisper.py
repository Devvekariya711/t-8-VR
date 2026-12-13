"""Phase 13.1 PC Voice Whisper engine, IMA-ADPCM mono decoder, and intent router."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from protocol import (
    UPLINK_FLAG_END,
    UPLINK_KIND_MIC_ADPCM,
    UPLINK_KIND_MIC_PCM16,
)

VOICE_SAMPLE_RATE = 16000
DEFAULT_MAX_UTTERANCE_SEC = 15.0
DEFAULT_WHISPER_TIMEOUT_S = 8.0

_IMA_INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)
_IMA_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)

_BLANK_MARKER_RE = re.compile(
    r"^(?:\[(?:blank_audio|silence|no\s*audio|inaudible|music)\]|\((?:silence|blank\s*audio)\))$",
    re.IGNORECASE,
)
_URL_HOST_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+(?::\d{1,5})?$|^localhost(?::\d{1,5})?$", re.IGNORECASE)
_SPOKEN_DOT_RE = re.compile(r"\s*\bdot\b\s*", re.IGNORECASE)
_SPOKEN_SLASH_RE = re.compile(r"\s*\bslash\b\s*", re.IGNORECASE)
_SPOKEN_COLON_RE = re.compile(r"\s*\bcolon\b\s*", re.IGNORECASE)
_SPOKEN_HYPHEN_RE = re.compile(r"\s*\b(?:hyphen|dash)\b\s*", re.IGNORECASE)
_SPOKEN_UNDERSCORE_RE = re.compile(r"\s*\bunderscore\b\s*", re.IGNORECASE)
_SPOKEN_HTTPS_RE = re.compile(r"\bhttps\s+colon\s+slash\s+slash\b\s*", re.IGNORECASE)
_SPOKEN_HTTP_RE = re.compile(r"\bhttp\s+colon\s+slash\s+slash\b\s*", re.IGNORECASE)


def _decode_ima_nibble(nibble: int, pred: int, step_idx: int) -> tuple[int, int]:
    step = _IMA_STEP_TABLE[step_idx]
    delta = step >> 3
    if nibble & 4:
        delta += step
    if nibble & 2:
        delta += step >> 1
    if nibble & 1:
        delta += step >> 2
    pred = pred - delta if (nibble & 8) else pred + delta
    if pred > 32767:
        pred = 32767
    elif pred < -32768:
        pred = -32768
    step_idx = max(0, min(88, step_idx + _IMA_INDEX_TABLE[nibble & 0x0F]))
    return pred, step_idx


def _encode_ima_nibble(sample: int, pred: int, step_idx: int) -> tuple[int, int, int]:
    step = _IMA_STEP_TABLE[step_idx]
    diff = sample - pred
    nibble = 0
    if diff < 0:
        nibble = 8
        diff = -diff
    delta = step >> 3
    if diff >= step:
        nibble |= 4
        diff -= step
        delta += step
    if diff >= (step >> 1):
        nibble |= 2
        diff -= step >> 1
        delta += step >> 1
    if diff >= (step >> 2):
        nibble |= 1
        delta += step >> 2
    pred = pred - delta if (nibble & 8) else pred + delta
    if pred > 32767:
        pred = 32767
    elif pred < -32768:
        pred = -32768
    step_idx = max(0, min(88, step_idx + _IMA_INDEX_TABLE[nibble]))
    return nibble, pred, step_idx


def encode_ima_adpcm_mono(pcm_s16: bytes | bytearray | memoryview) -> bytes:
    """Encode 16-bit LE mono PCM into `<hBB` + low-then-high nibble IMA-ADPCM."""
    if not isinstance(pcm_s16, (bytes, bytearray, memoryview)):
        return b""
    num_samples = len(pcm_s16) // 2
    if num_samples <= 0:
        return b""

    samples = struct.unpack_from(f"<{num_samples}h", pcm_s16, 0)
    pred = int(samples[0])
    step_idx = 0
    if num_samples > 1:
        diff0 = abs(int(samples[1]) - pred)
        while step_idx < 88 and _IMA_STEP_TABLE[step_idx] < diff0:
            step_idx += 1

    nibble_bytes = (num_samples + 1) // 2
    out = bytearray(4 + nibble_bytes)
    struct.pack_into("<hBB", out, 0, pred, step_idx, 0)

    for i in range(nibble_bytes):
        s_lo = int(samples[2 * i])
        n_lo, pred, step_idx = _encode_ima_nibble(s_lo, pred, step_idx)
        idx_hi = 2 * i + 1
        s_hi = int(samples[idx_hi]) if idx_hi < num_samples else s_lo
        n_hi, pred, step_idx = _encode_ima_nibble(s_hi, pred, step_idx)
        out[4 + i] = (n_lo & 0x0F) | ((n_hi & 0x0F) << 4)
    return bytes(out)


def decode_ima_adpcm_mono(payload: bytes | bytearray | memoryview) -> bytes:
    """Decode `<hBB` + low-then-high nibble mono IMA-ADPCM packet to 16-bit LE PCM."""
    if not isinstance(payload, (bytes, bytearray, memoryview)) or len(payload) < 5:
        return b""

    pred, step_idx, _ = struct.unpack_from("<hBB", payload, 0)
    step_idx = max(0, min(88, int(step_idx)))
    data_len = len(payload) - 4
    out = bytearray(data_len * 4)

    out_off = 0
    for byte in memoryview(payload)[4:]:
        n0 = byte & 0x0F
        n1 = (byte >> 4) & 0x0F
        pred, step_idx = _decode_ima_nibble(n0, pred, step_idx)
        struct.pack_into("<h", out, out_off, pred)
        pred, step_idx = _decode_ima_nibble(n1, pred, step_idx)
        struct.pack_into("<h", out, out_off + 2, pred)
        out_off += 4
    return bytes(out)


class WhisperCppEngine:
    """Optional `whisper.cpp` CLI wrapper with auto-discovery and safe fallback when absent."""

    def __init__(
        self,
        bin_path: str | Path | None = None,
        model_path: str | Path | None = None,
        *,
        base_dir: str | Path | None = None,
        timeout_s: float = DEFAULT_WHISPER_TIMEOUT_S,
        sample_rate: int = VOICE_SAMPLE_RATE,
    ) -> None:
        self.base_dir = Path(base_dir).resolve() if base_dir is not None else Path(__file__).resolve().parent
        self.timeout_s = max(0.5, float(timeout_s))
        self.sample_rate = int(sample_rate)
        self.bin_path: str | None = self._resolve_binary(bin_path)
        self.model_path: str | None = self._resolve_model(model_path)

    def _resolve_binary(self, explicit: str | Path | None) -> str | None:
        if explicit is not None:
            raw = str(explicit).strip()
            if not raw:
                return None
            cand = Path(raw).expanduser()
            return str(cand) if cand.is_file() else None

        env_bin = os.environ.get("T8VR_WHISPER_BIN", "").strip()
        if env_bin:
            cand = Path(env_bin).expanduser()
            if cand.is_file():
                return str(cand)
            found = shutil.which(env_bin)
            if found:
                return found

        bin_dir = self.base_dir / "bin"
        for name in ("whisper-cli.exe", "main.exe", "whisper-cli", "main"):
            cand = bin_dir / name
            if cand.is_file():
                return str(cand)

        for name in ("whisper-cli", "main", "whisper"):
            found = shutil.which(name)
            if found:
                return found
        return None

    def _resolve_model(self, explicit: str | Path | None) -> str | None:
        if explicit is not None:
            raw = str(explicit).strip()
            if not raw:
                return None
            cand = Path(raw).expanduser()
            return str(cand) if cand.is_file() else None

        env_model = os.environ.get("T8VR_WHISPER_MODEL", "").strip()
        if env_model:
            cand = Path(env_model).expanduser()
            if cand.is_file():
                return str(cand)

        models_dir = self.base_dir / "models"
        for name in ("ggml-tiny.en.bin", "ggml-base.en.bin"):
            cand = models_dir / name
            if cand.is_file():
                return str(cand)
        return None

    @property
    def available(self) -> bool:
        return bool(
            self.bin_path
            and self.model_path
            and Path(self.bin_path).is_file()
            and Path(self.model_path).is_file()
        )

    def transcribe_pcm16(
        self,
        pcm16: bytes | bytearray | memoryview,
        sample_rate: int | None = None,
    ) -> str:
        """Transcribe signed 16-bit LE mono PCM via `whisper.cpp`, returning `""` on absence/failure."""
        if not self.available or not pcm16:
            return ""
        usable = len(pcm16) - (len(pcm16) % 2)
        if usable <= 0:
            return ""

        sr = int(sample_rate or self.sample_rate)
        wav_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                wav_path = tf.name
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(bytes(memoryview(pcm16)[:usable]))

            cmd = [
                str(self.bin_path),
                "-m",
                str(self.model_path),
                "-f",
                wav_path,
                "--no-timestamps",
                "-l",
                "en",
                "-nt",
                "-t",
                "4",
            ]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                creationflags=creationflags,
            )
            if proc.returncode != 0:
                return ""
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            text = " ".join(lines).strip()
            if not text or _BLANK_MARKER_RE.match(text):
                return ""
            return text
        except Exception:
            return ""
        finally:
            if wav_path:
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass


@dataclass(slots=True)
class VoiceIntent:
    """Structured voice command or dictation intent produced by `parse_voice_intent`."""

    kind: str  # "none" | "shell" | "search" | "url" | "dictation"
    action: str = ""
    value: Any = None
    query: str = ""
    text: str = ""
    raw_text: str = ""

    @property
    def ui_action(self) -> str:
        if self.kind == "shell":
            if self.action == "peek":
                return "peek_on" if bool(self.value) else "peek_off"
            if self.action in ("open_media", "open_apps", "open_windows", "recenter"):
                return self.action
            return ""
        if self.kind == "search":
            return "search"
        return ""


def normalize_spoken_url(raw: str) -> str:
    """Normalize a spoken or typed URL fragment into an `http(s)://...` URL."""
    s = (raw or "").strip().rstrip(",!?;")
    if s.endswith(".") and s.count(".") >= 1:
        s = s[:-1].strip()
    if not s:
        return ""

    s = _SPOKEN_HTTPS_RE.sub("https://", s)
    s = _SPOKEN_HTTP_RE.sub("http://", s)
    s = _SPOKEN_SLASH_RE.sub("/", s)
    s = _SPOKEN_DOT_RE.sub(".", s)
    s = _SPOKEN_COLON_RE.sub(":", s)
    s = _SPOKEN_HYPHEN_RE.sub("-", s)
    s = _SPOKEN_UNDERSCORE_RE.sub("_", s)
    s = re.sub(r"\s*([./:])\s*", r"\1", s).strip()

    if not re.match(r"^https?://", s, re.IGNORECASE):
        s = "https://" + s
    scheme, rest = s.split("://", 1)
    if "/" in rest:
        host, path = rest.split("/", 1)
        return f"{scheme.lower()}://{host.lower()}/{path}"
    return f"{scheme.lower()}://{rest.lower()}"


def _looks_like_url_target(raw: str) -> bool:
    s = (raw or "").strip()
    if not s:
        return False
    if re.match(r"^https?://", s, re.IGNORECASE):
        return True
    if re.search(r"\bhttps?\s+colon\s+slash\s+slash\b", s, re.IGNORECASE):
        return True
    if re.search(r"\bdot\b", s, re.IGNORECASE) or "." in s:
        norm = normalize_spoken_url(s)
        if not norm:
            return False
        after_scheme = norm.split("://", 1)[1]
        host = after_scheme.split("/", 1)[0]
        if any(ch.isspace() for ch in host):
            return False
        return bool(_URL_HOST_RE.match(host))
    return False


_SHELL_COMMAND_MAP: dict[str, tuple[str, Any]] = {
    "recenter": ("recenter", None),
    "recenter view": ("recenter", None),
    "center view": ("recenter", None),
    "open media": ("open_media", None),
    "media library": ("open_media", None),
    "open apps": ("open_apps", None),
    "app library": ("open_apps", None),
    "open windows": ("open_windows", None),
    "windows": ("open_windows", None),
    "open desktop": ("mode", "desktop"),
    "desktop": ("mode", "desktop"),
    "theater on": ("theater", True),
    "lights off": ("theater", True),
    "theater off": ("theater", False),
    "lights on": ("theater", False),
    "play": ("play_toggle", None),
    "resume": ("play_toggle", None),
    "pause": ("play_toggle", None),
    "play pause": ("play_toggle", None),
    "peek on": ("peek", True),
    "passthrough on": ("peek", True),
    "peek off": ("peek", False),
    "passthrough off": ("peek", False),
    "click": ("click", None),
    "select": ("click", None),
}


def parse_voice_intent(
    text: str,
    kb_active: bool = False,
    search_active: bool = False,
) -> VoiceIntent:
    """Parse spoken transcript into a structured shell, search, URL, or dictation intent."""
    del kb_active  # Accepted for context parity; shell commands always match before dictation fallback.
    raw = (text or "").strip()
    if not raw:
        return VoiceIntent(kind="none", raw_text=text or "")

    # Strip trailing sentence punctuation from Whisper output for command matching.
    cleaned = re.sub(r"\s+", " ", raw).strip()
    cmd_key = cleaned.rstrip(".,!?;:").strip().lower()
    if not cmd_key:
        return VoiceIntent(kind="none", raw_text=text)

    if cmd_key in _SHELL_COMMAND_MAP:
        action, value = _SHELL_COMMAND_MAP[cmd_key]
        return VoiceIntent(kind="shell", action=action, value=value, raw_text=text)

    lowered = cleaned.lower()
    if lowered.startswith("search "):
        query = cleaned[7:].strip().rstrip(".!?").strip()
        if query:
            return VoiceIntent(kind="search", query=query, raw_text=text)

    for prefix in ("open ", "go to "):
        if lowered.startswith(prefix):
            target = cleaned[len(prefix) :].strip()
            if _looks_like_url_target(target):
                url = normalize_spoken_url(target)
                if url:
                    return VoiceIntent(kind="url", text=url, raw_text=text)

    if lowered.startswith("type "):
        typed = cleaned[5:].strip()
        if typed:
            return VoiceIntent(kind="dictation", text=typed, raw_text=text)

    if search_active:
        query = cleaned.rstrip(".!?").strip() or cleaned
        return VoiceIntent(kind="search", query=query, raw_text=text)

    return VoiceIntent(kind="dictation", text=cleaned, raw_text=text)


class VoiceUplinkSession:
    """Buffers VRU1 mic chunks, flushes through Whisper/transcriber on END, and routes intents."""

    def __init__(
        self,
        engine: WhisperCppEngine | None = None,
        transcriber: Callable[[bytes], str] | None = None,
        *,
        max_utterance_sec: float = DEFAULT_MAX_UTTERANCE_SEC,
        sample_rate: int = VOICE_SAMPLE_RATE,
    ) -> None:
        self.engine = engine if engine is not None else WhisperCppEngine()
        self.transcriber = transcriber
        self.sample_rate = int(sample_rate)
        self.max_bytes = max(3200, int(max(1.0, float(max_utterance_sec)) * self.sample_rate * 2))
        self._lock = threading.Lock()
        self._pcm_buf = bytearray()
        self._used_fallback_inject = False
        self.seq = 0
        self.last_text = ""
        self.last_intent = VoiceIntent(kind="none")

    @property
    def backend_name(self) -> str:
        if self.engine is not None and self.engine.available:
            return "whisper_cpp"
        if self.transcriber is not None or self._used_fallback_inject:
            return "fallback"
        return "unavailable"

    @property
    def buffered_bytes(self) -> int:
        with self._lock:
            return len(self._pcm_buf)

    @property
    def buffered_samples(self) -> int:
        return self.buffered_bytes // 2

    def reset(self) -> None:
        with self._lock:
            self._pcm_buf.clear()

    def _append_pcm_locked(self, pcm_chunk: bytes) -> None:
        if pcm_chunk:
            self._pcm_buf.extend(pcm_chunk)
            if len(self._pcm_buf) > self.max_bytes:
                excess = len(self._pcm_buf) - self.max_bytes
                excess += excess % 2
                del self._pcm_buf[:excess]

    def _record_utterance(
        self,
        text: str,
        *,
        kb_active: bool = False,
        search_active: bool = False,
        from_inject: bool = False,
    ) -> VoiceIntent | None:
        clean = (text or "").strip()
        if not clean:
            return None
        intent = parse_voice_intent(clean, kb_active=kb_active, search_active=search_active)
        if intent.kind == "none":
            return None
        with self._lock:
            if from_inject:
                self._used_fallback_inject = True
            self.seq += 1
            self.last_text = clean
            self.last_intent = intent
        return intent

    def feed_uplink(
        self,
        stream_kind: int,
        flags: int,
        payload: bytes | bytearray | memoryview,
        *,
        seq: int = 0,
        ts_ns: int = 0,
        kb_active: bool = False,
        search_active: bool = False,
    ) -> VoiceIntent | None:
        """Buffer one VRU1 mic chunk and transcribe/parse when `UPLINK_FLAG_END` is set."""
        del seq, ts_ns
        if stream_kind == UPLINK_KIND_MIC_PCM16:
            usable = len(payload) - (len(payload) % 2)
            pcm_chunk = bytes(memoryview(payload)[:usable]) if usable > 0 else b""
        elif stream_kind == UPLINK_KIND_MIC_ADPCM:
            pcm_chunk = decode_ima_adpcm_mono(payload)
        else:
            return None

        flush_pcm = b""
        with self._lock:
            self._append_pcm_locked(pcm_chunk)
            if flags & UPLINK_FLAG_END:
                flush_pcm = bytes(self._pcm_buf)
                self._pcm_buf.clear()

        if not (flags & UPLINK_FLAG_END) or not flush_pcm:
            return None

        if self.transcriber is not None:
            text = self.transcriber(flush_pcm) or ""
        elif self.engine is not None:
            text = self.engine.transcribe_pcm16(flush_pcm, sample_rate=self.sample_rate)
        else:
            text = ""
        return self._record_utterance(text, kb_active=kb_active, search_active=search_active)

    def feed_frame(
        self,
        stream_kind: int,
        flags: int,
        seq: int,
        ts_ns: int,
        payload: bytes | bytearray | memoryview,
        *,
        kb_active: bool = False,
        search_active: bool = False,
    ) -> VoiceIntent | None:
        """Convenience wrapper accepting `(stream_kind, flags, seq, ts_ns, payload)` from `MessageReader`."""
        return self.feed_uplink(
            stream_kind,
            flags,
            payload,
            seq=seq,
            ts_ns=ts_ns,
            kb_active=kb_active,
            search_active=search_active,
        )

    def inject_text(
        self,
        text: str,
        *,
        kb_active: bool = False,
        search_active: bool = False,
    ) -> VoiceIntent:
        """Deterministically inject text through the same intent router (testing / fallback)."""
        recorded = self._record_utterance(
            text,
            kb_active=kb_active,
            search_active=search_active,
            from_inject=True,
        )
        if recorded is None:
            return VoiceIntent(kind="none", raw_text=text or "")
        return recorded

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "backend": self.backend_name,
                "seq": self.seq,
                "lastText": self.last_text,
                "uiAction": self.last_intent.ui_action,
                "searchQuery": self.last_intent.query if self.last_intent.kind == "search" else "",
            }
