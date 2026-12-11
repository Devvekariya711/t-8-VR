# t-8-VR — Complete Project Guide (Status, Features & Every Key/Button)

> Reference verified against the current streamlined codebase on **RTX 4060 Laptop + Samsung Galaxy A35 5G (`SM-A356E`) + JioDive (`JD-003`)**.

---

## 1. Quick Overview: What It Does

`t-8-VR` turns your PC into the VR renderer/encoder and turns your **Galaxy A35** inside **JioDive** into a lightweight **500 Hz IMU sender + hardware HEVC decoder + single-pass OpenGL ES 3.0 Asynchronous Timewarp (ATW), CAS sharpen & lens-warp viewer**. Because heavy 3D rendering stays on the PC (`NVIDIA GeForce RTX 4060`), the phone stays cool at **`60 Hz / 60 fps`** (`32.4 → 36.8 °C` skin over 20 minutes) while running **`3840×1776` (`1920×1776`/eye, ~2K per eye)** over **`30.0 Mbps` USB** (`16.0 Mbps` over `5 GHz` Wi-Fi).

---

## 2. What Work Is Done (Verified in Codebase)

### Chapter 1 — Core Pipeline, Optics, Modes & Launcher (Phases 0–5)
- **Phase 0 — Phone & Sensor Verification:** Confirmed Galaxy A35 `500 Hz` `ICM42632M` gyro/accel, hardware `c2.exynos.hevc` decode (up to `4K 86–87 fps` / `80 Mbps`), `60/120 Hz` AMOLED modes, USB `adb reverse`, and Samsung 85% Battery Protection (`0 mA` pass-through charge).
- **Phase 1 — Ultra-Low-Latency Streaming Engine ([pc-host/server.py](pc-host/server.py), [pc-host/nvenc_encoder.py](pc-host/nvenc_encoder.py), [android-client/app/src/main/java/com/t8vr/client/NetClient.kt](android-client/app/src/main/java/com/t8vr/client/NetClient.kt)):**
  - Dual-TCP protocol (`9944` pose/calib/input, `9945` NVENC HEVC/H.264 stream) over USB `adb reverse` (`30.0 Mbps` default @ `60 fps`, `16.0 Mbps` default on 5 GHz Wi-Fi).
  - Verified **`~40–58 ms`** USB Echo RTT (`59.5–64.6 ms` over 5 GHz Wi-Fi).
- **Phase 2 — Client-Side ATW & JioDive Lens Optics (`VrGlRenderer.kt`, `ImuTracker.kt`, [pc-host/calib.json](pc-host/calib.json)):**
  - `110°` overscan PC render (`3840×1776` default packed SBS = `1920×1776` per eye, `2.70×` pixel supersampling over native `2340×1080`) reprojected onto `96°` viewer FOV using fresh IMU delta rotation (`delta_rot = inv(frame_q) * predicted_q`).
  - Combined single-pass shader for Screen IPD shift (current saved profile: `71.5 mm`), Zoom (`0.87`), radial distortion `k1`/`k2` (`0.55` / `-0.04`), and lateral chromatic aberration (`0.012`).
- **Phase 3 — Real PC Content Sources:**
  - **Virtual Curved Desktop ([pc-host/desktop_capture.py](pc-host/desktop_capture.py)):** Optimus-clean capture worker (`ddagrab` → `gdigrab` → `BitBlt`) over shared memory onto a curved virtual theater screen (`flat`, `sbs`, `ou`, `sbs_immersive`).
  - **GPU VR/3D Media Player ([pc-host/media_player.py](pc-host/media_player.py)):** Planar YUV420p decoding via PyAV onto curved cinema (`flat`, `sbs`, `ou`) or raycast spheres (`vr180`, `vr360`, `vr360_tb`) + built-in demo when no file is passed.
  - **OpenTrack Bridge ([pc-host/opentrack_bridge.py](pc-host/opentrack_bridge.py)):** Real-time UDP pose output (`127.0.0.1:4242`) for cockpit sims and SBS games.
