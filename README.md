# t-8-VR — Low-Latency PC-Rendered VR Streamer (Galaxy A35 + JioDive)

Offloads 2-eye 3D rendering to your **RTX 4060 Laptop GPU** (`NVENC` ultra-low-latency HEVC/H.264) while turning your **Samsung Galaxy A35 5G** into a cool-running **500 Hz IMU sender + hardware `MediaCodec` decoder + single-pass OpenGL ES 3.0 ATW/lens-warp viewer** over USB (`adb reverse`).

See:
- [PLAN.md](PLAN.md) — Chapter 1 verified architecture & telemetry (`46.9–58.3 ms` Echo RTT, `120 Hz` vs `60 Hz` Exynos thermal data).
- [ROADMAP.md](ROADMAP.md) — Chapter 2 Phases 6–10 (`240 fps` MTP measurement, live SteamVR validation, `CAS` sharpening, thermal governor, gaze keyboard, outside-in 6DoF).
- [KNOWN_LIMITS.md](KNOWN_LIMITS.md) — Honest ground truth separating measured metrics, calculated estimates (`~8–16 ms` rotational MTP), and optical/thermal physical ceilings.

## Quick Start (1-Click Desktop Launcher)

1. Plug your Galaxy A35 into the PC over USB (USB Debugging enabled; keep **Battery Protection -> Maximum** on so battery stops charging at 80–85%).
2. Double-click the **`t-8-VR`** Desktop shortcut (or [t-8-VR.bat](t-8-VR.bat)) — opens the PC launcher with **Refresh Profile (`60Hz Cool` @ `24.0 Mbps` default or `120Hz Smooth` @ `30.0 Mbps`)**, auto-starts **USB Desktop Cinema**, and launches **t8-VR** on your phone with matching `use_60hz`.
   - **JioDive Physical Clicker:** Short-press to **Left Click** where you look on your curved monitor (or **Play/Pause** in Media mode / **Trigger Click** in SteamVR / **Type hovered key** when `KEYBD` is open); **hold `0.5s`** to **Recenter Yaw**; **keep holding to `1.4s`** to toggle the in-VR **Gaze `KEYBD`**.
   - **Bluetooth / USB Gamepad on Phone:** `A`/`R2`=Click, `B`/`L2`=Right-Click (or Backspace in `KEYBD`), `X`=Double-Click, `L1`/`Search`=Toggle `KEYBD`, `R1`=Windows Dictation (`Win+H`), `R3`=Toggle Webcam Peek, `Y`/`Start`=Recenter, `D-Pad`/`Hat`/`Left Stick`=Scroll & Seek `-10s/+10s`, `Select`/`Menu`=SteamVR Menu / Esc.
