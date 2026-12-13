# t-8-VR — Low-Latency PC-Rendered VR Streamer (Galaxy A35 + JioDive)

Offloads 2-eye 3D rendering to your **RTX 4060 Laptop GPU** (`NVENC` ultra-low-latency HEVC/H.264 + `16x` anisotropic mipmaps) while turning your **Samsung Galaxy A35 5G** into a cool-running **500 Hz IMU sender + hardware `MediaCodec` decoder + single-pass OpenGL ES 3.0 ATW/CAS/lens-warp viewer** over USB (`adb reverse`).

See:
- [PROJECT_GUIDE.md](PROJECT_GUIDE.md) — Complete status, features, and every hotkey / JioDive / HUD / gamepad control.
- [PLAN.md](PLAN.md) — Chapter 1 verified architecture & telemetry (`120 Hz` vs `60 Hz` Exynos thermal data).
- [ROADMAP.md](ROADMAP.md) — Chapter 2 & 3 validation, Spatial Shell, Spatial Audio, Phase 13 Voice/Passthrough/Hand-Pinch/6DoF & verification log.
- [KNOWN_LIMITS.md](KNOWN_LIMITS.md) — Honest ground truth separating measured metrics, estimates, and physical hardware limits.

## VR Menu & Work Split

The PC does Windows capture, window placement/curving/scaling, media scanning, app launching, environments, and backdrop blur. The phone remains the stream display and draws only its lightweight head-locked menu, cursor, timewarp, and lens correction. The PC menu tab exposes the Windows Start Menu library, the Windows Videos folder, playback/quality controls, and three saved window slots.

Streaming starts at **30 Mbps**. The host can raise the rate gradually while phone thermal/decoder telemetry and link timing stay healthy; it reduces the rate on heat, decoder backlog, dropped frames, or congestion. The transport ceiling is **68 Mbps over USB** and **80 Mbps over Wi-Fi**. Those ceilings are implementation limits, not measured comfort guarantees; use the phone's automatic thermal governor and stop increasing when its thermal stage rises.

To enable PC window capture, build the native helper from the project root with `powershell -NoProfile -ExecutionPolicy Bypass -File pc-host/native/build_capture.ps1`. App and video lists scan on demand; copy `pc-host/menu.example.json` to `pc-host/menu.json` to set a media folder or quality ceiling.

## Quick Start (1-Click Desktop Launcher)

1. Plug your Galaxy A35 into the PC over USB (USB Debugging enabled; keep **Battery Protection -> Maximum** on so battery stops charging at 80–85%).
2. Double-click the **`t-8-VR`** Desktop shortcut (or [t-8-VR.bat](t-8-VR.bat)) — opens the streamlined PC launcher defaulting to **USB Desktop Cinema @ `60 Hz` Cool**, **`2K-Eye Sharp` (`3840×1776`, `1920×1776`/eye)**, **`30.0 Mbps` HEVC**, and launches **t8-VR** on your phone.
   - **JioDive Physical Clicker:** Short-press to **Left Click** where you look on your curved monitor (or **Play/Pause** in Media mode / **Trigger Click** in SteamVR / **Type hovered key** when `KEYBD` is open); **hold `0.5s`** to **Recenter Yaw**; **keep holding to `1.4s`** to toggle the in-VR **Gaze `KEYBD`**.
   - **Bluetooth / USB Gamepad on Phone:** `A`/`R2`=Click, `B`/`L2`=Right-Click (or Backspace in `KEYBD`), `X`=Double-Click, `L1`/`Search`=Toggle `KEYBD`, `R1`=Windows Dictation (`Win+H`) when `Voice Mic` is `Off` or Push-to-Talk hold when `Voice Mic` is `PTT (R1)`, `Y`/`Start`=Recenter, `D-Pad`/`Hat`/`Left Stick`=Scroll & Seek `-10s/+10s`, `Select`/`Menu`=Control Center / Esc.
