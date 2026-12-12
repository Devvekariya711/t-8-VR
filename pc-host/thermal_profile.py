"""Timed ADB thermal + T8VR latency profiler for comparing USB 60Hz, 120Hz, and 5 GHz Wi-Fi modes."""

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from wifi_discovery import get_local_ipv4_addrs
from proc_tree import terminate_process_tree

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(slots=True)
class TelemetrySample:
    elapsed_s: float
    label: str
    level: int = -1
    status: int = -1
    current_ma: int = 0
    thermal_status: int = -1
    bat_c: float = 0.0
    skin_c: float = 0.0
    ap_c: float = 0.0
    usb_c: float = 0.0
    gpu_mhz: float = 0.0
    disp_fps: float = 0.0
    vid_fps: float = 0.0
    echo_ms: float = 0.0
    dec_ms: float = 0.0
    draw_ms: float = 0.0
    jitter_ms: float = 0.0
    pc_gpu_c: float = 0.0
    pc_gpu_w: float = 0.0
    pc_gpu_mhz: float = 0.0


def find_adb() -> str | None:
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        p = Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
        if p.is_file():
            return str(p)
    return "adb"


def parse_battery_dump(text: str) -> tuple[int, int, float, int]:
    """Return `(level, status, bat_c, current_avg_ma)` from `dumpsys battery`."""
    level = -1
    status = -1
    bat_c = 0.0
    cur_ma = 0
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("level:"):
            level = int(s.split(":", 1)[1].strip())
        elif s.startswith("status:"):
            status = int(s.split(":", 1)[1].strip())
        elif s.startswith("temperature:"):
            bat_c = int(s.split(":", 1)[1].strip()) / 10.0
    m_cur = re.findall(r"current_avg:(-?\d+)", text)
    if m_cur:
        cur_ma = int(m_cur[-1])
    return (level, status, bat_c, cur_ma)


def parse_thermal_dump(text: str) -> tuple[int, float, float, float]:
    """Return `(thermal_status, ap_c, skin_c, usb_c)` from `dumpsys thermalservice`."""
    t_status = -1
    ap_c = skin_c = usb_c = 0.0
    m_st = re.search(r"Thermal Status:\s*(\d+)", text)
    if m_st:
        t_status = int(m_st.group(1))
    for val, name in re.findall(r"Temperature\{mValue=([0-9.-]+),[^}]*mName=([A-Za-z0-9_]+)", text):
        v = float(val)
        if name == "AP":
            ap_c = v
        elif name == "SKIN":
            skin_c = v
        elif name == "USB":
            usb_c = v
    return (t_status, ap_c, skin_c, usb_c)


def parse_t8vr_log_line(text: str) -> tuple[float, float, float, float, float, float]:
    """Parse latest `T8VR` log line into `(disp, vid, echo_ms, dec_ms, draw_ms, jitter_ms)`."""
    lines = [ln for ln in text.splitlines() if "T8VR" in ln and "Echo" in ln]
    if not lines:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    last = lines[-1]

    def _f(pat: str) -> float:
        m = re.search(pat, last)
        return float(m.group(1)) if m else 0.0

    return (
        _f(r"Disp\s+([0-9.]+)"),
        _f(r"Vid\s+([0-9.]+)"),
        _f(r"Echo\s+([0-9.]+)ms"),
        _f(r"Dec\s+([0-9.]+)ms"),
        _f(r"Draw\s+([0-9.]+)ms"),
        _f(r"Jit\s+([0-9.]+)ms"),
    )


def parse_nvidia_smi(text: str) -> tuple[float, float, float]:
    """Return `(gpu_temp_c, power_w, sm_clock_mhz)` from `nvidia-smi --query-gpu=...`."""
    for ln in text.splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) >= 3:
            try:
                return (float(parts[0]), float(parts[1]), float(parts[2]))
            except ValueError:
                continue
    return (0.0, 0.0, 0.0)


def _query_pc_gpu(timeout: float = 1.5) -> tuple[float, float, float]:
    """Query host NVIDIA GPU `(temp_c, power_w, clock_mhz)` for PC/phone thermal comparison."""
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,power.draw,clocks.gr",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            return parse_nvidia_smi(res.stdout)
    except Exception:
        pass
    return (0.0, 0.0, 0.0)