- **Phase 4 — Wireless 5 GHz, Thermal Benchmarking & Cool HUD:**
  - UDP port `9946` PC auto-discovery + manual IP dialog + adaptive bitrate (ABR) backoff & recovery ([pc-host/wifi_discovery.py](pc-host/wifi_discovery.py)).
  - Dual PC + phone thermal/latency profiler ([pc-host/thermal_profile.py](pc-host/thermal_profile.py)) and minimal bottom phone HUD that auto-hides `5s` after connecting.
- **Phase 5 — Native SteamVR Driver, Gaze Mouse & 1-Click Launcher:**
  - Compiled C++ OpenVR DirectMode driver ([steamvr-driver/t8vr/bin/win64/driver_t8vr.dll](steamvr-driver/t8vr/bin/win64/driver_t8vr.dll)), pre-registered in `openvrpaths.vrpath`, verified via DX11 SwapSet harness.
  - Analytical curved-monitor gaze cursor + Windows `SendInput` mouse control ([pc-host/gaze_input.py](pc-host/gaze_input.py)) that yields automatically whenever your physical mouse moves.
  - 1-click GUI launcher ([pc-host/launcher.py](pc-host/launcher.py) / [t-8-VR.bat](t-8-VR.bat) / desktop shortcut).

### Chapter 2 — Optimization, Comfort, Accessibility & 6DoF (Phases 6–9 + Connection Fix)
- **Phase 6.1 — Ground-Truth `240 fps` MTP & `60 Hz` vs `120 Hz` 20-Min Comfort Tests — PASSED:**
  - `240 fps` slow-motion measurement in `--mode mtp` verified `ATW:ON` rotational response within `1` refresh (`~8.3–16.7 ms` vs `64.5–68.0 ms` echo).
  - Equal-baseline 20-minute tests ([comfort_60hz.csv](comfort_60hz.csv), [comfort_120hz.csv](comfort_120hz.csv)): `60 Hz` stayed at `32.4 → 36.8 °C` skin (`221 MHz` GPU), while `120 Hz` reached `33.5 → 39.5 °C` (`~514 MHz` GPU), confirming why `60 Hz` is the cool default and `120 Hz` needs thermal governance for longer runs.
- **Phase 7 — Post-Decode `CAS` Sharpening & Thermal Governor:**
  - Phone-side 5-tap `CAS` sharpening (`CAS:MED 0.55` default, `OFF` / `MED` / `HIGH`) adds sharpness at **`0%` extra NVENC bandwidth** (whereas PC pre-encode `--sharpen 0.45` raised bitrate by `+11.1%`).
  - Automatic 3-stage Thermal Governor ([ThermalGovernor.kt](android-client/app/src/main/java/com/t8vr/client/ThermalGovernor.kt)): Stage 1 software dim (`u_soft_dim = 0.72` keeping OLED hardware `>= 35%`), Stage 2 `120 → 60 Hz` drop synced back to `server.py`, Stage 3 `0.80x` render scale (`1872×864`).
  - Optional 20-minute eye-break reminder (`BRK:20M`).
- **Phase 8 — Spectator Mirror, In-VR Gaze Keyboard, Subtitles & Accessibility:**
  - Capture-excluded left-eye PC preview window ([pc-host/spectator_mirror.py](pc-host/spectator_mirror.py)) using `WDA_EXCLUDEFROMCAPTURE` (`<= 33 Hz`) so Desktop capture never creates an infinity loop.
  - World-locked stereo QWERTY Gaze Keyboard ([VrKeyboardOverlay.kt](android-client/app/src/main/java/com/t8vr/client/VrKeyboardOverlay.kt)) with `650 ms` dwell or tap, UTF-16 `KEYEVENTF_UNICODE` typing, `Win+H` voice dictation, and automatic desktop gaze-mouse pause while typing.
  - `.srt` subtitle parser & outline overlay ([pc-host/subtitles.py](pc-host/subtitles.py)), auto-discovering `<video>.srt` / `.en.srt` in Media mode.
  - Vienot LMS Daltonization color-blind modes (`CB:OFF / PROT / DEUT / TRIT`) and TalkBack labels across all HUD buttons.
