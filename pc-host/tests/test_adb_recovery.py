"""Regression tests for cold ADB daemon startup and protocol-fault recovery."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PC_HOST_DIR = Path(__file__).resolve().parents[1]
if str(PC_HOST_DIR) not in sys.path:
    sys.path.insert(0, str(PC_HOST_DIR))

import server  # noqa: E402


def test_adb_reverse_missing_short_circuits_when_daemon_down(monkeypatch) -> None:
    called: list[list[str]] = []

    monkeypatch.setattr(server, "_is_adb_daemon_listening", lambda port=5037: False)

    def _boom(*args, **kwargs):
        called.append(list(args[0]))
        raise AssertionError("adb CLI should not be spawned when daemon is down")

    monkeypatch.setattr(server.subprocess, "run", _boom)
    assert server._adb_reverse_missing("adb.exe", 9944, 9945, 0) is True
    assert called == []


def test_adb_reverse_missing_handles_states(monkeypatch) -> None:
    monkeypatch.setattr(server, "_is_adb_daemon_listening", lambda port=5037: True)

    # Unplugged phone -> return False (nothing to reverse right now)
    monkeypatch.setattr(
        server.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "adb.exe: error: no devices/emulators found\n"),
    )
    assert server._adb_reverse_missing("adb.exe", 9944, 9945, 0) is False

    # Protocol fault -> return True so _video_accept_loop triggers recovery
    monkeypatch.setattr(
        server.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "adb.exe: failed to check server version: protocol fault (couldn't read status): connection reset\n"
        ),
    )
    assert server._adb_reverse_missing("adb.exe", 9944, 9945, 0) is True

    # Missing port -> return True
    monkeypatch.setattr(
        server.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, "UsbFfs tcp:9944 tcp:9944\n", ""),
    )
    assert server._adb_reverse_missing("adb.exe", 9944, 9945, 0) is True

    # Both active -> return False
    monkeypatch.setattr(
        server.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 0, "UsbFfs tcp:9944 tcp:9944\nUsbFfs tcp:9945 tcp:9945\n", ""
        ),
    )
    assert server._adb_reverse_missing("adb.exe", 9944, 9945, 0) is False


def test_setup_adb_reverse_recovers_from_protocol_fault_and_timeout(monkeypatch) -> None:
    monkeypatch.setattr(server, "find_adb", lambda: "adb.exe")
    cmds: list[list[str]] = []
    start_calls = 0

    def _fake_run(cmd, *args, **kwargs):
        nonlocal start_calls
        sub = list(cmd)
        cmds.append(sub)
        action = sub[1]
        if action == "start-server":
            start_calls += 1
            if start_calls == 1:
                raise subprocess.TimeoutExpired(sub, timeout=kwargs.get("timeout", 15.0))
            return subprocess.CompletedProcess(sub, 0, "", "* daemon started successfully\n")
        if action == "kill-server":
            return subprocess.CompletedProcess(sub, 0, "", "")
        if action == "devices":
            if start_calls == 2 and sub == ["adb.exe", "devices"]:
                # First devices call sees protocol fault; recovery kill+start should fix it on second devices call
                start_calls += 1
                return subprocess.CompletedProcess(
                    sub,
                    1,
                    "",
                    "adb.exe: failed to check server version: protocol fault (couldn't read status): connection reset\n",
                )
            return subprocess.CompletedProcess(
                sub, 0, "List of devices attached\nRZCY82B1JHY\tdevice\n\n", ""
            )
        if action == "reverse":
            return subprocess.CompletedProcess(sub, 0, "", "")
        raise AssertionError(f"Unexpected cmd: {sub}")

    monkeypatch.setattr(server.subprocess, "run", _fake_run)
    ok = server.setup_adb_reverse(9944, 9945)
    assert ok is True
    assert ["adb.exe", "kill-server"] in cmds
    assert ["adb.exe", "reverse", "tcp:9944", "tcp:9944"] in cmds
    assert ["adb.exe", "reverse", "tcp:9945", "tcp:9945"] in cmds


def test_setup_adb_reverse_retries_cold_usb_enumeration(monkeypatch) -> None:
    monkeypatch.setattr(server, "find_adb", lambda: "adb.exe")
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    dev_calls = 0

    def _fake_run(cmd, *args, **kwargs):
        nonlocal dev_calls
        action = cmd[1]
        if action == "start-server":
            return subprocess.CompletedProcess(cmd, 0, "", "* daemon started successfully\n")
        if action == "devices":
            dev_calls += 1
            if dev_calls < 3:
                return subprocess.CompletedProcess(cmd, 0, "List of devices attached\n\n", "")
            return subprocess.CompletedProcess(
                cmd, 0, "List of devices attached\nRZCY82B1JHY\tdevice\n\n", ""
            )
        if action == "reverse":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(server.subprocess, "run", _fake_run)
    assert server.setup_adb_reverse(9944, 9945) is True
    assert dev_calls == 3
