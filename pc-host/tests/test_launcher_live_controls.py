"""Tests for live launcher toggles without stream disconnects and Windows process-tree cleanup."""

from __future__ import annotations

import io
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from desktop_capture import DesktopCapturer  # noqa: E402
import launcher as launcher_mod  # noqa: E402
from proc_tree import assign_kill_on_close_job, terminate_process_tree  # noqa: E402
from protocol import FRAME_HDR_STRUCT, POSE_PORT, VIDEO_PORT, PosePacket, VideoFrameHeader  # noqa: E402
from server import CalibState, ContentState, _stdin_control_loop  # noqa: E402


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("unexpected EOF from server")
        buf.extend(chunk)
    return bytes(buf)


def _find_pids_matching(needle: str) -> list[int]:
    if sys.platform != "win32":
        return []
    ps = (
        f"Get-CimInstance Win32_Process | "
        f"Where-Object {{ $_.ProcessId -ne $PID -and $_.Name -like 'python*' -and $_.CommandLine -like '*{needle}*' }} | "
        f"Select-Object -ExpandProperty ProcessId"
    )
    out = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", ps],
        text=True,
        timeout=8,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    pids: list[int] = []
    for tok in out.split():
        if tok.isdigit():
            pids.append(int(tok))
    return pids


def test_stdin_control_loop_live_toggles_and_eof_safety() -> None:
    content = ContentState()
    calib = CalibState()
    content_lock = threading.Lock()
    calib_lock = threading.Lock()
    stop_ev = threading.Event()

    # Non-QUIT commands followed by EOF must NOT set stop_ev.
    pipe = io.StringIO("SHARPEN 0.45\nGAZE 0\nMIRROR 1\nSUBS off\nRECENTER\nSHARPEN bad\n\n")
    _stdin_control_loop(content_lock, content, calib_lock, calib, stop_ev, stdin_stream=pipe)
    assert not stop_ev.is_set()
    assert abs(content.pc_sharpen - 0.45) < 1e-6
    assert content.gaze_enabled is False
    assert content.mirror_enabled is True
    assert content.subs_enabled is False
    assert content.recenter_6dof_req is True

    # Boolean SHARPEN on/off aliases + QUIT.
    pipe2 = io.StringIO("SHARPEN off\nGAZE on\nMIRROR off\nSHARPEN on\nQUIT\n")
    _stdin_control_loop(content_lock, content, calib_lock, calib, stop_ev, stdin_stream=pipe2)
    assert stop_ev.is_set()
    assert abs(content.pc_sharpen - 0.45) < 1e-6
    assert content.gaze_enabled is True
    assert content.mirror_enabled is False


