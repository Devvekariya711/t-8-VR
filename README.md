# t-8-VR — Low-Latency PC-Rendered VR Streamer (Galaxy A35 + JioDive)

Offloads 2-eye 3D rendering to your **RTX 4060 Laptop GPU** (`NVENC` ultra-low-latency HEVC/H.264) while turning your **Samsung Galaxy A35 5G** into a cool-running **500 Hz IMU sender + hardware `MediaCodec` decoder + single-pass OpenGL ES 3.0 ATW/lens-warp viewer** over USB (`adb reverse`).

See [PLAN.md](PLAN.md) for the full hardware telemetry, thermal/latency research, and roadmap.

## Quick Start (1-Click Desktop Launcher)

1. Plug your Galaxy A35 into the PC over USB (USB Debugging enabled; keep **Battery Protection → Maximum** on so battery stops charging at 80–85%).
2. Double-click the **`t-8-VR`** shortcut on your Desktop (or [t-8-VR.bat](t-8-VR.bat)) — it opens the PC launcher, auto-starts **USB Desktop Cinema (60Hz Cool Default)**, and opens **t8-VR** on your phone automatically.
   - **JioDive Physical Clicker:** Short-press to **Left Click** where you look on your curved monitor (or **Play/Pause** in Media mode / **Trigger Click** in SteamVR); **hold `0.5s`** to **Recenter Yaw**.
   - **Bluetooth / USB Gamepad on Phone:** `A`/`Enter`=Click, `B`=Right-Click, `X`=Double-Click, `Y`/`Start`=Recenter, `D-Pad Up/Down`=Scroll, `D-Pad Left/Right`=Seek `-10s/+10s`, `Select`/`Menu`=SteamVR System Menu / Esc.
3. *(Optional SteamVR Setup)* Install **Steam** and **SteamVR**, then run [Setup_SteamVR_Driver.bat](Setup_SteamVR_Driver.bat) (already pre-registered in `%LOCALAPPDATA%\openvr\openvrpaths.vrpath`) and choose **`SteamVR`** in the launcher (or `--mode steamvr`).

## CLI / Advanced Modes (Optional)

   ```powershell
   # Default Cool Mode: Curved PC Desktop Cinema, USB @ 60fps 24 Mbps HEVC, JioDive calibrated optics:
   e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py
   ```

   Optional content & link modes:
   - **Virtual Desktop + OpenTrack (3D SBS games / cockpit sims):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --stereo sbs --opentrack
     ```
   - **VR / 3D Media Player (auto-detects `_180`, `_360`, `_360_tb`, `_sbs`, `_ou` from filename):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py "D:\videos\demo_180_sbs.mp4"
     ```
   - **Untethered 5 GHz Wi-Fi Mode (zero USB cable):**
     ```powershell
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --wifi
     ```
     Then tap **`USB` → `WIFI`** on the phone bottom bar to auto-discover your PC over UDP `9946` (long-press `WIFI` to enter a PC IP manually).
   - **SteamVR Virtual HMD / Calibration Room / Thermal Matrix:**
     ```powershell
     # Full SteamVR DirectMode HMD bridge (after installing SteamVR):
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mode steamvr
     # 3D test room:
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --mode scene
     # Autonomous 30-min 12-combo thermal & latency benchmark:
     e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\thermal_profile.py --matrix --total-minutes 30 --cooldown-sec 30 --out e:\time-pass\t-8-VR\thermal_matrix
     ```

   Live PC Console Keys:
   - `1`: 3D Calibration Room | `2`: Virtual Curved Desktop | `3`: VR Media Player | `4`: SteamVR Bridge
   - `G`: Toggle Hands-Free Gaze Clicker | `F`: Cycle stereo/projection format (`flat` / `sbs` / `ou` / `sbs_immersive` / `vr180` / `vr360` / `vr360_tb`)
   - `[` / `]`: Adjust curved screen arc (`55°–155°`)
   - `Space`: Pause / Resume media | `,` / `.`: Seek `-10s` / `+10s`
   - `R`: Recenter Yaw | `H`: Toggle OpenTrack UDP `127.0.0.1:4242`

4. Open the **t8-VR** app (`com.t8vr.client`) on your Galaxy A35 and slide it into your **JioDive** headset.
   - Runs in finalized cool defaults automatically: **USB + 60 Hz OLED (221 MHz GPU) + 35% Dim + ATW/Lens Warp + Auto-Hide HUD (5s after connecting)**.
   - Streamlined bottom HUD (`5` buttons): **`DIM`** (`35%` / `15%` / `70%`), **`USB`/`WIFI`**, **`FIT`** (`IPD -/+`, `ZOOM -/+`, `RESET`), **`CENTER`**, **`HIDE`**.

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