3. *(SteamVR DirectMode Driver — Live Validation Ready)* Install **Steam** and **SteamVR**, then run [Setup_SteamVR_Driver.bat](Setup_SteamVR_Driver.bat) or:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File e:\time-pass\t-8-VR\steamvr-driver\validate_live_steamvr.ps1
   ```
   *(Pre-registration & DX11 harness verified locally; live `vrserver.exe` run starts automatically once Steam & SteamVR are installed.)*

## CLI, Latency Testing & Thermal Benchmarking

   ```powershell
   # Default Cool Mode: Curved PC Desktop Cinema, USB @ 60fps 24.0 Mbps HEVC:
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py

   # Comfort / Motion-Clarity Test: 120fps on USB @ 30.0 Mbps HEVC:
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --fps 120 --bitrate 30
   ```

   Optional content, diagnostic & link modes:
   - **Virtual Desktop + OpenTrack (3D SBS games / cockpit sims):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --stereo sbs --opentrack
     ```
   - **VR / 3D Media Player (auto-detects `_180`, `_360`, `_360_tb`, `_sbs`, `_ou` from filename):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py "D:\videos\demo_180_sbs.mp4"
     ```
   - **240 fps Slow-Motion MTP & PC Pre-Sharpen A/B (`--sharpen`, Windows 150%+ DPI recommended for crisp small desktop text):**
     ```powershell
     # 240 fps camera timing target (Mode 5 / --mode mtp):
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mode mtp --fps 60
     # Optional mild PC pre-encode sharpen A/B (phone CAS:MED default adds sharper text at 0 extra NVENC bits):
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --sharpen 0.45
     ```
   - **Spectator Mirror & `.srt` Subtitles (`--mirror`, `--srt`):**
     ```powershell
     # Left-eye PC preview window (capture-excluded on Windows so Desktop mode won't mirror itself) + external .srt:
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mirror --srt "D:\videos\movie.srt"
     ```
   - **Outside-In PC Webcam 6DoF & Safety Passthrough (`--6dof`, `--peek`):**
     ```powershell
     # Optional camera calibration (uses aruco_chessboard_calib.png):
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\webcam_6dof.py --calibrate-cam

     # Print aruco_jiodive_board.png (80x80 mm at 100% scale) and tape onto JioDive front cover, then stream 6DoF + Peek:
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --6dof --peek
     ```
   - **Untethered 5 GHz Wi-Fi Mode (`10.0 Mbps`):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --wifi
     ```
     Tap **`USB` -> `WIFI`** on the phone bottom bar to auto-discover your PC over UDP `9946` (long-press `WIFI` to enter a PC IP manually).
   - **Equal-Baseline Comfort + Dual PC/Phone Thermal Logger (`nvidia-smi` + ADB):**
     ```powershell
     # Single clean 20-min comfort run logging Phone BAT/SKIN/AP + PC RTX 4060 Temp/W/Clock:
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\thermal_profile.py --with-server --fps 60 --duration 1200 --label comfort_60hz --out e:\time-pass\t-8-VR\comfort_60hz.csv

     # Autonomous 12-combo matrix (USB/Wi-Fi x 60/120Hz x 15/35/70% dim):
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\thermal_profile.py --matrix --total-minutes 30 --cooldown-sec 30 --out e:\time-pass\t-8-VR\thermal_matrix
     ```

   Live PC Console Keys:
   - `1`: 3D Room | `2`: Virtual Curved Desktop | `3`: VR Media Player | `4`: SteamVR Bridge | `5`: MTP Timing Target
   - `G`: Toggle Hands-Free Gaze Clicker | `S`: Toggle PC Pre-Sharpen (`0.0`/`0.45`) | `P`: Toggle Spectator Mirror | `L`: Toggle `.srt` Subtitles | `6`: Toggle Webcam 6DoF | `N`: Toggle Webcam Peek | `F`: Cycle stereo/projection format (`flat` / `sbs` / `ou` / `sbs_immersive` / `vr180` / `vr360` / `vr360_tb`)
   - `[` / `]`: Adjust curved screen arc (`55°–155°`)
   - `Space`: Pause / Resume media | `,` / `.`: Seek `-10s` / `+10s`
   - `R`: Recenter Yaw & 6DoF Center | `H`: Toggle OpenTrack UDP `127.0.0.1:4242`

4. Open the **t8-VR** app (`com.t8vr.client`) on your Galaxy A35 and slide it into your **JioDive** headset.
   - Starts in cool defaults automatically: **USB + 60 Hz OLED (`221 MHz` GPU) + 35% Dim + CAS:MED Sharpening + Thermal Governor AUTO + 20-min Break Reminder + ATW/Lens Warp + Auto-Hide HUD (5s after connecting)**.
   - Streamlined bottom HUD (`6` TalkBack-labeled buttons): **`DIM`** (`35%` / `15%` / `70%`), **`USB`/`WIFI`**, **`FIT`** (`IPD -/+`, `ZOOM -/+`, `60Hz COOL`/`120Hz SMOOTH`, `PEEK`, `RESET`, `CAS:MED`/`HIGH`/`OFF`, `GOV:AUTO`/`OFF`, `BRK:20M`/`OFF`, `CB:OFF`/`PROT`/`DEUT`/`TRIT`), **`KEYBD`** (world-locked 650ms dwell QWERTY + `Win+H` dictation), **`CENTER`**, **`HIDE`**.

## Development & Verification

- **PC Host Unit & GPU/NVENC Tests:**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\pytest.exe -v e:\time-pass\t-8-VR\pc-host\tests
  ```

- **Build & Install Android Client APK:**
  ```powershell
  Push-Location e:\time-pass\t-8-VR\android-client
  & "$env:USERPROFILE\.gradle\wrapper\dists\gradle-9.5.0-all\aca6g93cdtcf0oapcfka748qh\gradle-9.5.0\bin\gradle.bat" assembleDebug --no-daemon
  Pop-Location
  & "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r e:\time-pass\t-8-VR\android-client\app\build\outputs\apk\debug\app-debug.apk
  ```