- **Wrap-Up Stability, 2K-Eye Supersampling & Sharpness Pass (`Dec 11, 2026`):**
  - Fixed Android OpenGL ES 3.0 `GL_INVALID_OPERATION (0x502)` black screen (`u_kb_tex` sampler unit `0` collision when `KEYBD` closed), removed `onNewIntent -> recreate()` GL teardown, and added `4096×1920` leak-safe Exynos decoder + crop alignment handling.
  - Upgraded default stream to **`3840×1776` (`1920×1776`/eye) @ `60 fps / 60 Hz`**, **`30.0 Mbps` USB** (`16.0 Mbps` Wi-Fi), and `16x` anisotropic filtering on curved desktop mipmaps.
  - Decluttered the Launcher & Android `FIT` drawer by retiring laptop-webcam ArUco `6DoF`/`Peek` from the primary UI (kept only as hidden `--6dof` / `--peek` CLI experiments while future low-power phone-camera `6DoF` waits in the backlog).
  - Fixed cold-ADB startup (`setup_adb_reverse()` enumeration wait + `protocol fault` recovery).
  - **Security & Robustness Fixes (`wifi_auth.py`, `driver_t8vr.cpp`, `media_player.py`, `VideoDecoder.kt`, `server.py`):** Added HMAC-SHA256 Wi-Fi Pair Code auth on both TCP ports (`9944`/`9945`) + brute-force lockout, non-blocking idle pose replacement + SteamVR `KEYBD` typing + SteamVR disconnect pose/button clear (`500 ms`), `winmm.dll` stereo movie audio + frame-accurate `+5s` forward seeking, and `VideoDecoder` overload keyframe resync.
- **Spatial Glass UI & Ergonomics (Phase 1 P0, `Dec 11, 2026`):**
  - Added visionOS-inspired `1280×720` (`~55°` FOV) stereo GL Glass **Control Center** (`MENU`), automatic phone-rendered **Disconnect Recovery Card**, peripheral top-rim alert banners, interruptible critically damped `UiSpring` motion, and subtle `UiSoundEngine` PCM cues ([SpatialUiTokens.kt](android-client/app/src/main/java/com/t8vr/client/SpatialUiTokens.kt), [SpatialSystemOverlay.kt](android-client/app/src/main/java/com/t8vr/client/SpatialSystemOverlay.kt)).
  - Added non-split **Out-of-Headset Flat Setup Lobby** ([PhoneSetupSheet.kt](android-client/app/src/main/java/com/t8vr/client/PhoneSetupSheet.kt)) with USB/Wi-Fi setup, optics/comfort toggles, and a `3 s` JioDive insertion countdown (auto-skipped via `--ez auto_enter_vr true` from `launcher.py`).
  - Added **Recline (Bed)** yaw+pitch recentering ([ImuTracker.kt](android-client/app/src/main/java/com/t8vr/client/ImuTracker.kt)), **Theater Black** lights-out void (`[B]` / `THEATER`), and **Movie Cursor Auto-Hide** (`2.0 s` normal / `1.0 s` Theater idle fade in [gaze_input.py](pc-host/gaze_input.py)).

---

## 3. What Remains (To Test / Future Ideas)

