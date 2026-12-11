"""Wi-Fi pairing token management and HMAC-SHA256 mutual challenge-response auth."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import struct
import threading
import time
from pathlib import Path

from protocol import AUTH_CHALLENGE_MAGIC, AUTH_CHALLENGE_STRUCT, AUTH_RESULT_MAGIC, AUTH_RESULT_STRUCT, AUTH_RESPONSE_MAGIC, AUTH_RESPONSE_STRUCT

PAIR_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
DEFAULT_PAIR_PATH = Path(__file__).resolve().with_name("wifi_pair.json")

AUTH_ROLE_POSE = 1
AUTH_ROLE_VIDEO = 2


def normalize_pair_code(raw: str) -> str:
    """Normalize human-entered pairing code (strip whitespace/dashes, uppercase)."""
    cleaned = "".join(ch for ch in raw.strip().upper() if ch.isalnum())
    return cleaned


def format_pair_code(code: str) -> str:
    """Format an 8-char code cleanly as XXXX-XXXX for display."""
    norm = normalize_pair_code(code)
    if len(norm) == 8:
        return f"{norm[:4]}-{norm[4:]}"
    return norm


def derive_auth_key(pair_code: str) -> bytes:
    """Derive deterministic 32-byte HMAC key from a normalized pairing code."""
    norm = normalize_pair_code(pair_code)
    if not norm:
        raise ValueError("Pairing code cannot be empty")
    return hashlib.sha256(f"t8vr-pair-v1:{norm}".encode("utf-8")).digest()


def generate_pair_code(length: int = 8) -> str:
    """Generate a high-entropy human-typeable pairing code."""
    return "".join(secrets.choice(PAIR_CODE_ALPHABET) for _ in range(length))


def load_or_create_pair_code(path: Path = DEFAULT_PAIR_PATH, rotate: bool = False) -> str:
    """Load persistent Wi-Fi pairing code from JSON, creating one on first use."""
    if not rotate and path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            code = normalize_pair_code(str(data.get("pair_code", "")))
            if len(code) >= 6:
                return format_pair_code(code)
        except Exception:
            pass
    code = format_pair_code(generate_pair_code(8))
    save_pair_code(code, path=path)
    return code


def save_pair_code(pair_code: str, path: Path = DEFAULT_PAIR_PATH) -> str:
    """Persist Wi-Fi pairing code to JSON."""
    formatted = format_pair_code(pair_code)
    path.write_text(json.dumps({"pair_code": formatted}, indent=2), encoding="utf-8")
    return formatted


def compute_auth_mac(auth_key: bytes, nonce: bytes, role: int) -> bytes:
    """Compute HMAC-SHA256 tag binding secret key, connection role, and challenge nonce."""
    msg = b"T8VR_AUTH_V1" + bytes((role & 0xFF,)) + nonce
    return hmac.new(auth_key, msg, hashlib.sha256).digest()


class AuthRateLimiter:
    """Track per-IP authentication failures and temporarily lock out brute-force sources."""

    def __init__(self, max_failures: int = 5, window_sec: float = 30.0, block_sec: float = 30.0) -> None:
        self.max_failures = max_failures
        self.window_sec = window_sec
        self.block_sec = block_sec
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def is_blocked(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            until = self._blocked_until.get(ip, 0.0)
            if until > now:
                return True
            if until > 0.0:
                self._blocked_until.pop(ip, None)
            return False

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            hist = [t for t in self._fails.get(ip, []) if (now - t) <= self.window_sec]
            hist.append(now)
            self._fails[ip] = hist
            if len(hist) >= self.max_failures:
                self._blocked_until[ip] = now + self.block_sec
                self._fails.pop(ip, None)

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
            self._blocked_until.pop(ip, None)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Connection closed during auth handshake")
        buf.extend(chunk)
    return bytes(buf)


def authenticate_server_conn(
    conn: socket.socket,
    auth_key: bytes,
    role: int,
    rate_limiter: AuthRateLimiter | None = None,
    remote_ip: str = "",
    timeout_s: float = 3.0,
) -> bool:
    """Perform server-side HMAC-SHA256 challenge-response before accepting pose/input or video."""
    if rate_limiter is not None and remote_ip and rate_limiter.is_blocked(remote_ip):
        try:
            conn.sendall(AUTH_RESULT_STRUCT.pack(AUTH_RESULT_MAGIC, 0))
        except OSError:
            pass
        return False

    prev_timeout = conn.gettimeout()
    try:
        conn.settimeout(timeout_s)
        nonce = os.urandom(16)
        conn.sendall(AUTH_CHALLENGE_STRUCT.pack(AUTH_CHALLENGE_MAGIC, 1, nonce))
        resp_raw = _recv_exact(conn, AUTH_RESPONSE_STRUCT.size)
        magic, client_mac = AUTH_RESPONSE_STRUCT.unpack(resp_raw)
        if magic != AUTH_RESPONSE_MAGIC:
            if rate_limiter is not None and remote_ip:
                rate_limiter.record_failure(remote_ip)
            conn.sendall(AUTH_RESULT_STRUCT.pack(AUTH_RESULT_MAGIC, 0))
            return False
        expected = compute_auth_mac(auth_key, nonce, role)
        if not hmac.compare_digest(client_mac, expected):
            if rate_limiter is not None and remote_ip:
                rate_limiter.record_failure(remote_ip)
            conn.sendall(AUTH_RESULT_STRUCT.pack(AUTH_RESULT_MAGIC, 0))
            return False
        if rate_limiter is not None and remote_ip:
            rate_limiter.record_success(remote_ip)
        conn.sendall(AUTH_RESULT_STRUCT.pack(AUTH_RESULT_MAGIC, 1))
        return True
    except (OSError, EOFError, TimeoutError, struct.error):
        if rate_limiter is not None and remote_ip:
            rate_limiter.record_failure(remote_ip)
        return False
    finally:
        try:
            conn.settimeout(prev_timeout)
        except OSError:
            pass


def authenticate_client_conn(conn: socket.socket, auth_key: bytes, role: int, timeout_s: float = 3.0) -> bool:
    """Perform client-side HMAC-SHA256 challenge-response (used by tests & Python clients)."""
    prev_timeout = conn.gettimeout()
    try:
        conn.settimeout(timeout_s)
        chal_raw = _recv_exact(conn, AUTH_CHALLENGE_STRUCT.size)
        magic, _ver, nonce = AUTH_CHALLENGE_STRUCT.unpack(chal_raw)
        if magic != AUTH_CHALLENGE_MAGIC:
            return False
        tag = compute_auth_mac(auth_key, nonce, role)
        conn.sendall(AUTH_RESPONSE_STRUCT.pack(AUTH_RESPONSE_MAGIC, tag))
        res_raw = _recv_exact(conn, AUTH_RESULT_STRUCT.size)
        rmagic, status = AUTH_RESULT_STRUCT.unpack(res_raw)
        return rmagic == AUTH_RESULT_MAGIC and status == 1
    except (OSError, EOFError, TimeoutError, struct.error):
        return False
    finally:
        try:
            conn.settimeout(prev_timeout)
        except OSError:
            pass
