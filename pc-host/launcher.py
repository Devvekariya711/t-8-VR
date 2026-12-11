"""1-Click GUI Launcher for t-8-VR (auto-starts Desktop VR, supports Media/SteamVR/Wi-Fi)."""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

ROOT_DIR = Path(__file__).resolve().parents[1]
PC_HOST_DIR = Path(__file__).resolve().parent
SERVER_PY = PC_HOST_DIR / "server.py"
VENV_PYTHON = ROOT_DIR / ".venv" / "Scripts" / "python.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

sys.path.insert(0, str(PC_HOST_DIR))
from server import find_adb  # noqa: E402
from steamvr_bridge import find_steamvr_runtime, register_steamvr_driver  # noqa: E402
from webcam_6dof import generate_aruco_board_png, generate_chessboard_png  # noqa: E402
from wifi_discovery import get_local_ipv4_addrs  # noqa: E402


class LauncherApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("t-8-VR Launcher")
        self.root.geometry("540x445")
        self.root.resizable(False, False)
        self.root.configure(bg="#0E141C")

        self.proc: subprocess.Popen[str] | None = None
        self.log_q: queue.Queue[str] = queue.Queue()

        self.link_var = tk.StringVar(value="usb")
        self.mode_var = tk.StringVar(value="desktop")
        self.profile_var = tk.StringVar(value="cool60")
        self.gaze_var = tk.BooleanVar(value=True)
        self.sharpen_var = tk.BooleanVar(value=False)
        self.mirror_var = tk.BooleanVar(value=False)
        self.dof6_var = tk.BooleanVar(value=False)
        self.peek_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="Starting USB Desktop Cinema...")
        self.detail_var = tk.StringVar(value="Phone: checking USB...")
        self.media_path: str | None = None
        self.srt_path: str | None = None

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(150, self._poll_logs)
        self.root.after(250, self.start_stream)

    def _build_ui(self) -> None:
        bg = "#0E141C"
        card = "#16202C"
        fg = "#EAF4FF"
        muted = "#8FB3D4"

        hdr = tk.Frame(self.root, bg=bg, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="t-8-VR", font=("Segoe UI", 16, "bold"), bg=bg, fg="#3EE0FF").pack(side="left")
        tk.Label(
            hdr,
            text="JioDive + Galaxy A35  |  60Hz Cool Default",
            font=("Segoe UI", 9),
            bg=bg,
            fg=muted,
        ).pack(side="left", padx=10, pady=(4, 0))

        # Status box
        st = tk.Frame(self.root, bg=card, padx=12, pady=10, highlightbackground="#25364A", highlightthickness=1)
        st.pack(fill="x", padx=16, pady=(0, 10))
        tk.Label(st, textvariable=self.status_var, font=("Segoe UI", 10, "bold"), bg=card, fg=fg, anchor="w").pack(fill="x")
        tk.Label(st, textvariable=self.detail_var, font=("Consolas", 9), bg=card, fg=muted, anchor="w").pack(fill="x", pady=(3, 0))

        # Mode selector
        mf = tk.Frame(self.root, bg=bg, padx=16, pady=4)
        mf.pack(fill="x")
        tk.Label(mf, text="VR Mode:", font=("Segoe UI", 9, "bold"), bg=bg, fg=muted, width=10, anchor="w").pack(side="left")
        for label, val in (("Desktop", "desktop"), ("Media", "media"), ("SteamVR", "steamvr"), ("MTP Test", "mtp"), ("3D Room", "scene")):
            tk.Radiobutton(
                mf,
                text=label,
                variable=self.mode_var,
                value=val,
                command=self._on_mode_change,
                indicatoron=False,
                bg="#1C2938",
                selectcolor="#1565C0",
                fg=fg,
                activebackground="#23374D",
                activeforeground=fg,
                relief="flat",
                padx=8,
                pady=4,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=2)

        # Refresh profile selector (Cool 60Hz vs Smooth 120Hz)
        pf = tk.Frame(self.root, bg=bg, padx=16, pady=4)
        pf.pack(fill="x")
        tk.Label(pf, text="Refresh:", font=("Segoe UI", 9, "bold"), bg=bg, fg=muted, width=10, anchor="w").pack(side="left")
        for label, val in (("60Hz Cool (Default)", "cool60"), ("120Hz Smooth (Warm)", "smooth120")):
            tk.Radiobutton(
                pf,
                text=label,
                variable=self.profile_var,
                value=val,
                command=self.restart_stream,
                indicatoron=False,
                bg="#1C2938",
                selectcolor="#4A148C",
                fg=fg,
                activebackground="#23374D",
                activeforeground=fg,
                relief="flat",
                padx=10,
                pady=4,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=3)

        # Link selector + options
        lf = tk.Frame(self.root, bg=bg, padx=16, pady=4)
        lf.pack(fill="x")
        tk.Label(lf, text="Connection:", font=("Segoe UI", 9, "bold"), bg=bg, fg=muted, width=10, anchor="w").pack(side="left")
        for label, val in (("USB (Fast & Cool)", "usb"), ("5 GHz Wi-Fi", "wifi")):
            tk.Radiobutton(
                lf,
                text=label,
                variable=self.link_var,
                value=val,
                command=self.restart_stream,
                indicatoron=False,
                bg="#1C2938",
                selectcolor="#00796B",
                fg=fg,
                activebackground="#23374D",
                activeforeground=fg,
                relief="flat",
                padx=10,
                pady=4,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=3)

        of = tk.Frame(self.root, bg=bg, padx=16, pady=4)
        of.pack(fill="x")
        tk.Label(of, text="Options:", font=("Segoe UI", 9, "bold"), bg=bg, fg=muted, width=10, anchor="w").pack(side="left")
        for text, var in (
            ("Gaze Clicker", self.gaze_var),
            ("PC Sharpen", self.sharpen_var),
            ("Spectator Mirror", self.mirror_var),
        ):
            tk.Checkbutton(
                of,
                text=text,
                variable=var,
                command=self.restart_stream,
                bg=bg,
                fg=fg,
                selectcolor="#1C2938",
                activebackground=bg,
                activeforeground=fg,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=(0, 12))

        wf = tk.Frame(self.root, bg=bg, padx=16, pady=2)
        wf.pack(fill="x")
        tk.Label(wf, text="Webcam:", font=("Segoe UI", 9, "bold"), bg=bg, fg=muted, width=10, anchor="w").pack(side="left")
        for text, var in (
            ("Webcam 6DoF (ArUco)", self.dof6_var),
            ("Webcam Peek", self.peek_var),
        ):
            tk.Checkbutton(
                wf,
                text=text,
                variable=var,
                command=self.restart_stream,
                bg=bg,
                fg=fg,
                selectcolor="#1C2938",
                activebackground=bg,
                activeforeground=fg,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=(0, 14))
        self._btn(wf, "Print ArUco Target", self.generate_markers, "#263648").pack(side="right")

        # Utility buttons
        bf1 = tk.Frame(self.root, bg=bg, padx=16, pady=6)
        bf1.pack(fill="x")
        self._btn(bf1, "Pick Video...", self.pick_media_file, "#263648").pack(side="left", padx=(0, 5))
        self._btn(bf1, "Pick .srt...", self.pick_srt_file, "#263648").pack(side="left", padx=5)
        self._btn(bf1, "Phone App", self.launch_phone_app, "#263648").pack(side="left", padx=5)
        self._btn(bf1, "SteamVR Reg", self.install_steamvr_driver, "#263648").pack(side="left", padx=5)

        bf2 = tk.Frame(self.root, bg=bg, padx=16, pady=10)
        bf2.pack(fill="x")
        self._btn(bf2, "Start / Restart Stream", self.restart_stream, "#0277BD").pack(side="left", expand=True, fill="x", padx=(0, 6))
        stop_btn = self._btn(bf2, "Stop", self.stop_stream, "#9E2A2B")
        stop_btn.configure(width=12)
        stop_btn.pack(side="left")

        tk.Label(
            self.root,
            text="Tip: Tap JioDive button = Click / Play-Pause | Hold 0.5s = Recenter Yaw",
            font=("Segoe UI", 8),
            bg=bg,
            fg="#6D8CA8",
        ).pack(side="bottom", pady=(0, 8))

    def _btn(self, parent: tk.Widget, text: str, cmd: object, color: str) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=cmd,  # type: ignore[arg-type]
            bg=color,
            fg="#FFFFFF",
            activebackground=color,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=10,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )

    def _on_mode_change(self) -> None:
        if self.mode_var.get() == "steamvr":
            register_steamvr_driver()
        self.restart_stream()

    def pick_media_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select 2D / 3D / VR180 / VR360 Video",
            filetypes=[("Video Files", "*.mp4 *.mkv *.webm *.mov *.avi"), ("All Files", "*.*")],
        )
        if path:
            self.media_path = path
            self.mode_var.set("media")
            self.restart_stream()

    def pick_srt_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select .srt Subtitle File",
            filetypes=[("SubRip Subtitles", "*.srt"), ("All Files", "*.*")],
        )
        if path:
            self.srt_path = path
            self.restart_stream()

    def install_steamvr_driver(self) -> None:
        ok, msg = register_steamvr_driver()
        if ok:
            messagebox.showinfo("SteamVR Driver", msg)
        else:
            messagebox.showerror("SteamVR Driver", msg)

    def generate_markers(self) -> None:
        board = generate_aruco_board_png()
        chess = generate_chessboard_png()
        messagebox.showinfo(
            "ArUco & Chessboard Generated",
            f"Saved 80x80mm JioDive marker board (print at 100% scale):\n{board}\n\n"
            f"Optional webcam intrinsics chessboard:\n{chess}",
        )

    def launch_phone_app(self) -> None:
        def _run() -> None:
            adb = find_adb()
            if not adb:
                self.log_q.put("DETAIL:adb.exe not found; open t8-VR on your phone manually.")
                return
            try:
                devs = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=12, creationflags=NO_WINDOW)
                if "\tdevice" not in devs.stdout:
                    self.log_q.put("DETAIL:No USB phone detected (open t8-VR on phone or check USB cable).")
                    return
                use_60 = "true" if self.profile_var.get() == "cool60" else "false"
                subprocess.run([adb, "shell", "input", "keyevent", "KEYCODE_WAKEUP"], capture_output=True, timeout=5, creationflags=NO_WINDOW)
                subprocess.run(
                    [adb, "shell", "am", "start", "-n", "com.t8vr.client/.MainActivity", "--ez", "use_60hz", use_60],
                    capture_output=True,
                    timeout=8,
                    creationflags=NO_WINDOW,
                )
                self.log_q.put("DETAIL:Phone app launched cleanly.")
            except Exception as exc:
                self.log_q.put(f"DETAIL:Phone launch note: {exc}")

        threading.Thread(target=_run, daemon=True).start()

    def start_stream(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        py = str(VENV_PYTHON if VENV_PYTHON.is_file() else sys.executable)
        mode = self.mode_var.get()
        is_120 = self.profile_var.get() == "smooth120"
        cmd = [py, "-u", str(SERVER_PY), "--mode", mode, "--fps", "120" if is_120 else "60"]
        if mode == "media" and self.media_path:
            cmd.extend(["--input", self.media_path])
        if self.link_var.get() == "wifi":
            cmd.append("--wifi")
        elif is_120:
            cmd.extend(["--bitrate", "30"])
        if not self.gaze_var.get():
            cmd.append("--no-gaze")
        if self.sharpen_var.get():
            cmd.extend(["--sharpen", "0.45"])
        if self.mirror_var.get():
            cmd.append("--mirror")
        if self.dof6_var.get():
            cmd.append("--6dof")
        if self.peek_var.get():
            cmd.append("--peek")
        if self.srt_path:
            cmd.extend(["--srt", self.srt_path])

        if mode == "steamvr" and find_steamvr_runtime() is None:
            self.status_var.set("SteamVR mode active (waiting — install SteamVR in Steam)")
        elif self.link_var.get() == "wifi":
            addrs = get_local_ipv4_addrs()
            ip = addrs[0][0] if addrs else "LAN"
            self.status_var.set(f"Streaming Wi-Fi ({mode}) | PC IP: {ip}")
        else:
            self.status_var.set(f"Streaming USB ({mode}) | Plug phone & wear JioDive")

        self.proc = subprocess.Popen(
            cmd,
            cwd=str(PC_HOST_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=NO_WINDOW,
        )
        threading.Thread(target=self._reader_thread, args=(self.proc,), daemon=True).start()
        if self.link_var.get() == "usb":
            self.launch_phone_app()

    def _reader_thread(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            clean = line.strip()
            if clean:
                self.log_q.put(f"LOG:{clean}")
        code = proc.poll()
        self.log_q.put(f"EXIT:{code}")

    def _poll_logs(self) -> None:
        try:
            while True:
                msg = self.log_q.get_nowait()
                if msg.startswith("DETAIL:"):
                    self.detail_var.set(msg[7:])
                elif msg.startswith("LOG:"):
                    txt = msg[4:]
                    if "[stat]" in txt:
                        m = re.search(r"fps=\s*([\d.]+).*stream=\s*([\d.]+).*pose=\s*([\d.]+)", txt)
                        if m:
                            self.detail_var.set(f"Live: {m.group(1)} fps | {m.group(2)} Mbps | IMU {m.group(3)} Hz")
                    elif any(tag in txt for tag in ("[adb] ERROR", "[wifi]", "[net] waiting", "[gpu] GL_RENDERER", "[pose] client")):
                        self.detail_var.set(txt[:72])
                elif msg.startswith("EXIT:"):
                    if self.proc is not None and self.proc.poll() is not None:
                        self.status_var.set("Stopped (click Start to resume)")
        except queue.Empty:
            pass
        self.root.after(150, self._poll_logs)

    def stop_stream(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2.5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        self.status_var.set("Stopped")

    def restart_stream(self) -> None:
        self.stop_stream()
        self.root.after(150, self.start_stream)

    def on_close(self) -> None:
        self.stop_stream()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    LauncherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