### Ready for You to Run When Wanted
1. **Live SteamVR & OpenXR Test (Phase 6.2):**
   - `driver_t8vr.dll` is built and registered, **but Steam / SteamVR is not installed on this PC yet** (`steamvr_installed: false` from `steamvr_bridge.py --register`).
   - Once you install **Steam + SteamVR** (AppID `250820`), launch SteamVR once and run:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File e:\time-pass\t-8-VR\steamvr-driver\validate_live_steamvr.ps1
     ```
2. **Interactive Comfort Checks in Headset:**
   - Try hands-free URL/text entry using **`KEYBD`** in a live browser window, playback of a real video with a `.srt` file, and a `60-min` sustained run at `120 Hz` if using Smooth mode.

### Future Backlog (When Needed Later)
- **Spatial UI Wave 2+:** PC/Phone file & MediaStore gallery browser, App Library & `KEYBD` live search, and multi-window switching.
- Lightweight low-FPS **on-phone camera `6DoF`** / hand gestures (minimal processing, no laptop webcam/markers).
- External `5V` USB fan + graphite pad cooling mod for sustained `120 Hz`, per-eye measured lens distortion LUT mesh JSON, and multi-GPU / multi-phone profiles.

*(Note: Hard physical limits such as the Galaxy A35 `2340×1080` pixel density / screen-door effect, fixed JioDive lens spacing, `60 Hz` full-persistence blur vs `120 Hz` heat, and outside-in webcam `~50–100+ ms` position latency are documented honestly in [KNOWN_LIMITS.md](KNOWN_LIMITS.md).)*

---

## 4. Complete Key, Touch, HUD & Button Reference

### A. PC Console Hotkeys (While `server.py` Terminal Has Focus)

| Key | What Happens |
| :--- | :--- |
| **`1`** | Switch to **3D Room** (`scene`) |
| **`2`** | Switch to **Virtual Curved Desktop Cinema** (`desktop`) |
| **`3`** | Switch to **VR / 3D Media Player** (`media`) |
| **`4`** | Switch to **SteamVR DirectMode Bridge** (`steamvr`) |
| **`5`** | Switch to **MTP 240 fps Timing Target** (`mtp`) |
| **`F`** | Cycle stereo/projection format (`desktop`: `flat` → `sbs` → `ou` → `sbs_immersive`; `media`: cycles media layout) |
| **`[` / `]`** | Narrow / widen curved cinema screen arc `-5°` / `+5°` (`55°–155°`) |
| **`Space`** | Play / Pause media (and pauses desktop subtitle timer) |
| **`,` / `.`** | Seek `-10s` / `+10s` in Media mode |
| **`G`** | Toggle **Gaze Mouse Clicker** ON/OFF |
| **`B`** | Toggle **Theater Black** lights-out void (`u_floor_brightness = 0.0`) ON/OFF |
| **`S`** | Toggle **PC Pre-Encode Sharpen** (`0.0` ↔ `0.45`) *(intercepted before calibration, so use `Down Arrow` to decrease Zoom)* |
| **`P`** | Toggle **PC Spectator Mirror** window (`WDA_EXCLUDEFROMCAPTURE` left-eye preview) |
| **`L`** | Toggle **`.srt` Subtitles** ON/OFF |
| **`H`** | Toggle **OpenTrack UDP** pose output (`127.0.0.1:4242`) |
| **`A` / `Left Arrow`** | Decrease Screen IPD by `0.5 mm` (`52.0–78.0 mm`, auto-saves) |
| **`D` / `Right Arrow`** | Increase Screen IPD by `0.5 mm` (`52.0–78.0 mm`, auto-saves) |
| **`W` / `Up Arrow`** | Increase Optical Zoom by `0.02` (`0.55–1.30`, auto-saves) |
| **`Down Arrow`** | Decrease Optical Zoom by `0.02` (`0.55–1.30`, auto-saves) |
| **`Q` / `E`** | Adjust primary barrel distortion `k1` `-0.02` / `+0.02` (`-0.25..0.55`, auto-saves) |
| **`Y` / `U`** | Adjust secondary distortion `k2` `-0.02` / `+0.02` (`-0.20..0.30`, auto-saves) |
| **`O` / `I`** | Adjust Chromatic Aberration `CA` `-0.002` / `+0.002` (`0.000..0.040`, auto-saves) |
| **`Z` / `X`** | Adjust 3D virtual camera stereo separation `camIPD` `-2 mm` / `+2 mm` (`20–120 mm`, auto-saves) |
| **`C`** | Toggle calibration crosshair / alignment grid overlay |
| **`R`** | **Recenter** Yaw, 6DoF center & SteamVR pose |
| **`T`** | Toggle **ATW** (Asynchronous Timewarp) ON/OFF |
| **`V`** | Toggle **Lens Distortion Warp** ON/OFF |
| **`M`** | Toggle forward IMU prediction ON/OFF |
| **`K`** | Force-save current calibration to [pc-host/calib.json](pc-host/calib.json) |
| **`Ctrl + C`** | Stop `server.py` cleanly |

---

### B. JioDive Physical Capacitive Button & Phone Touchscreen

| Gesture | What Happens |
| :--- | :--- |
| **Short Tap (`< 0.5s`)** | **If `KEYBD` open:** types the hovered key.<br>**If Desktop connected:** **Left Click** at gaze cursor.<br>**If Media connected:** **Play / Pause**.<br>**If SteamVR connected:** controller **Trigger + A** press.<br>**If disconnected:** recenter phone yaw locally. |
| **Hold `0.5s`** | **Recenter** Yaw, 6DoF center & SteamVR orientation. |
| **Keep Holding to `1.4s`** | Toggle in-VR **Gaze Keyboard (`KEYBD`)** open/closed. |

---

### C. Phone Bottom HUD & `FIT` Drawer Controls

**Bottom Bar (auto-hides `5s` after USB/Wi-Fi connects):**
- **`DIM:35%` / `DIM:15%` / `DIM:70%`:** Cycles AMOLED brightness (`35%` default balances heat and avoids low-brightness PWM flicker).
- **`USB` / `WIFI`:**
  - **Tap:** Switch between USB (`127.0.0.1`) and 5 GHz Wi-Fi (auto-scans UDP `9946`).
  - **Long-press:** Opens dialog to type your PC's Wi-Fi IP manually.
- **`MENU`:** Opens/closes the world-anchored stereo Glass **Control Center** (`Controls` tab: `Recenter View`, `Recline (Bed)`, `Theater Black`, `Movie Cursor`, `Gaze Keyboard`, `60Hz/120Hz`; `Display` tab: `IPD`, `Zoom`, `CAS`, `Bright`; `Comfort` tab: `Thermal Gov`, `20m Break`, `Solid Glass`, `Reduce Motion`, `Color-Blind`, `Reset JioDive Fit`) — hover `850 ms` for dwell or tap to select (`VR MENU` button inside `KEYBD` also opens it).
- **`SETUP`:** Opens the flat out-of-headset **Phone Setup Lobby** (`PhoneSetupSheet`).
- **`FIT`:** Opens/closes the quick calibration & tuning drawer at the top of the screen.
- **`KEYBD` / `KEYBD*`:** Opens/closes the world-locked stereoscopic QWERTY keyboard (automatically pauses Windows desktop gaze cursor while open).
- **`CENTER`:** Recenters Yaw (and Pitch if `Recline (Bed)` is ON) plus 6DoF center.
- **`HIDE` / `HUD`:** Collapses or shows the bottom bar (keeps `HIDE`/`HUD` button accessible).

**Inside `FIT` Drawer:**
- **Row 1:** `IPD -`, `IPD +`, `ZOOM -`, `ZOOM +`.
- **Row 2:**
  - `60Hz COOL` / `120Hz SMOOTH`: Toggle OLED refresh rate (`60 Hz` Cool default vs `120 Hz` low-blur Smooth).
  - `RESET`: Restore JioDive saved defaults (`IPD 71.5 mm`, `Zoom 0.87`, `k1 0.55`, `k2 -0.04`, `CA 0.012`, `CAS:MED`, `CB:OFF`, `GOV:AUTO`, `BRK:20M`, `60Hz`).
- **Row 3:**
  - `CAS:MED` / `CAS:HIGH` / `CAS:OFF`: Cycle phone-side post-decode sharpening (`0.55`, `0.85`, `0.0`).
  - `GOV:AUTO` / `GOV:OFF`: Enable/disable 3-stage automatic Thermal Governor.
  - `BRK:20M` / `BRK:OFF`: Enable/disable 20-minute break reminder banner.
  - `CB:OFF` / `CB:PROT` / `CB:DEUT` / `CB:TRIT`: Cycle Vienot LMS color-blind correction filters.

---

### D. In-VR Gaze Keyboard (`KEYBD`) Keys

- **Hover for `650 ms`** (or short-tap JioDive button / `A` / `R2`) to trigger any key.
- **`Win+H` (top left):** Launches Windows Voice Typing (`LWin + H chord`) on your PC.
- **`DWELL:ON`:** Header toggle to switch dwell-clicking on/off inside the overlay.
- **`X CLOSE` (top right):** Closes the keyboard and resumes desktop gaze mouse control.
- **`BKSP`, `<-`, `->`:** Support hold-repeat every `450 ms`.
- **`SHIFT`, `ENTER`, `TAB`, `SPACE`, `.com` (Shift → `https://`):** Type directly into the focused PC window via Windows `KEYEVENTF_UNICODE` / virtual keys.

