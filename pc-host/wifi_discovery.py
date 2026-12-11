"""LAN / 5 GHz Hotspot UDP auto-discovery beacon for untethered Wi-Fi VR streaming."""

from __future__ import annotations

import ipaddress
import socket
import subprocess
import threading
import time

from protocol import DISCOVERY_BEACON_PREFIX, DISCOVERY_PORT, DISCOVERY_PROBE, POSE_PORT, VIDEO_PORT


def get_local_ipv4_addrs() -> list[tuple[str, str]]:
    """Return `(ip, broadcast_ip)` pairs for active non-loopback IPv4 interfaces."""
    results: list[tuple[str, str]] = []
    seen_ips: set[str] = set()

    # Best-effort PowerShell/ipconfig-free check using OS routing first + Windows ipconfig / Get-NetIPAddress fallback
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        primary_ip = sock.getsockname()[0]
        sock.close()
        if primary_ip and not primary_ip.startswith(("127.", "169.254.")):
            seen_ips.add(primary_ip)
            bcast = str(ipaddress.IPv4Network(f"{primary_ip}/24", strict=False).broadcast_address)
            results.append((primary_ip, bcast))
    except OSError:
        pass

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -notmatch '^(127\\.|169\\.254\\.)'} | ForEach-Object {\"$($_.IPAddress)/$($_.PrefixLength)\"}"],
            capture_output=True,
            text=True,
            timeout=2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in res.stdout.splitlines():
            line = line.strip()
            if "/" not in line:
                continue
            try:
                iface = ipaddress.IPv4Interface(line)
                ip_str = str(iface.ip)
                if ip_str in seen_ips:
                    continue
                seen_ips.add(ip_str)
                results.append((ip_str, str(iface.network.broadcast_address)))
            except ValueError:
                pass
    except Exception:
        pass

    return results


def build_beacon_payload(
    pose_port: int = POSE_PORT,
    video_port: int = VIDEO_PORT,
    hostname: str | None = None,
    auth_required: bool = True,
) -> bytes:
    host = (hostname or socket.gethostname() or "PC").replace("|", "_")
    auth_flag = 1 if auth_required else 0
    return f"{DISCOVERY_BEACON_PREFIX}|{pose_port}|{video_port}|{host}|{auth_flag}".encode("utf-8")


class WifiDiscoveryBeacon:
    """Broadcasts UDP beacons and replies to `T8VR_DISCOVER` probes on port 9946."""

    def __init__(
        self,
        pose_port: int = POSE_PORT,
        video_port: int = VIDEO_PORT,
        discovery_port: int = DISCOVERY_PORT,
        auth_required: bool = True,
    ) -> None:
        self.pose_port = pose_port
        self.video_port = video_port
        self.discovery_port = discovery_port
        self.auth_required = auth_required
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self.local_ips: list[str] = []

    def start(self) -> list[str]:
        if self._thread is not None:
            return self.local_ips
        addrs = get_local_ipv4_addrs()
        self.local_ips = [ip for ip, _ in addrs]
        bcasts = sorted({b for _, b in addrs} | {"255.255.255.255"})

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        if hasattr(socket, "SO_REUSEADDR"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", self.discovery_port))
        except OSError:
            pass
        sock.settimeout(0.5)
        self._sock = sock

        payload = build_beacon_payload(self.pose_port, self.video_port, auth_required=self.auth_required)

        def _loop() -> None:
            last_bcast = 0.0
            while not self._stop.is_set():
                now = time.perf_counter()
                if now - last_bcast >= 0.5:
                    last_bcast = now
                    for target in bcasts:
                        try:
                            sock.sendto(payload, (target, self.discovery_port))
                        except OSError:
                            pass
                try:
                    data, addr = sock.recvfrom(256)
                    if data.strip().startswith(DISCOVERY_PROBE):
                        sock.sendto(payload, addr)
                except TimeoutError:
                    continue
                except OSError:
                    break

        self._thread = threading.Thread(target=_loop, daemon=True, name="WifiDiscoveryBeacon")
        self._thread.start()
        return self.local_ips

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