def test_proc_tree_kills_grandchild_and_supports_graceful_quit() -> None:
    marker = f"t8vr_tree_test_{os.getpid()}_{int(time.monotonic() * 1000)}"
    child_code = (
        "import subprocess, sys, time\n"
        f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30) # {marker}'])\n"
        "print(gc.pid, flush=True)\n"
        "time.sleep(30)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", child_code],
        stdout=subprocess.PIPE,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    job = assign_kill_on_close_job(proc)
    try:
        assert proc.stdout is not None
        gc_line = proc.stdout.readline().strip()
        assert gc_line.isdigit()
        assert int(gc_line) in _find_pids_matching(marker)
    finally:
        terminate_process_tree(proc, job, timeout_sec=0.5)

    assert proc.poll() is not None
    deadline = time.monotonic() + 2.0
    while _find_pids_matching(marker) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _find_pids_matching(marker) == []

    # Graceful stdin QUIT exit path
    quit_code = "import sys\nline = sys.stdin.readline().strip()\nprint(f'GOT:{line}', flush=True)\n"
    q_proc = subprocess.Popen(
        [sys.executable, "-u", "-c", quit_code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    q_job = assign_kill_on_close_job(q_proc)
    terminate_process_tree(q_proc, q_job, graceful_stdin_cmd="QUIT\n", timeout_sec=2.0)
    assert q_proc.returncode == 0
    assert q_proc.stdout is not None
    assert "GOT:QUIT" in q_proc.stdout.read()


def test_desktop_capturer_stop_leaves_zero_worker_orphans() -> None:
    cap = DesktopCapturer(fps=30, max_width=640, synthetic=False)
    cap.start()
    assert cap._shm is not None
    shm_name = cap._shm.name
    try:
        time.sleep(0.35)
        pids = _find_pids_matching(shm_name)
        assert len(pids) >= 1
    finally:
        cap.stop()

    deadline = time.monotonic() + 2.0
    while _find_pids_matching(shm_name) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _find_pids_matching(shm_name) == []


def test_launcher_checkboxes_toggle_live_without_restarting_stream() -> None:
    fake_proc = mock.MagicMock()
    fake_proc.poll.return_value = None
    fake_proc.stdin = io.StringIO()
    fake_proc.stdout = iter([])
    fake_proc._handle = None

    root = tk.Tk()
    root.withdraw()
    app: launcher_mod.LauncherApp | None = None
    try:
        with (
            mock.patch.object(launcher_mod.subprocess, "Popen", return_value=fake_proc) as popen_mock,
            mock.patch.object(launcher_mod, "assign_kill_on_close_job", return_value=None),
            mock.patch.object(launcher_mod.LauncherApp, "launch_phone_app"),
            mock.patch.object(launcher_mod.LauncherApp, "restart_stream") as restart_mock,
            mock.patch.object(launcher_mod.LauncherApp, "stop_stream") as stop_mock,
        ):
            app = launcher_mod.LauncherApp(root)
            app.start_stream()
            assert popen_mock.call_count == 1
            _, kwargs = popen_mock.call_args
            assert kwargs.get("stdin") == subprocess.PIPE

            # Locate the Checkbutton widgets wired to PC Sharpen, Gaze Clicker, Spectator Mirror.
            checks: dict[str, tk.Checkbutton] = {}
            for child in root.winfo_children():
                for sub in child.winfo_children():
                    if isinstance(sub, tk.Checkbutton):
                        checks[str(sub.cget("text"))] = sub

            assert {"PC Sharpen", "Gaze Clicker", "Spectator Mirror"} <= set(checks)
            checks["PC Sharpen"].invoke()
            checks["Gaze Clicker"].invoke()
            checks["Spectator Mirror"].invoke()

            # Must NOT restart or stop the running server!
            assert restart_mock.call_count == 0
            assert stop_mock.call_count == 0

            sent = fake_proc.stdin.getvalue()
            assert "SHARPEN 0.45" in sent
            assert "GAZE 0" in sent
            assert "MIRROR 1" in sent
    finally:
        # Clear mock proc before destroy so on_close doesn't invoke real shutdown.
        if app is not None:
            app.proc = None
        root.destroy()


def test_live_server_sharpen_toggle_preserves_pose_and_video_connection() -> None:
    server_py = Path(__file__).resolve().parents[1] / "server.py"
    cmd = [
        sys.executable,
        "-u",
        str(server_py),
        "--mode",
        "desktop",
        "--synthetic-desktop",
        "--no-adb",
        "--bind",
        "127.0.0.1",
        "--width",
        "1280",
        "--height",
        "720",
        "--fps",
        "30",
        "--codec",
        "h264",
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(server_py.parent),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    job = assign_kill_on_close_job(proc)
    lines: list[str] = []
    ready_ev = threading.Event()
    sharpen_on_ev = threading.Event()
    sharpen_off_ev = threading.Event()

    def _read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line.rstrip())
            if "[net] listening on" in line:
                ready_ev.set()
            if "sharpen -> 0.45 (live)" in line:
                sharpen_on_ev.set()
            if "sharpen -> 0.00 (live)" in line:
                sharpen_off_ev.set()

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()

    pose_sock: socket.socket | None = None
    vid_sock: socket.socket | None = None
    try:
        assert ready_ev.wait(timeout=15.0), "server failed to bind sockets:\n" + "\n".join(lines)

        pose_sock = socket.create_connection(("127.0.0.1", POSE_PORT), timeout=3.0)
        vid_sock = socket.create_connection(("127.0.0.1", VIDEO_PORT), timeout=5.0)

        # Send initial pose packet so server starts actively encoding frames.
        pose_sock.sendall(PosePacket(seq_id=1, client_ts_ns=123456, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack())

        def _recv_one_frame(sock: socket.socket) -> int:
            hdr_raw = _recv_exact(sock, FRAME_HDR_STRUCT.size)
            hdr = VideoFrameHeader.unpack(hdr_raw)
            _ = _recv_exact(sock, hdr.payload_len)
            return hdr.frame_id

        fid0 = _recv_one_frame(vid_sock)
        assert fid0 >= 0

        # Toggle PC Sharpen ON and OFF live via stdin while keeping sockets open.
        assert proc.stdin is not None
        proc.stdin.write("SHARPEN 0.45\n")
        proc.stdin.flush()
        assert sharpen_on_ev.wait(timeout=3.0)

        pose_sock.sendall(PosePacket(seq_id=2, client_ts_ns=223456, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack())
        fid1 = _recv_one_frame(vid_sock)
        assert fid1 > fid0

        proc.stdin.write("SHARPEN 0.00\nGAZE 0\n")
        proc.stdin.flush()
        assert sharpen_off_ev.wait(timeout=3.0)

        pose_sock.sendall(PosePacket(seq_id=3, client_ts_ns=323456, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack())
        fid2 = _recv_one_frame(vid_sock)
        assert fid2 > fid1

        # Zero disconnects! Server is still running cleanly with zero 10054 errors.
        assert proc.poll() is None
        assert not any("10054" in ln for ln in lines)
    finally:
        for s in (pose_sock, vid_sock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        terminate_process_tree(proc, job, graceful_stdin_cmd="QUIT\n", timeout_sec=3.0)
        reader.join(timeout=2.0)

    assert proc.returncode == 0