---

### E. Bluetooth / USB Gamepad or Media Remote Controls

*(Active whenever `FIT` calibration drawer is closed)*

| Controller Input | What Happens |
| :--- | :--- |
| **`A` / `D-Pad Center` / `Enter` / `R2` (`> 0.55`)** | Type hovered key (`KEYBD` open), **Left Click** (Desktop), **Play/Pause** (Media), **Trigger+A** (SteamVR) |
| **`B`** | **Backspace** (`KEYBD` open), **Right Click** (Desktop), **Grip** (SteamVR) |
| **`L2` (`> 0.55`)** | **Right Click** (Desktop) / **Grip** (SteamVR) |
| **`X` / `Media Play-Pause`** | **Double Click** (Desktop), **Play/Pause** (Media), **Trigger+A** (SteamVR) |
| **`L1` / `Search`** | Toggle **Gaze `KEYBD`** open/closed |
| **`R1`** | Trigger **Windows Dictation (`Win+H`)** |
| **`Y` / `Start`** | **Recenter** Yaw & SteamVR |
| **`Select` / `Menu`** | **`Esc` key** (Desktop) / **SteamVR System Menu** |
| **`D-Pad Up / Down` / `Left Stick Y` / `Hat Y`** | **Vertical Scroll** (`120 ms` repeat rate on axes) |
| **`D-Pad Left / Right` / `Hat X`** | **Seek `-10s` / `+10s`** in Media mode |