def _adb_shell(adb: str, cmd: str, timeout: float = 3.0) -> str:
    try:
        res = subprocess.run(
            [adb, "shell", cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
        return res.stdout if res.returncode == 0 else ""
    except Exception:
        return ""


def _adb_logcat_t8vr(adb: str, timeout: float = 3.0) -> str:
    try:
        res = subprocess.run(
            [adb, "logcat", "-d", "-t", "20", "-s", "T8VR:*"],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
        return res.stdout if res.returncode == 0 else ""
    except Exception:
        return ""


def collect_sample(adb: str, elapsed_s: float, label: str) -> TelemetrySample:
    bat_raw = _adb_shell(adb, "dumpsys battery")
    th_raw = _adb_shell(adb, "dumpsys thermalservice")
    gpu_raw = _adb_shell(adb, "cat /sys/kernel/gpu/gpu_clock 2>/dev/null")
    log_raw = _adb_logcat_t8vr(adb)

    level, status, bat_c, cur_ma = parse_battery_dump(bat_raw)
    t_status, ap_c, skin_c, usb_c = parse_thermal_dump(th_raw)
    disp, vid, echo_ms, dec_ms, draw_ms, jitter_ms = parse_t8vr_log_line(log_raw)
    pc_gpu_c, pc_gpu_w, pc_gpu_mhz = _query_pc_gpu()

    gpu_mhz = 0.0
    m_gpu = re.search(r"(\d+)", gpu_raw)
    if m_gpu:
        val = int(m_gpu.group(1))
        gpu_mhz = val / 1000.0 if val > 10_000 else float(val)

    return TelemetrySample(
        elapsed_s=round(elapsed_s, 1),
        label=label,
        level=level,
        status=status,
        current_ma=cur_ma,
        thermal_status=t_status,
        bat_c=bat_c,
        skin_c=skin_c,
        ap_c=ap_c,
        usb_c=usb_c,
        gpu_mhz=gpu_mhz,
        disp_fps=disp,
        vid_fps=vid,
        echo_ms=echo_ms,
        dec_ms=dec_ms,
        draw_ms=draw_ms,
        jitter_ms=jitter_ms,
        pc_gpu_c=pc_gpu_c,
        pc_gpu_w=pc_gpu_w,
        pc_gpu_mhz=pc_gpu_mhz,
    )


def summarize_samples(samples: list[TelemetrySample]) -> str:
    if not samples:
        return "No samples collected."
    s0, s1 = samples[0], samples[-1]
    echo_vals = [s.echo_ms for s in samples if s.echo_ms > 0]
    dec_vals = [s.dec_ms for s in samples if s.dec_ms > 0]
    draw_vals = [s.draw_ms for s in samples if s.draw_ms > 0]
    pc_vals = [s.pc_gpu_c for s in samples if s.pc_gpu_c > 0]
    avg = lambda arr: (sum(arr) / len(arr)) if arr else 0.0
    pc_str = f"PC_max={max(pc_vals):.0f}C" if pc_vals else "PC=n/a"
    return (
        f"[summary] n={len(samples)} dur={s1.elapsed_s:.0f}s label={s1.label} | "
        f"BAT {s0.bat_c:.1f}->{s1.bat_c:.1f}C ({s1.bat_c - s0.bat_c:+.1f}C) | "
        f"SKIN {s0.skin_c:.1f}->{s1.skin_c:.1f}C ({s1.skin_c - s0.skin_c:+.1f}C) | "
        f"AP {s0.ap_c:.1f}->{s1.ap_c:.1f}C | {pc_str} | ThStatus={s1.thermal_status} | "
        f"avg Echo={avg(echo_vals):.1f}ms Dec={avg(dec_vals):.1f}ms Draw={avg(draw_vals):.2f}ms"
    )


@dataclass(slots=True)
class MatrixConfig:
    link: str       # "usb" or "wifi"
    hz: int         # 60 or 120
    dim_pct: int    # 15, 35, or 70
    dim_idx: int    # 1=15%, 0=35%, 2=70%

    @property
    def label(self) -> str:
        return f"{self.link}_{self.hz}hz_dim{self.dim_pct}"


@dataclass(slots=True)
class ComboResult:
    label: str
    link: str
    hz: int
    dim_pct: int
    duration_s: float
    bat_start_c: float
    bat_end_c: float
    bat_delta_c: float
    skin_start_c: float
    skin_end_c: float
    skin_delta_c: float
    ap_max_c: float
    thermal_status_max: int
    avg_gpu_mhz: float
    avg_disp_fps: float
    avg_vid_fps: float
    avg_echo_ms: float
    avg_dec_ms: float
    avg_draw_ms: float
    avg_jit_ms: float
    pc_gpu_max_c: float = 0.0


def build_matrix_configs() -> list[MatrixConfig]:
    """Return all 12 combinations of (link, refresh Hz, OLED brightness %) ordered cool-to-warm."""
    dims = ((15, 1), (35, 0), (70, 2))
    configs: list[MatrixConfig] = []
    for dim_pct, dim_idx in dims:
        for hz in (60, 120):
            for link in ("usb", "wifi"):
                configs.append(MatrixConfig(link=link, hz=hz, dim_pct=dim_pct, dim_idx=dim_idx))
    return configs


def compute_matrix_timings(
    total_minutes: float = 30.0,
    cooldown_sec: int = 30,
    n_combos: int = 12,
    run_sec_override: int | None = None,
) -> tuple[int, int]:
    """Compute `(run_sec, cooldown_sec)` per combination so all `n_combos` finish inside `total_minutes`."""
    if run_sec_override is not None:
        return (max(10, run_sec_override), max(0, cooldown_sec))
    total_s = max(120, int(round(total_minutes * 60.0)))
    cool_total = max(0, (n_combos - 1) * max(0, cooldown_sec))
    avail_run = max(n_combos * 10, total_s - cool_total)
    run_s = avail_run // max(1, n_combos)
    return (run_s, max(0, cooldown_sec))


def summarize_combo(cfg: MatrixConfig, samples: list[TelemetrySample]) -> ComboResult:
    s0, s1 = samples[0], samples[-1]
    steady = samples[1:] if len(samples) >= 3 else samples
    avg_pos = lambda vals: (sum(v for v in vals if v > 0) / max(1, sum(1 for v in vals if v > 0))) if any(v > 0 for v in vals) else 0.0
    return ComboResult(
        label=cfg.label,
        link=cfg.link,
        hz=cfg.hz,
        dim_pct=cfg.dim_pct,
        duration_s=s1.elapsed_s,
        bat_start_c=s0.bat_c,
        bat_end_c=s1.bat_c,
        bat_delta_c=round(s1.bat_c - s0.bat_c, 2),
        skin_start_c=s0.skin_c,
        skin_end_c=s1.skin_c,
        skin_delta_c=round(s1.skin_c - s0.skin_c, 2),
        ap_max_c=max(s.ap_c for s in samples),
        thermal_status_max=max(s.thermal_status for s in samples),
        avg_gpu_mhz=round(avg_pos([s.gpu_mhz for s in steady]), 1),
        avg_disp_fps=round(avg_pos([s.disp_fps for s in steady]), 1),
        avg_vid_fps=round(avg_pos([s.vid_fps for s in steady]), 1),
        avg_echo_ms=round(avg_pos([s.echo_ms for s in steady]), 1),
        avg_dec_ms=round(avg_pos([s.dec_ms for s in steady]), 1),
        avg_draw_ms=round(avg_pos([s.draw_ms for s in steady]), 2),
        avg_jit_ms=round(avg_pos([s.jitter_ms for s in steady]), 2),
        pc_gpu_max_c=round(max((s.pc_gpu_c for s in samples), default=0.0), 1),
    )


def _adb_cmd(adb: str, args: list[str], timeout: float = 5.0) -> str:
    try:
        res = subprocess.run([adb, *args], capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
        return res.stdout if res.returncode == 0 else ""
    except Exception:
        return ""


def _write_csv(path: Path, rows: list[Any]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(asdict(rows[0]).keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))


def run_matrix(
    total_minutes: float = 30.0,
    run_sec_override: int | None = None,
    cooldown_sec: int = 30,
    interval_s: int = 10,
    stream_mode: str = "scene",
    wifi_ip: str | None = None,
    out_base: Path = Path("thermal_matrix"),
    limit: int | None = None,
) -> list[ComboResult]:
    """Autonomously test all 12 `(usb/wifi, 60/120Hz, 15/35/70%)` combinations within `total_minutes`."""
    adb = find_adb()
    assert adb is not None

    devs = _adb_cmd(adb, ["devices"])
    if "\tdevice" not in devs:
        raise SystemExit("[matrix] ERROR: No unlocked USB Android device attached (plug USB & check adb devices).")

    win_dump = _adb_cmd(adb, ["shell", "dumpsys", "window", "windows"], timeout=4.0)
    if (
        "isKeyguardShowing=true" in win_dump
        or re.search(r"mCurrentFocus=[^\r\n]*(?:NotificationShade|Keyguard)", win_dump)
    ):
        print(
            "[matrix] WARNING: Phone looks locked or on NotificationShade/Keyguard — "
            "please unlock the screen before starting --matrix so telemetry stays active."
        )

    configs = build_matrix_configs()
    if limit is not None and limit > 0:
        configs = configs[:limit]
    run_s, cool_s = compute_matrix_timings(total_minutes, cooldown_sec, len(configs), run_sec_override)
    detected_ip = wifi_ip
    if not detected_ip:
        addrs = get_local_ipv4_addrs()
        detected_ip = addrs[0][0] if addrs else ""
    if not detected_ip:
        print("[matrix] WARNING: No non-loopback PC Wi-Fi IP detected; Wi-Fi combinations will fail to connect.")

    est_total_min = (len(configs) * run_s + max(0, len(configs) - 1) * cool_s) / 60.0
    print(
        f"[matrix] Starting {len(configs)} combinations | {run_s}s/combo + {cool_s}s black-OLED cooldown "
        f"(~{est_total_min:.1f} min total) | Wi-Fi IP={detected_ip or 'NONE'}"
    )

    all_samples: list[TelemetrySample] = []
    results: list[ComboResult] = []
    pkg_act = "com.t8vr.client/.MainActivity"

    try:
        for idx, cfg in enumerate(configs, start=1):
            print(f"\n=== [{idx}/{len(configs)}] {cfg.label} ({run_s}s) ===")
            srv_proc = _start_benchmark_session(
                adb=adb,
                stream_mode=stream_mode,
                link=cfg.link,
                hz=cfg.hz,
                dim_idx=cfg.dim_idx,
                wifi_ip=detected_ip or "127.0.0.1",
                force_stop_first=(idx == 1),
            )
            samples: list[TelemetrySample] = []
            try:
                samples = run_profile(run_s, interval_s, cfg.label, out_csv=None)
                all_samples.extend(samples)
                if samples:
                    results.append(summarize_combo(cfg, samples))
            finally:
                _stop_proc(srv_proc)

            if idx < len(configs) and cool_s > 0:
                print(f"[cooldown] {cool_s}s pitch-black idle screen (unlocked)...")
                _adb_cmd(adb, ["shell", "am", "start", "-n", pkg_act, "--ez", "cool_idle", "true"], timeout=8.0)
                time.sleep(cool_s)
    except KeyboardInterrupt:
        print("\n[matrix] Interrupted early — writing partial results.")
    finally:
        _adb_cmd(adb, ["shell", "am", "force-stop", "com.t8vr.client"])

    samples_path = Path(f"{out_base}_samples.csv")
    summary_path = Path(f"{out_base}_summary.csv")
    _write_csv(samples_path, all_samples)
    ranked = sorted(results, key=lambda r: (r.skin_delta_c, r.bat_delta_c, r.ap_max_c, r.avg_echo_ms))
    _write_csv(summary_path, ranked)

    print("\n=== RANKED MATRIX SUMMARY (coolest SKIN dT first) ===")
    print(f"{'Combo':<20} | {'BAT dT':>7} | {'SKIN dT':>8} | {'AP max':>6} | {'PC max':>6} | {'GPU':>5} | {'Disp':>4} | {'Vid':>3} | {'Echo':>6} | {'Dec':>5} | {'Draw':>6} | {'Jit':>5}")
    for r in ranked:
        print(
            f"{r.label:<20} | {r.bat_delta_c:+6.2f}C | {r.skin_delta_c:+7.2f}C | {r.ap_max_c:5.1f}C | {r.pc_gpu_max_c:5.1f}C | "
            f"{r.avg_gpu_mhz:4.0f}M | {r.avg_disp_fps:4.0f} | {r.avg_vid_fps:3.0f} | {r.avg_echo_ms:5.1f}m | "
            f"{r.avg_dec_ms:4.1f}m | {r.avg_draw_ms:5.2f}m | {r.avg_jit_ms:4.1f}m"
        )
    if results:
        print(f"[matrix] Saved samples -> {samples_path}")
        print(f"[matrix] Saved summary -> {summary_path}")
    return ranked


def _start_benchmark_session(
    adb: str,
    stream_mode: str,
    link: str,
    hz: int,
    dim_idx: int,
    wifi_ip: str = "127.0.0.1",
    force_stop_first: bool = True,
    bitrate_mbps: float = 30.0,
) -> subprocess.Popen[bytes]:
    """Start `server.py` and launch Android `MainActivity` in locked benchmark settings."""
    server_py = Path(__file__).resolve().with_name("server.py")
    bitrate = str(bitrate_mbps)
    srv_args = [
        sys.executable, "-u", str(server_py),
        "--mode", stream_mode,
        "--fps", str(hz),
        "--bitrate", bitrate,
        "--quality", "2k", "--no-gaze", "--no-adaptive",
    ]
    if stream_mode == "desktop":
        srv_args.append("--synthetic-desktop")
    for port in (9944, 9945):
        _adb_cmd(adb, ["reverse", "--remove", f"tcp:{port}"])
    if link == "wifi":
        srv_args.append("--wifi")

    srv_proc = subprocess.Popen(
        srv_args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.PIPE,
        creationflags=NO_WINDOW,
    )
    time.sleep(2.5)
    _adb_cmd(adb, ["shell", "input", "keyevent", "KEYCODE_WAKEUP"])
    am_args = [
        "shell", "am", "start",
        *(["-S"] if force_stop_first else []),
        "-n", "com.t8vr.client/.MainActivity",
        "--ez", "benchmark", "true",
        "--ez", "auto_enter_vr", "true",
        "--ez", "use_60hz", "true" if hz == 60 else "false",
        "--ez", "wifi_mode", "true" if link == "wifi" else "false",
        "--es", "wifi_host", wifi_ip if link == "wifi" else "127.0.0.1",
        "--ei", "dim_idx", str(dim_idx),
        "--ez", "auto_hide_hud", "false",
    ]
    _adb_cmd(adb, am_args, timeout=8.0)
    time.sleep(3.5)
    return srv_proc


def _stop_proc(proc: subprocess.Popen[bytes]) -> None:
    terminate_process_tree(proc, graceful_stdin_cmd="quit\n", timeout_sec=3.0)


def run_profile(duration_s: int, interval_s: int, label: str, out_csv: Path | None) -> list[TelemetrySample]:
    adb = find_adb()
    assert adb is not None
    samples: list[TelemetrySample] = []
    t0 = time.perf_counter()

    print(
        f"{'Time':>6} | {'Lvl':>3} | {'BAT':>5} | {'SKIN':>5} | {'AP':>5} | {'PC':>4} | {'GPU':>5} | "
        f"{'Disp':>4} | {'Vid':>3} | {'Echo':>6} | {'Dec':>5} | {'Draw':>6} | {'Jit':>5} | Th"
    )
    try:
        while True:
            elapsed = time.perf_counter() - t0
            s = collect_sample(adb, elapsed, label)
            samples.append(s)
            print(
                f"{s.elapsed_s:5.0f}s | {s.level:3d} | {s.bat_c:4.1f}C | {s.skin_c:4.1f}C | {s.ap_c:4.1f}C | "
                f"{s.pc_gpu_c:3.0f}C | {s.gpu_mhz:4.0f}M | {s.disp_fps:4.0f} | {s.vid_fps:3.0f} | {s.echo_ms:5.1f}m | "
                f"{s.dec_ms:4.1f}m | {s.draw_ms:5.2f}m | {s.jitter_ms:4.1f}m | {s.thermal_status}"
            )
            if elapsed >= duration_s:
                break
            next_t = t0 + len(samples) * interval_s
            sleep_s = max(0.05, next_t - time.perf_counter())
            if t0 + duration_s - time.perf_counter() < sleep_s:
                break
            time.sleep(sleep_s)
    except KeyboardInterrupt:
        print("\n[profile] stopped early.")

    if out_csv is not None and samples:
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = list(asdict(samples[0]).keys())
        with out_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for item in samples:
                writer.writerow(asdict(item))
        print(f"[profile] saved CSV -> {out_csv}")

    print(summarize_samples(samples))
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description="t-8-VR Galaxy A35 thermal + latency profiler")
    parser.add_argument("--matrix", action="store_true", help="Autonomously run all 12 (USB/Wi-Fi x 60/120Hz x 15/35/70%%) combinations")
    parser.add_argument("--total-minutes", type=float, default=30.0, help="Target total minutes for --matrix (default: 30)")
    parser.add_argument("--run-sec", type=int, default=None, help="Override seconds per --matrix combination")
    parser.add_argument("--cooldown-sec", type=int, default=30, help="Seconds of pitch-black cooldown between combinations (default: 30)")
    parser.add_argument("--stream-mode", choices=("scene", "desktop"), default="scene", help="PC render workload for --matrix")
    parser.add_argument("--wifi-ip", default=None, help="Override PC LAN IP for Wi-Fi matrix combinations")
    parser.add_argument("--limit", type=int, default=None, help="Optionally run only the first N matrix combinations")
    parser.add_argument("--duration", type=int, default=180, help="Single-run duration in seconds (default: 180)")
    parser.add_argument("--interval", type=int, default=10, help="Sampling interval in seconds (default: 10)")
    parser.add_argument("--label", default="usb_60hz", help="Run label recorded in single-run CSV")
    parser.add_argument("--out", type=Path, default=None, help="Output CSV path (or filename prefix in --matrix mode)")
    parser.add_argument("--with-server", action="store_true", help="Also start server.py + Android app for a clean single-run test")
    parser.add_argument("--bitrate", type=float, default=30.0, help="Fixed benchmark bitrate in Mbps (default: 30)")
    parser.add_argument("--fps", type=int, choices=(60, 120), default=60, help="Refresh rate Hz when --with-server is set")
    parser.add_argument("--link", choices=("usb", "wifi"), default="usb", help="Link mode when --with-server is set")
    parser.add_argument("--mode", choices=("scene", "desktop", "mtp"), default="desktop", help="PC mode when --with-server is set")
    parser.add_argument("--dim-idx", type=int, choices=(0, 1, 2), default=0, help="Dim preset (0=35%%, 1=15%%, 2=70%%) with --with-server")
    args = parser.parse_args()
    if args.matrix:
        out_base = args.out if args.out is not None else Path("e:/time-pass/t-8-VR/thermal_matrix")
        run_matrix(
            total_minutes=args.total_minutes,
            run_sec_override=args.run_sec,
            cooldown_sec=args.cooldown_sec,
            interval_s=args.interval,
            stream_mode=args.stream_mode,
            wifi_ip=args.wifi_ip,
            out_base=out_base,
            limit=args.limit,
        )
    elif args.with_server:
        adb = find_adb()
        assert adb is not None
        addrs = get_local_ipv4_addrs()
        wip = args.wifi_ip or (addrs[0][0] if addrs else "127.0.0.1")
        srv = _start_benchmark_session(adb, args.mode, args.link, args.fps, args.dim_idx, wifi_ip=wip, force_stop_first=True, bitrate_mbps=args.bitrate)
        try:
            run_profile(args.duration, args.interval, args.label, args.out)
        finally:
            _stop_proc(srv)
            _adb_cmd(adb, ["shell", "am", "force-stop", "com.t8vr.client"])
    else:
        run_profile(args.duration, args.interval, args.label, args.out)


if __name__ == "__main__":
    main()