3. *(SteamVR DirectMode Driver — Live Validation Ready)* Install **Steam** and **SteamVR**, then run [Setup_SteamVR_Driver.bat](Setup_SteamVR_Driver.bat) or:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File e:\time-pass\t-8-VR\steamvr-driver\validate_live_steamvr.ps1
   ```
   *(Pre-registration & DX11 harness verified locally; live `vrserver.exe` run starts automatically once Steam & SteamVR are installed.)*

## CLI, Quality Presets & Thermal Benchmarking

   ```powershell
   # Default Mode: Curved PC Desktop Cinema, USB @ 60fps 2K-per-eye (3840x1776) 30.0 Mbps HEVC:
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py

   # Quality Presets (native=2340x1080, balanced=3520x1620, 2k=3840x1776 default, max=4096x1888):
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --quality balanced

   # Untethered 5 GHz Wi-Fi 2K-Eye Mode (30 Mbps starting rate, adaptive up to the configured ceiling):
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --wifi --quality 2k
   # Optional: --pin XXXX-XXXX (set custom Pair Code) or --new-pair (rotate Pair Code)

   # Comfort / Motion-Clarity Test: 120fps on USB @ 30.0 Mbps HEVC:
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --fps 120
   ```

   Optional content & diagnostic modes:
   - **Virtual Desktop + OpenTrack (3D SBS games / cockpit sims):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --stereo sbs --opentrack
     ```
   - **VR / 3D Media Player (auto-detects `_180`, `_360`, `_360_tb`, `_sbs`, `_ou` from filename):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py "D:\videos\demo_180_sbs.mp4"
     ```
   - **Spectator Mirror & `.srt` Subtitles (`--mirror`, `--srt`):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mirror --srt "D:\videos\movie.srt"
     ```
   - **240 fps Slow-Motion MTP & PC Pre-Sharpen A/B (`--sharpen`, Windows 150%+ DPI recommended for crisp desktop text):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mode mtp --fps 60
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --sharpen 0.45
     ```
   - **Short thermal smoke log (`nvidia-smi` + ADB, 90 seconds):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\thermal_profile.py --with-server --fps 60 --duration 90 --label comfort_60hz_smoke --out e:\time-pass\t-8-VR\comfort_60hz_smoke.csv
     ```

   Live PC Console Keys:
   - `1`: 3D Room | `2`: Virtual Curved Desktop | `3`: VR Media Player | `4`: SteamVR Bridge | `5`: MTP Timing Target
   - `G`: Toggle Gaze Clicker | `S`: Toggle PC Pre-Sharpen (`0.0`/`0.45`) | `P`: Toggle Spectator Mirror | `L`: Toggle `.srt` Subtitles | `F`: Cycle stereo/projection format (`flat` / `sbs` / `ou` / `sbs_immersive` / `vr180` / `vr360` / `vr360_tb`)
   - `[` / `]`: Adjust curved screen arc (`55°–155°`)
   - `Space`: Pause / Resume media | `,` / `.`: Seek `-10s` / `+10s`
   - `R`: Recenter Yaw | `H`: Toggle OpenTrack UDP `127.0.0.1:4242`

4. Open the **t8-VR** app (`com.t8vr.client`) on your Galaxy A35 and slide it into your **JioDive** headset.
   - Starts in cool defaults automatically: **USB + 60 Hz OLED (`221 MHz` GPU) + 35% Dim + CAS:MED Sharpening + Thermal Governor AUTO + 20-min Break Reminder + ATW/Lens Warp + Auto-Hide HUD (5s after connecting)** (all Phase 13 voice/camera features stay off with zero idle overhead until enabled).
   - **Control Center (`MENU`) & `Settings -> Sensors`:** Header quick buttons **`cc:voice`** (toggles phone-mic `Off`/`PTT`) and **`cc:peek`** (toggles Seated Camera Peek). Inside `Settings -> Sensors` (`st:*`): `Voice Mic` (`Off` / `PTT (R1)` / `Auto VAD`, `16 kHz` IMA-ADPCM), `Cam Peek`, `Passthrough Blend` (`0–100%`), `F8 Immersion Backdrop`, `Hand Pinch Ray`, `Seated Cam 6DoF`, `Recenter 6DoF`, and live `Cam / Skin` readout.
   - Streamlined bottom HUD (`6` TalkBack-labeled buttons): **`DIM`** (`35%` / `15%` / `70%`), **`USB`/`WIFI`**, **`FIT`** (`IPD -/+`, `ZOOM -/+`, `60Hz COOL`/`120Hz SMOOTH`, `RESET`, `CAS:MED`/`HIGH`/`OFF`, `GOV:AUTO`/`OFF`, `BRK:20M`/`OFF`, `CB:OFF`/`PROT`/`DEUT`/`TRIT`), **`KEYBD`** (world-locked 650ms dwell QWERTY + `Win+H` / phone-mic Voice button), **`CENTER`**, **`HIDE`**.

## Optional Phase 13 Dependencies & Fallbacks

Phase 13 features degrade cleanly without crashing if optional external binaries/packages are not installed:
- **`whisper.cpp` (Voice Commands & Dictation):** Resolved via `T8VR_WHISPER_BIN` / `T8VR_WHISPER_MODEL`, then `pc-host/bin/` (`whisper-cli.exe` / `main.exe`) & `pc-host/models/` (`ggml-tiny.en.bin` / `ggml-base.en.bin`), then `PATH`. Absent binary/model returns `""` cleanly.
- **`MediaPipe Hands` (Hand-Pinch Ray):** Uses Python `mediapipe` if installed in `.venv`; cleanly inactive (`available = False`) otherwise.
- **`OpenVINS` (Optional External VIO):** Uses `T8VR_OPENVINS_PIPE` or `ov_msckf` if present; otherwise falls back seamlessly to the built-in `lk_imu` tracker (IMU-derotated Lucas-Kanade optical flow + `500 Hz` IMU SLERP + Kalman filter).

## Development & Verification

- **PC Host Unit & GPU/NVENC Tests (`137/137` — run on AC power / High-Performance GPU for RTX 4060 `ModernGL` tests):**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\pytest.exe -v e:\time-pass\t-8-VR\pc-host\tests
  ```

- **Run Android Unit Tests (`31/31`), Build & Install APK:**
  ```powershell
  Push-Location e:\time-pass\t-8-VR\android-client
  & "$env:USERPROFILE\.gradle\wrapper\dists\gradle-9.5.0-all\aca6g93cdtcf0oapcfka748qh\gradle-9.5.0\bin\gradle.bat" testDebugUnitTest assembleDebug --no-daemon
  Pop-Location
  & "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r e:\time-pass\t-8-VR\android-client\app\build\outputs\apk\debug\app-debug.apk
  ```