---

## 5. How to Launch & Common Commands

- **1-Click GUI:** Double-click the **`t-8-VR`** Desktop shortcut or [t-8-VR.bat](t-8-VR.bat) (launches [pc-host/launcher.py](pc-host/launcher.py) defaulting to **USB Desktop Cinema**, **`60Hz Cool`**, **`2K-Eye Sharp` (`3840×1776`)**, **`30.0 Mbps` HEVC**, with selectors for **Mode**, **Refresh** (`60Hz` / `120Hz`), **Quality** (`2K-Eye Sharp` / `Balanced` / `Cool 1080p`), **Connection** (`USB 30 Mbps` / `5 GHz Wi-Fi 16 Mbps`), Gaze, PC Sharpen, Spectator Mirror, Video/`.srt` picker, Phone App launcher, and SteamVR registration).
- **Recommended CLI (USB `60 Hz` `2K-Eye` `30.0 Mbps` Desktop):**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py
  ```
- **5 GHz Wi-Fi Mode (`16.0 Mbps` default):**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py --wifi
  ```
- **Play a VR/3D/2D Movie (with auto `.srt` detection):**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\python.exe e:\time-pass\t-8-VR\pc-host\server.py "D:\path\to\video_180_sbs.mp4"
  ```
- **Run PC Automated Test Suite:**
  ```powershell
  e:\time-pass\t-8-VR\.venv\Scripts\pytest.exe -v e:\time-pass\t-8-VR\pc-host\tests
  ```
