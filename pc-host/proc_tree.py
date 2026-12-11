"""Process-tree lifetime management for Windows Python venv shims and capture workers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
from typing import Any

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFO = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _kernel32() -> Any:
    return ctypes.WinDLL("kernel32", use_last_error=True)


def assign_kill_on_close_job(proc: subprocess.Popen[Any]) -> int | None:
    """Attach `proc` to a Win32 Job Object with KILL_ON_JOB_CLOSE so descendants die too."""
    if sys.platform != "win32":
        return None
    k32 = _kernel32()
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.AssignProcessToJobObject.restype = wt.BOOL
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.SetInformationJobObject.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL

    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None

    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k32.SetInformationJobObject(job, _JOB_OBJECT_EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(job)
        return None

    if not k32.AssignProcessToJobObject(job, wt.HANDLE(int(proc._handle))):  # type: ignore[attr-defined]
        k32.CloseHandle(job)
        return None

    return int(job)


def close_job_handle(job_handle: int | None) -> None:
    """Close a Win32 Job Object handle, automatically ending any remaining processes in it."""
    if sys.platform != "win32" or not job_handle:
        return
    try:
        k32 = _kernel32()
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle(wt.HANDLE(job_handle))
    except Exception:
        pass


def terminate_process_tree(
    proc: subprocess.Popen[Any] | None,
    job_handle: int | None = None,
    *,
    graceful_stdin_cmd: str | None = None,
    timeout_sec: float = 1.2,
) -> None:
    """Stop `proc` cleanly via optional stdin command, then hard-kill its entire process tree."""
    try:
        if proc is None:
            return

        if graceful_stdin_cmd and proc.poll() is None and proc.stdin is not None:
            try:
                is_binary = "b" in getattr(proc.stdin, "mode", "")
                payload: Any = graceful_stdin_cmd.encode("utf-8") if is_binary else graceful_stdin_cmd
                proc.stdin.write(payload)
                proc.stdin.flush()
                proc.stdin.close()
                proc.wait(timeout=timeout_sec)
            except Exception:
                pass

        if proc.poll() is None and sys.platform == "win32" and job_handle:
            try:
                k32 = _kernel32()
                k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
                k32.TerminateJobObject(wt.HANDLE(job_handle), 1)
                proc.wait(timeout=0.6)
            except Exception:
                pass

        if proc.poll() is None:
            if sys.platform == "win32":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True,
                        timeout=3.0,
                        creationflags=NO_WINDOW,
                    )
                    proc.wait(timeout=0.6)
                except Exception:
                    pass
            else:
                try:
                    proc.terminate()
                    proc.wait(timeout=min(1.0, timeout_sec))
                except Exception:
                    pass

        if proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
    finally:
        close_job_handle(job_handle)
