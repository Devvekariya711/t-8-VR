# t-8-VR — Complete Engineering Journey Map, UI Encyclopedia & Internal Architecture

> **From "JioImmerse heats my phone & locks me out" -> to a PC-rendered, 60 Hz cool, 500 Hz ATW + `2K`-per-eye Spatial Workspace on Samsung Galaxy A35 (`SM-A356E`) + JioDive (`JD-003`) + RTX 4060 Laptop.**
>
> *Every feature, shader pass, protocol header, bug fix, and UI button below exists for one measured hardware reason.*

---

## Table of Contents
1. [Where We Started — The Problem & Phase 0 Hardware Audit](#1-where-we-started--the-problem--phase-0-hardware-audit)
2. [The Complete Chronological Journey (Phases 1 to 13 + Post-Phase Fixes)](#2-the-complete-chronological-journey)
3. [Measured Hardware Proof — Thermals, Bitrates & Latency](#3-measured-hardware-proof--thermals-bitrates--latency)
4. [Complete UI & Button Encyclopedia (Every Screen, Every Button & WHY)](#4-complete-ui--button-encyclopedia)
5. [Internal Architecture, Workflows & Mind Map (Diagrams)](#5-internal-architecture-workflows--mind-map)

---

## 1. Where We Started — The Problem & Phase 0 Hardware Audit

### Why Stock Phone VR (`JioImmerse`) Failed Us
We started with a passive smartphone VR headset (**JioDive Model `JD-003`**, `~90°` lenses, capacitive bottom-right clicker, no onboard IMU/electronics) and a **Samsung Galaxy A35 5G (`SM-A356E`, Exynos 1380 + ARM Mali-G68 MP5, `2340×1080` AMOLED)** alongside an **RTX 4060 Laptop (i7-13650HX, 32 GB RAM)**.

Running VR natively on the phone failed for four physical reasons:
1. **Severe Thermal Throttling (`3–5 W` passive budget):** Rendering two stereoscopic eyes on Mali-G68 while driving AMOLED brightness (`1.5–4 W`), battery charging heat, and cellular/Wi-Fi traffic inside a foam face enclosure pushed phone `AP` temps past `46 °C` and skin temperatures into Android throttling (`SKIN >= 40.1 °C -> LIGHT throttle`).
2. **Ecosystem Lock-In & Low Visual Quality:** `JioImmerse` locked the headset into curated mobile apps—no PC desktop, no high-bitrate desktop browser streaming, no Windows multi-window multitasking, and no SteamVR/OpenTrack support.
3. **Why a "Naive PC Video Stream" Wasn't Enough Either:** Simply encoding PC video and decoding on Android still leaves a **`~47–65 ms`** round-trip between turning your head and seeing the pixels move (`Gyro -> Net -> PC Render -> NVENC -> Net -> MediaCodec -> Display`). Above `20 ms`, VR looks swimmy and causes cybersickness.
4. **Unexpected Hardware Quirks Found via ADB (`Phase 0` Audit):**
   - **Hidden `100 Hz` Sensor Trap:** `Samsung Game Rotation Vector Sensor` caps at **`100.0 Hz`** (`10 ms` period — slower than the `120 Hz` panel!). We bypassed it and read the raw **`ICM42632M` Gyroscope & Accelerometer at `500.0 Hz` (`2 ms` period)**.
   - **Decoder Zero-Reorder Requirement:** `c2.exynos.hevc.decoder` achieves up to `415 FPS @ 1080p` / `86 FPS @ 4K`, **but reports `feature-low-latency = 0` in Codec2 HAL**. Therefore, `nvenc_encoder.py` explicitly enforces **0 B-frames, VUI `num_reorder_frames=0`, `max_dec_pic_buffering=1`** so Exynos flushes frames immediately without buffering `1–3` frames.
   - **AV1 Trap:** `c2.android.av1*` on A35 is **software-only CPU decode**, which cooks Cortex-A78 cores. We banned AV1 and locked **`HEVC` (`H.265`) / `H.264` hardware decode**.
   - **Battery Protection Trick:** Enabling Samsung **Battery Protection -> Maximum (`80–85%`)** drops USB trickle charge current to **`-1 mA` (`0 mA` net)** over PC USB, eliminating active battery-charging heat without needing a 25W PD PPS wall brick!

---

## 2. The Complete Chronological Journey

### Phase 1 — Offloading 3D to RTX 4060 & Dual-TCP Echo Loop *(Commit `356daa2`)*
- **What we built:** PC OpenGL (`ModernGL`) stereo renderer + direct **`hevc_nvenc`** encoder streaming to an Android `MediaCodec` + OpenGL ES 3.0 viewer over **`adb reverse` USB** (Port `9944` for 32-byte `VRP1` poses + `VRP1`/`VRC1` calibration, Port `9945` for `VRV1` video frames echoing exact `echo_seq_id` and `echo_client_ts_ns`).
- **Why:** Moving 3D geometry & shaders off the phone replaced `~3–6 W` Mali-G68 rendering with Exynos's fixed-function HEVC ASIC decoder, keeping early USB sessions cool (`32.0 °C` battery/sensor baseline) while proving `~31.6 ms` early round-trip echo.

![Phase 1 early 3D test room](docs/journey_assets/01_early_3d_room.png)
*Early Phase 1 stereo 3D test room with live USB telemetry (`ATW:ON | WARP:ON | DIM:35% | CENTER | HIDE`, `Echo 31.6ms | Dec 9.2ms | 24.9 Mbps | 32.0°C`).*

---

### Phase 2 — Solving Swimmy Rotation (`ATW`) & JioDive Optics *(Commit `356daa2`)*
- **What we built:**
  - **Client-Side Single-Pass ATW (`VrGlRenderer.kt`):** PC renders `110°` overscan; right before OLED scanout, the phone queries fresh `500 Hz` predicted IMU (`q_now`), reads the echoed pose embedded in that video frame's `FRAME_HDR_STRUCT` (`q_frame`), and warps texture coordinates in OpenGL via `delta_rot = inv(q_frame) * q_now` onto the `96°` viewer FOV.
  - **JioDive Optical Mesh / Shader:** Single fragment shader handles **`Screen IPD` shift** (`71.5 mm` saved default), **`Optical Zoom`** (`0.87×`), radial barrel pre-distortion **`k1` / `k2`** (`0.55` / `-0.04`), lateral **Chromatic Aberration (`CA 0.012`)**, and a head-locked alignment **`GRID`** (`C` key).
  - **Anti-Shake `ImuTracker.kt`:** Complementary accel+gyro fusion + horizon lock + adaptive One-Euro quaternion filter kills hand/head micro-tremor without adding lag.
- **Why:** Turning **`ATW:OFF`** makes the image drag behind your head (`02_atw_off_test.jpg`), whereas `ATW:ON` + calibrated `IPD/k1/CA` (`03_calib_grid_drawer.png`) locks the virtual world dead-still and fuses both eyes effortlessly through JioDive's lenses.

![Phase 2 ATW OFF drag test](docs/journey_assets/02_atw_off_test.jpg)
*Testing `ATW:OFF`: without client-side rotational warp, fast head turns drag behind at `35.2 ms` network+decode echo.*

![Phase 2 Optical Grid & Calibration Drawer](docs/journey_assets/03_calib_grid_drawer.png)
*Phase 2 head-locked concentric alignment grid, left-cyan / right-orange stereo center dots, and `CALIB` tuning drawer (`IPD`, `ZOOM`, `K1`, `CA`, `SMOOTH`, `PRED`, `GRID`, `RESET`).*

---

### Phase 3 — Real Content: Curved Desktop Cinema, Media Player & OpenTrack *(Commit `356daa2`)*
- **Why:** A 3D test cube room proved the engine, but wasn't useful daily. We needed Windows desktop apps, movies, VR180/360 videos, and game head-tracking without forcing SteamVR.
- **What we built:**
  - **Curved Virtual Monitor (`desktop_capture.py`):** Solved NVIDIA Optimus black-screen desktop capture by running capture in an isolated child process with `SHIM_MCCOMPAT` stripped so Intel UHD reads the laptop display over `ddagrab` (`scale_d3d11`) -> `gdigrab` -> `BitBlt` into lock-free double-buffered shared memory while RTX 4060 composites + encodes. Supports `flat`, `sbs`, `ou`, `sbs_immersive`.
  - **GPU Planar YUV Media Player (`media_player.py`):** Decodes via `PyAV` and uploads raw Y/U/V planes (`upload_yuv420p`) straight to ModernGL shaders—skipping heavy CPU YUV->RGB conversion—supporting curved cinema and equirectangular spherical raycasting (`vr180`, `vr360`, `vr360_tb`).
  - **OpenTrack Bridge (`opentrack_bridge.py`):** Sends 48-byte UDP `127.0.0.1:4242` `yaw/pitch/roll` packets for cockpit sims and non-SteamVR 3D games.

![3840x1776 2K-per-eye Virtual Curved Desktop](docs/journey_assets/04_desktop_2k_sharp.png)
*Crisp `3840×1776` (`1920×1776` per eye) Virtual Curved Desktop Cinema rendered with `16×` anisotropic mipmap filtering and CAS.*

---

### Phase 4 — Untethered 5 GHz Wi-Fi, Adaptive Bitrate & Stress Profiling *(Commits `356daa2`, `8d688b2`)*
- **What we built:**
  - **UDP `9946` Auto-Discovery + Wi-Fi Mode (`wifi_discovery.py`):** Lets the phone find your PC over 5 GHz Wi-Fi automatically (`--wifi`) plus manual IP/Pair entry, inter-frame jitter HUD (`Jit ms`), and **`AdaptiveQualityController`** bitrate scaling.
  - **Thermal Profiler (`thermal_profile.py`):** Automates sequential USB/Wi-Fi × `60/120 Hz` × `15/35/70%` brightness runs while polling `adb dumpsys battery`, `thermalservice`, Exynos Mali GPU clock (`MHz`), and `nvidia-smi` RTX 4060 wattage/temp into CSV.
  - **USB Auto-Recovery (`adb_recovery.py`):** Re-establishes `adb reverse tcp:9944` / `9945` automatically if Windows USB resets drop the tunnel.

---

### Phase 5 — Native SteamVR Driver, Hands-Free Clicker & 1-Click Launcher *(Commit `356daa2`)*
- **What we built:**
  - **C++ OpenVR DirectMode Driver (`steamvr-driver/t8vr/bin/win64/driver_t8vr.dll`):** Exposes `IServerTrackedDeviceProvider`, `IVRDisplayComponent`, `IVRDriverDirectModeComponent` (RTX 4060 LUID matched, D3D11 shared texture SwapSets), `60 Hz` vsync/pose pacing, and a 3DoF gaze controller. Verified in DX11 `test_driver_harness.exe` *(live `vrserver.exe` run still awaits installing SteamVR)*.
  - **Hands-Free JioDive Clicker & Gaze Mouse (`gaze_input.py`):** Analytical curved-monitor raycast cursor + `Windows SendInput` clicks/scrolls that **automatically yield** whenever you nudge your physical mouse. JioDive capacitive button gives `< 0.5 s` Left-Click / Play-Pause, `0.5 s` Recenter Yaw, `1.4 s` Gaze Keyboard.
  - **1-Click Desktop Launcher (`pc-host/launcher.py`, `t-8-VR.bat`):** Clean GUI so you never need PowerShell to start/restart streams, switch presets, pick `.mp4`/`.srt` files, or auto-launch the phone app.

![1-Click PC GUI Launcher](docs/journey_assets/05_pc_launcher.jpg)
*1-Click `t-8-VR Launcher` GUI on Windows (Desktop/Media/SteamVR/MTP/3D Room modes, `60Hz Cool` vs `120Hz Smooth`, `2K-Eye Sharp`, `USB 30M` vs `5 GHz Wi-Fi`, and live toggles).*

---

### Phase 6 — Ground-Truth Empirical Validation *(Commits `5614cc7`, `fef1ffb`)*
- **Why:** Earlier MTP numbers (`~8–16 ms`) were theoretical estimates, and we didn't know how `120 Hz` actually aged thermals over 20 minutes vs `60 Hz`.
- **What we proved on real hardware:**
  - **240 fps Slow-Motion MTP (`--mode mtp`):** Filmed the screen at `240.0 fps` (`4.17 ms/frame` on Pixel 8a, `06_mtp_240fps_slowmo.png`). Proved `ATW:ON` reverses head-locked bars within **`1` display refresh (`~8.3–16.7 ms`; cross-corr peak `0–2` frames, `r = 0.87–0.91`)**, while full pipeline Echo sat at `64.5–68.0 ms`.
  - **Equal-Baseline 20-Min Comfort Comparison:** `60 Hz` stayed locked at **`221.0 MHz` Mali GPU** (`SKIN 32.4 -> 36.8 °C`), whereas `120 Hz` jumped to **`513.9 MHz` avg GPU** (`221–650 MHz`, `SKIN 33.5 -> 39.5 °C`, approaching the `40.1 °C` throttle wall). **Decision:** Lock **`60 Hz Cool` as default** and offer `120 Hz` with thermal governance.

![240 fps Slow-Motion MTP Contact Sheet](docs/journey_assets/06_mtp_240fps_slowmo.png)
*`240 fps` slow-motion verification strip proving world-locked `ATW:ON` updates within 1 screen refresh instead of waiting for PC round-trip echo.*

---

### Phase 7 — Bandwidth-Free Sharpness (`CAS`) & 3-Stage Thermal Governor *(Commits `83713fe`, `5d937e3`)*
- **Why pre-sharpen on PC was worse:** Testing `--sharpen 0.45` on the PC before NVENC increased H.265 stream bitrate by **`+11.1%`** (`21.33 -> 23.71 Mbps`) because sharp edges cost more bits!
- **What we built:**
  - **Phone Post-Decode 5-Tap `CAS` (`VrGlRenderer.kt`):** Runs inside the same GL fragment pass on the phone (`CAS:MED 0.55` default, `CAS:HIGH 0.85`, `CAS:OFF`) -> **sharpens text at `0%` extra NVENC bitrate**.
  - **Physically Valid 3-Stage `ThermalGovernor.kt`:** Drops the actual hardware power consumers in order:
    - Stage 1 (`SKIN >= 39.5 °C` / `AP >= 45.0 °C`): Softwareshader dim `u_soft_dim = 0.72` *(keeps AMOLED hardware >= 35% to avoid low-brightness PWM eye strain)*.
    - Stage 2 (`SKIN >= 41.0 °C` / `LIGHT` status >= 30s): Drop `120 -> 60 Hz` (halves GPU clock `514 -> 221 MHz`) and ask PC to cap FPS at `60`.
    - Stage 3 (`SKIN >= 42.5 °C` / `MODERATE`): Scale render buffer `0.80×` (`1872×864`). **Commit `5d937e3` fixed IPD shrinking during `0.80×` scaling** by computing `eyeAspect` from invariant physical window metrics instead of scaled GL surface pixels!

---

### Phase 8 — Gaze Keyboard, Spectator Mirror, Subtitles & Accessibility *(Commit `7f6553c`)*
- **What we built:**
  - **World-Locked Stereo QWERTY Keyboard (`VrKeyboardOverlay.kt`):** Hover `650 ms` dwell (or tap JioDive/controller `A`), auto-pauses Windows desktop gaze cursor while typing, sends `KEYEVENTF_UNICODE` directly to Windows (or local search text to `HOME_APPS`/`HOME_MEDIA`), includes `Win+H` / Voice button (`07_gaze_keyboard.png`).
  - **Spectator Mirror (`spectator_mirror.py`):** Capture-excluded left-eye window using Win32 `WDA_EXCLUDEFROMCAPTURE` so Desktop capture doesn't recursively mirror itself.
  - **Subtitles & Accessibility (`subtitles.py`):** Auto-discovers `.srt` alongside videos, adds **Vienot LMS Color-Blind Daltonization** (`Protan`/`Deut`/`Trit`), TalkBack `contentDescription` labels, and `BRK:20M` eye-break banner.

![World-Locked Stereo Gaze Keyboard](docs/journey_assets/07_gaze_keyboard.png)
*Phase 8 stereo QWERTY Gaze Keyboard anchored cleanly in front of the user (`650 ms` dwell ring, `Win+H`, `DWELL:ON`, `VR MENU`, `X CLOSE`).*

---

### Phase 9, Security Hardening & `2K-Eye` Clarity Upgrade *(Commits `0d63b1f`..`72125b9`)*
- **What we built & fixed:**
  - **Webcam ArUco `6DoF` (`webcam_6dof.py`):** Built outside-in PC webcam `6DoF` + Guardian boundary (`--6dof`/`--peek`), then tucked it into hidden CLI flags after streamlining the UI so casual daily use stays clutter-free until phone-cam `6DoF` in Phase 13.
  - **Black-Screen Root Fixes (`27b9292`):** Eliminated `GL_INVALID_OPERATION (0x502)` (texture unit `0` collision between `u_kb_tex` `sampler2D` and `samplerExternalOES` when `KEYBD` closed), removed `onNewIntent -> recreate()` GL teardown, and fixed `4096×1920` Exynos crop/stride leaks.
  - **`2K-Eye` Default Upgrade:** Raised default render resolution to **`3840×1776` (`1920×1776` per eye, `2.70×` supersampling over native `2340×1080`)**, **`30.0 Mbps` HEVC USB** (`16.0 Mbps` Wi-Fi), and **`16×` anisotropic filtering** on the curved monitor.
  - **Security & Stability (`wifi_auth.py`, `8f29bb8`, `72125b9`):** Added **HMAC-SHA256 Pair PIN auth** + lockout on BOTH `9944` & `9945`, fixed idle pose accept blocking, SteamVR disconnect pose/button clear (`500 ms`), SteamVR `KEYBD` input routing, `winmm.dll` movie audio + accurate forward `+5s` seek, decoder overload IDR resync, and Windows process-tree orphan cleanup (`Job Object`).

---

### Spatial Glass UI (`visionOS`-Inspired `P0`) & Out-of-Headset Setup *(Commit `e832de9`)*
- **Why:** Small Android `AlertDialog`/HUD buttons are hard to hit inside lenses (`< 3°` target size) and show 2D overlays poorly. Apple's spatial UI patterns gave us crisp angular sizing (`1280×720` frame mapped to `~55°` FOV), directional bevel glass, spring inertia, and eye-tracking alternatives (head-gaze + dwell + One-Euro + gamepad).
- **What we built:**
  - **`PhoneSetupSheet.kt`:** Apple-styled flat phone screen before sliding phone into JioDive (USB/Wi-Fi, IP & Pair PIN, 60/120Hz, CAS, Brightness, Recline, Solid Glass, Reduce Motion, `3s` insertion countdown + immediate enter). Later pinned bottom CTA bar (`Setup Fix`) so `5 GHz Wi-Fi` inputs never push `Enter VR Now` offscreen (`08_setup_usb.png`, `09_setup_wifi_pinned.png`).
  - **Phone SDF Glass Renderer (`MenuRenderer.kt`, `panel.frag`):** `32×8` curved vector SDF panels, directional top-left specular edge, Lucide bitmap icon atlas, crisp white text, `0` GL overhead when closed, AND **local phone-rendered Disconnect Recovery Card** (`10_disconnect_recovery.png`) so taking off or turning off the PC never traps you in a black screen.
  - **Core Comfort Ergonomics:** **Recline (Bed)** yaw+pitch recentering, **Theater Black** void, and **Movie Cursor Auto-Hide** (`2.0 s` normal / `1.0 s` Theater stillness).

![Phone Setup Sheet USB Mode](docs/journey_assets/08_setup_usb.png)
*Out-of-headset `PhoneSetupSheet` in USB mode (`PC Connected · 30.6°C`).*

![Phone Setup Sheet Wi-Fi Mode Pinned CTA](docs/journey_assets/09_setup_wifi_pinned.png)
*Out-of-headset `PhoneSetupSheet` in `5 GHz Wi-Fi` mode with fixed pinned `Insert Phone (3s)` & `Enter VR Now` footer.*

![Phone-Rendered Disconnect Recovery Card](docs/journey_assets/10_disconnect_recovery.png)
*Phone-rendered SDF Glass `Connection lost` recovery card when PC host is stopped or cable is unplugged.*

![Control Center Glass UI](docs/journey_assets/11_control_center.png)
*Latest `Control Center` floating inside Curved Desktop Cinema with quick Voice/Peek toggles, workspace launchers, environment pills, sliders, and IPD/Zoom steppers.*

---

### Phases 10–12 — Spatial Shell, Skyboxes, Spatial Audio & Freeform Windows *(Commits `1393fd6`, `5f44c0c`)*
- **Phase 10 (`P1Screens.kt`, `ThumbAtlas.kt`, `window_capture.py`, `t8vr_capture.dll`):**
  - Paged `3×2` **PC Apps** (`12_home_apps.png`) & **Media Library** (`13_home_media.png`) with `1024×512` 6-slot LRU thumbnail atlas (GL Unit 7) and local gaze-keyboard search.
  - **3-Slot WGC `Window Displays` (`14_windows_3slots.png`):** Capture individual Windows windows independently (`t8vr_capture.dll`) without showing the whole desktop (`Left -60°`, `Center 0°`, `Right +60°`), synced `_blur_backdrop` & `~1 Hz` `sceneLuminance` tinting.
- **Phase 11 (`skybox_env.py`, `media_session.py`, `depth_card.py`):**
  - Replaced plain rooms with **`2048×1024` equirectangular `"studio"` / `"lounge"` / `"cinema"` / `"custom"` 360° skyboxes** (`15_skybox_360_room.png`) + `Immersion` dial + **`+0.364 ms` GPU edge-weighted Theater Ambient Glow**.
  - Added FFmpeg-free still/`180°/360°` **Photo Gallery** & cached **`2.5D` Depth Cards** (`MiDaS_small` ONNX / OpenCV disparity vertex displacement).
- **Phase 12 (`spatial_audio.py`, `audio_capture.cpp`, `clock_sync.py`, `lens_lut.py`, `clipboard_sync.py`, `clip_recorder.py`):**
  - Built native **WASAPI loopback spatial audio (`t8vr_audio.dll`)** -> Woodworth ITD & head-shadow ILD binaural mixer -> `VRAU` `48 kHz` IMA-ADPCM downlink to `PhoneAudioSink.kt` (`PC / Phone / Both`).
  - Upgraded 3 windows to full **Freeform `(yaw, pitch, dist, scale, curved)`** placement (`Place Here`, `Panorama 3x`, automatic `4 Hz` WGC idle throttle when minimized or `> 76°` off-axis) + **`132°` Ultrawide** mode.
  - Added **`VRS1` PTP clock sync** tuning ATW prediction, **`17×17` `RGBA8` bilinear Lens LUT mesh** (`42mm Aspheric` lens profile), **Win32↔Android clipboard sync**, zero-overhead **`.mp4` Annex-B clip recorder**, GPU probing (`encoder_probe.py`), and `profiles/samsung_SM-A356E.json`.

![PC Apps 3x2 Paged Grid](docs/journey_assets/12_home_apps.png)
*`PC Apps` `3×2` paged SDF glass catalog scanning 228 Windows Start Menu shortcuts with extracted icons.*

![Media Library 3x2 Grid](docs/journey_assets/13_home_media.png)
*`Media Library` `3×2` grid displaying decoded video thumbnails and format tags (`FLAT`, `SBS`, `VR180`, `VR360 TB`).*

![3-Slot WGC Window Displays](docs/journey_assets/14_windows_3slots.png)
*`Window Displays` multi-window workspace capturing 3 live Windows (`Left -60°`, `Center 0°`, `Right +60°`) independently via `t8vr_capture.dll`.*

![360 Equirectangular Studio Skybox](docs/journey_assets/15_skybox_360_room.png)
*Phase 11 equirectangular 360° living-room skybox with `Control Center` glass HUD running on Galaxy A35 (`Draw 1.92–2.39 ms`).*

![Mode Switcher and Thermal Governor Toast](docs/journey_assets/16_mode_switcher_thermal.png)
*`PC Viewing Mode` switcher and peripheral top-rim `ThermalGovernor` Stage 3 toast (`"Phone is hot, take a break"` at `G3`).*

| `Settings -> Display` | `Settings -> Comfort` | `Settings -> System` |
| :---: | :---: | :---: |
| ![Settings Display](docs/journey_assets/17_settings_display.png) | ![Settings Comfort](docs/journey_assets/18_settings_comfort.png) | ![Settings System](docs/journey_assets/19_settings_system.png) |

---

### Phase 13 + Post-Phase Stability, Pipelined NVENC & Upright Camera Fix *(Commit `6eda760`)*
- **Why low-heat order mattered:** Instead of turning the phone camera on continuously (heavy heat), Phase 13 implemented sensors in strict heat order, keeping **0 idle threads & 0 camera heat when off**:
  1. **13.1 Phone-Mic Voice Commands & Dictation (`MicUplink.kt`, `voice_whisper.py`):** Zero-camera `16 kHz` IMA-ADPCM (`4:1`) uplink via isolated `UplinkSendQueue` (`Off` / `PTT R1` / `Auto VAD`), supporting `"open media"`, `"recenter"`, `"peek on/off"`, `"play/pause"`, search, and Unicode dictation (`whisper.cpp` optional with clean empty fallback).
  2. **13.2 Seated Passthrough Peek & `F8` Backdrop (`PhoneCameraPipeline.kt`, `VrGlRenderer.kt` Unit 8):** Renders Camera2 `SurfaceTexture` directly into the VR shader (`u_cam_tex`) with **zero camera network uplink** (`LumaDimStateMachine` warns if room `luma01 < 0.14` for `2 s`).
  3. **13.3 Low-FPS Hand-Pinch Ray (`hand_pinch.py`):** Streams `240×180` JPEG (`<= 20 fps` USB / `<= 15 fps` Wi-Fi) to PC `MediaPipeHandDetector` (`OneEuroFilter`, pinch hysteresis `<= 0.34` x2 / `>= 0.48`), stepping down cleanly at `38.5 °C` (`10 fps`) & `40.0 °C` (`0 fps`).
  4. **13.4 Seated `6DoF` & Guardian (`phone_vio_6dof.py`):** Fuses `500 Hz` IMU SLERP with `160×120` LK optical flow + stationary yaw-bias lock + seated clamps (`±0.42 m` X/Z, `±0.28 m` Y) + `Guardian` boundary (`0.30..0.46 m`) + smooth `3DoF` fallback (`tau = 0.55 s`).
- **Critical Live Fixes Verified Right Before Git Push:**
  - **Thread-2 Pipelined NVENC (`3` `RenderSlot` ping-pong buffers) + `256 KB` `BufferedInputStream`:** Cut USB `tx` socket write overhead down to **`0.07–0.56 ms`**.
  - **Galaxy A35 ABR Thermal Fix (`adaptive_quality.py`):** Fixed A35 `headroom = 0.80` (`MODERATE=0.90, LIGHT=0.833`) wrongly triggering `"Phone thermal limit"` bitrate cuts at `34.6 °C`.
  - **Camera Left-90° (`90° CCW`) Fix (`VrGlRenderer.kt`, `MainActivity.kt`):** Logged real hardware `SurfaceTexture.getTransformMatrix` (`0,-1; -1,0; 1,1`) on A35 (`ROTATION_90`). Added `u_cam_rot_steps` (`steps = 3` -> `rotCamUv = vec2(camUv.y, 1.0 - camUv.x)`) dynamically tied to display rotation, turning the sideways camera feed (`20_cam_before_rotation.png`) **100% upright (`22_cam_after_left90.png`)** while confirming raw `ImageReader` `240×180` JPEG uplink (`23_cam_uplink_jpeg.jpg`) was already landscape-upright!

| Before Rotation Fix (`90° CW`) | `Settings -> Sensors` Active | After Left-90° Fix (`Upright`) | Raw `240×180` Uplink (`MediaPipe` / VIO) |
| :---: | :---: | :---: | :---: |
| ![Before rotation](docs/journey_assets/20_cam_before_rotation.png) | ![Sensors tab](docs/journey_assets/21_sensors_tab_active.png) | ![After left 90 fix](docs/journey_assets/22_cam_after_left90.png) | ![Raw uplink](docs/journey_assets/23_cam_uplink_jpeg.jpg) |

---

## 3. Measured Hardware Proof — Thermals, Bitrates & Latency

### A. Automated 12-Run Thermal & Link Matrix (`thermal_matrix_summary.csv`, `2 min/config`)
*Why `60 Hz Cool + USB + 35% Dim` became our rock-solid default:*

| Config Label | Link | OLED Hz | Dim % | Skin Start -> End (`ΔT`) | AP Max (°C) | Avg Mali GPU | Echo RTT | Draw ms | Throttle Max |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`usb_60hz_dim15`** | USB | 60 | 15% | `34.6 -> 35.2 °C` (`+0.6`) | `38.5` | `221.0 MHz` | `51.5 ms` | `8.07 ms` | `0` |
| **`usb_60hz_dim35`** *(Sweet Spot)* | **USB** | **60** | **35%** | **`38.2 -> 38.4 °C` (`+0.2`)** | **`43.6`** | **`221.0 MHz`** | **`58.3 ms`** | **`7.51 ms`** | **`0`** |
| `usb_60hz_dim70` | USB | 60 | 70% | `39.5 -> 39.5 °C` (`+0.0`) | `44.3` | `221.0 MHz` | `54.6 ms` | `8.25 ms` | `1` *(HOT)* |
| `usb_120hz_dim15` | USB | 120 | 15% | `36.2 -> 37.7 °C` (`+1.5`) | `44.2` | `493.4 MHz` | `51.1 ms` | `3.68 ms` | `0` |
| `usb_120hz_dim35` | USB | 120 | 35% | `38.3 -> 39.4 °C` (`+1.1`) | `46.2` | `452.8 MHz` | `50.9 ms` | `4.62 ms` | `0` |
| `usb_120hz_dim70` | USB | 120 | 70% | `39.5 -> 40.5 °C` (`+1.0`) | `46.5` | `531.3 MHz` | `46.9 ms` | `4.51 ms` | `1` *(HOT)* |
| `wifi_60hz_dim35` | Wi-Fi | 60 | 35% | `37.8 -> 38.9 °C` (`+1.1`) | `43.9` | `221.0 MHz` | `63.2 ms` | `9.13 ms` | `0` |
| `wifi_120hz_dim35` | Wi-Fi | 120 | 35% | `38.9 -> 40.4 °C` (`+1.5`) | `46.4` | `468.5 MHz` | `60.1 ms` | `4.13 ms` | `1` *(HOT)* |
| `wifi_120hz_dim15` | Wi-Fi | 120 | 15% | `37.0 -> 39.1 °C` (`+2.1`) | `45.0` | `499.2 MHz` | `119.3 ms` *(RF jit `17.3ms`)* | `3.45 ms` | `0` |

### B. Equal-Baseline Sustained Benchmarks
- **20-Minute `60 Hz` Cool USB (`comfort_60hz.csv`):** `SKIN 32.4 -> 36.8 °C` (`+4.4 °C`), `BAT 31.0 -> 34.5 °C`, Mali GPU locked `221.0 MHz`, `Th = 0`, RTX 4060 max **`61.0 °C` (`7.22 W` avg)**.
- **20-Minute `120 Hz` Smooth USB (`comfort_120hz.csv`):** `SKIN 33.5 -> 39.5 °C` (`+6.0 °C`, rising `~0.1 °C/min`), `BAT 32.9 -> 37.0 °C`, Mali GPU `513.9 MHz` avg, `Th = 0`, RTX 4060 max **`62.0 °C` (`7.34 W` avg)**.
- **15-Minute Phase 10 Multi-Window / Spatial UI Soak (`885 s` USB `60 Hz` `2K-Eye` `30 Mbps`):** `SKIN 34.7 -> 37.4 °C`, `BAT 32.7 -> 34.4 °C`, `Echo 48.2 ms` avg, `Dec 13.6 ms` avg, `Draw 3.95 ms` avg, `Th = 0`, PC max **`48 °C`**.
- **PC Pre-Encode Sharpen vs. Phone `CAS`:** `--sharpen 0.45` increased stream bitrate `+11.1%` (`21.33 -> 23.71 Mbps`), whereas Phone `CAS` added `0%` bitrate overhead.

---

## 4. Complete UI & Button Encyclopedia

### Screen 1 — PC GUI Launcher (`t-8-VR Launcher`, `pc-host/launcher.py`)
*(Screenshot: [05_pc_launcher.jpg](docs/journey_assets/05_pc_launcher.jpg))*

| Control / Group | Button / Toggle | What It Does | **WHY We Added It** |
| :--- | :--- | :--- | :--- |
| **VR Mode** | `Desktop` *(Default)* | Starts curved Virtual Monitor (`ddagrab`/`gdigrab`) | Lets you use any Windows browser/app in VR without SteamVR |
| | `Media` | Plays 2D/SBS/OU/VR180/VR360 video or demo via `PyAV` | Zero CPU RGB conversion cinema & 180°/360° player |
| | `SteamVR` | Registers OpenVR driver & streams DX11 SwapSets | Bridges native PC VR games (`driver_t8vr.dll`) |
| | `MTP Test` | Renders high-contrast timing/parity strip (`240 fps` target) | Lets you empirically verify real slow-mo `ATW` latency |
| | `3D Room` | Lightweight local ModernGL 3D test room | Baseline calibration, IPD/k1 testing, and low-load benchmarks |
| **Refresh** | `60Hz Cool (Default)` | Streams `60 fps`, locks A35 panel at `60 Hz` | Keeps Mali GPU at `221 MHz` (`~36.8 °C` sustained) |
| | `120Hz Smooth (Warm)` | Requests `120 Hz` panel & stream target | Minimizes full-persistence OLED blur when cooled/short session |
| **Quality** | `2K-Eye Sharp (Default)` | `3840×1776` (`1920×1776`/eye) supersampled SBS | Makes desktop text crisp past the `2340×1080` panel SDE |
| | `Balanced (1.5x)` / `Cool 1080p` | `3520×1620` / `2340×1080` render presets | Fallback headroom if laptop or decoder needs lower pixels/s |
| **Connection** | `USB (30 Mbps Fast)` | Uses `adb reverse` on `127.0.0.1` (`30M` start, `68M` cap) | Highest stability, `~0.1–0.6 ms` socket write, lowest jitter |
| | `5 GHz Wi-Fi (16 Mbps)` | Enables UDP `9946` beacon + Pair PIN auth | Untethered watching in bed or away from desk |
| **Options** *(Live stdin)* | `Gaze Clicker` | Sends `GAZE 1/0` live without restarting stream | Turns head-ray cursor & JioDive clicking on/off immediately |
| | `PC Sharpen` | Live `SHARPEN 0.45 / 0.0` | Live A/B contrast sharpen comparison without disconnecting |
| | `Spectator Mirror` | Opens capture-excluded (`WDA_EXCLUDEFROMCAPTURE`) PC preview | Shows friends/recordings your left eye without infinity mirror |
| **Utilities** | `Pick Video...` / `Pick .srt...` | Selects movie/VR file & subtitle file | Launches Media mode directly without CLI flags |
| | `Phone App` | Wakes A35 over ADB & opens VR (`auto_enter_vr=true`) | 1-click launch even if you close & reopen the phone client |
| | `SteamVR Reg` | Registers `driver_t8vr.dll` in `openvrpaths.vrpath` | Avoids manual JSON config edits for OpenVR |
| **Actions** | `Start / Restart Stream` | Spawns `server.py` inside Win32 Job Object | Clean start & zero orphan `capture` worker zombies |
| | `Stop` | Sends `QUIT\n` and tears down process tree (`proc_tree.py`) | Instant clean shutdown preserving calibration files |

---

### Screen 2 — Out-of-Headset Flat Setup Lobby (`PhoneSetupSheet.kt`)
*(Screenshots: [08_setup_usb.png](docs/journey_assets/08_setup_usb.png), [09_setup_wifi_pinned.png](docs/journey_assets/09_setup_wifi_pinned.png))*

| Control | What It Does | **WHY We Added It** |
| :--- | :--- | :--- |
| **`Status Pill`** (`USB Ready` / `Wi-Fi Waiting` / `PC Connected · XX°C`) | Shows live connection + battery/skin temp | Know before sliding phone into JioDive that link & thermals are healthy |
| **`USB Cable (Fastest)`** / **`5 GHz Wi-Fi`** | Switches transport (`127.0.0.1` vs LAN IP) | Easy single-tap link choice before strapping headset on |
| **`PC IP`** + **`Pair PIN`** + **`Auto-Scan 5 GHz`** + **`Apply IP & PIN`** | Expands inside middle `ScrollView` when Wi-Fi chosen | Lets you type/pair your PC over HMAC PIN without fighting stereo split view |
| **`60Hz Cool` / `120Hz Warm`** | Sets AMOLED refresh rate | Toggle comfort vs heat cleanly with two thumbs |
| **`CAS: OFF / MED / HIGH`** | Cycles phone post-decode CAS sharpen | Adjust text clarity for Desktop vs movies |
| **`Bright: 15% / 35% / 70%`** | Cycles OLED hardware brightness | `35%` sweet spot prevents PWM flicker while saving `~1–3 W` |
| **`Recline: OFF/ON`** | Enables yaw+pitch bed recentering | Lets you lie flat looking at the ceiling and watch comfortably |
| **`Solid Glass` / `Reduce Motion`** | Accessibility switches (opaque panels / crossfade) | Helps glare sensitivity and motion-sensitive users |
| **`Insert Phone (3s) -> Enter VR`** *(Pinned Footer)* | Starts 3-second countdown bar (`Cancel` if tapped again) | Gives time to latch phone inside JioDive before screen locks to stereo |
| **`Enter VR Now`** *(Pinned Footer)* | Enters stereo VR immediately | Always stays pinned below scroll so expanded Wi-Fi UI never hides it |

---

### Screen 3 — In-VR Bottom HUD & Legacy `FIT` Drawer (`MainActivity.kt`)
*(Auto-hides `5 s` after connecting cleanly; `HIDE` / `HUD` stays accessible)*

| Area | Button | What It Does | **WHY We Added It** |
| :--- | :--- | :--- | :--- |
| **Bottom HUD** | **`DIM:35%/15%/70%`** | Cycles hardware panel brightness | Quick one-tap power & glare control outside menu |
| | **`USB` / `WIFI`** | Tap = flip link; **Long-press** = Manual IP/PIN popup | Recover Wi-Fi IP or fallback to USB anytime |
| | **`MENU`** | Toggles world-locked SDF Glass `Control Center` | Main hands-free visionOS interface trigger |
| | **`SETUP`** | Opens flat `PhoneSetupSheet` lobby | Pull phone out and adjust Wi-Fi PIN cleanly without squint |
| | **`FIT`** | Opens/closes top quick calibration drawer | Fast emergency tuning without entering VR menus |
| | **`KEYBD`** | Toggles stereo `650 ms` dwell QWERTY keyboard | Type PC passwords/URLs & search without removing headset |
| | **`CENTER`** | Recenters Yaw (+ Pitch if Recline ON) + 6DoF origin | Fixes inevitable `IMU` yaw drift |
| | **`HIDE` / `HUD`** | Collapses/restores the bar | Removes distraction during movies |
| **`FIT` Drawer** | **`IPD -`** / **`IPD +`** | Steps Screen IPD `±0.5 mm` (`52–78 mm`, saves to `calib.json`) | Compensates for JioDive's fixed non-sliding lenses |
| | **`ZOOM -`** / **`ZOOM +`** | Steps optical zoom `±0.02` (`0.55–1.30`) | Trade FOV edge clip against crispness per user face |
| | **`60Hz COOL` / `120Hz SMOOTH`** | Flip AMOLED Hz (respects Thermal Gov lock) | Immediate refresh comparison |
| | **`RESET`** | Resets JioDive defaults (`71.5 mm`, `0.87`, `CAS:MED`, `60Hz`) | Instant recovery if distortion values go bad |
| | **`CAS:MED/HIGH/OFF`** | Cycles `0.55` / `0.85` / `0.0` post-decode sharpen | Bandwidth-free desktop text boost |
| | **`GOV:AUTO / OFF`** | Toggles 3-stage `ThermalGovernor` | Lets benchmarkers compare throttled vs unmanaged behavior |
| | **`BRK:20M / OFF`** | Enables 20-minute break reminder toast | Prevents eye fatigue & heat neglect |
| | **`CB:OFF/PROT/DEUT/TRIT`** | Cycles Vienot LMS color-blindness shader filter | Accessibility without touching PC render pipeline |

---

### Screen 4 — World-Locked Stereo Gaze Keyboard (`VrKeyboardOverlay.kt`)
*(Screenshot: [07_gaze_keyboard.png](docs/journey_assets/07_gaze_keyboard.png))*

- **Top Header Bar:**
  - **`Win+H`** *(or Voice Mic toggle)*: Launches Windows Voice Typing (`LWin+H`) when `Voice Mic` is `Off`, or triggers local Whisper capture when `PTT/VAD` is on — **why:** faster than dwelling 30 letters for long sentences.
  - **`DWELL:ON/OFF`**: Disables `650 ms` automatic hover-click if you prefer manual button clicks only (`JioDive` tap / `A` / `R2`).
  - **Live Preview Strip**: Shows typed search buffer in `HOME_APPS` / `HOME_MEDIA` search mode or last VK keystroke.
  - **`VR MENU`**: Opens `Control Center` directly from the keyboard.
  - **`X CLOSE`**: Closes `KEYBD` and **re-enables Windows desktop gaze cursor** (`INPUT_ACTION_KB_ACTIVE=0`).
- **5 Key Rows (`1024×440` GL canvas, Unit 1):** `1–0` + `BKSP` *(450ms repeat)*, `Q–P /`, `A–L ' ENTER`, `SHIFT Z–M , . - :`, `TAB @ _ SPACE .com` *(Shift=`https://`)* `<- ->` *(450ms repeat)*. Automatically disables desktop mouse movement while open so staring at keys doesn't nudge your Windows cursor off the text field!

---

### Screen 5 — visionOS-Inspired Glass Menus (`P0Screens.kt` & `P1Screens.kt`)

#### 5A. `Control Center` (`ScreenId.CONTROL_CENTER`)
*(Screenshot: [11_control_center.png](docs/journey_assets/11_control_center.png))*
- **Header Pills:** `cc:voice` (quick `Off/PTT` mic toggle — instant voice without digging into Settings), `cc:peek` (quick Seated Camera Peek toggle — look down at keyboard/drink instantly), `cc:close` (`X` closes menu, `allowDwell = false` to avoid accidental closes).
- **Row 2 (`4` Status Tiles):** `Recenter` (Level/Recline Yaw), `60 Hz Cool / 120 Hz Smooth`, `USB Cable / 5 GHz Wi-Fi` (shows live echo `ms`), `Keyboard` (`QWERTY + Mic`).
- **Row 3 (`4` Workspace Launchers):** `Apps` (`HOME_APPS`), `Library` (`HOME_MEDIA`), `Windows` (`WINDOWS_MANAGER`), `Mode` (`MODE_SWITCHER`).
- **Row 4:** `Environment` segmented pill (`Studio` / `Lounge` / `Cinema` — switches PC `2048×1024` skybox live).
- **Row 5 (`2` Sliders w/ `-`/`+` Steppers):** `OLED Brightness` (`5–100%`) & `Immersion Dial` (`0–100%` — blends skybox / `F8 Room Backdrop`).
- **Row 6 (`2` Optic Steppers):** `Screen IPD` (`±0.5 mm`) & `Optical Zoom` (`±0.02×`).
- **Row 7 Footer:** `Settings` (`SETTINGS`), `Sensors` (accent shortcut straight to `Settings -> Sensors`), `Media` (`MEDIA_CONTROLS`), `Close`.

#### 5B. `Settings` — All 5 Tabs (`Display`, `Lens`, `Comfort`, `System`, `Sensors`)
*(Screenshots: [17_settings_display.png](docs/journey_assets/17_settings_display.png), [18_settings_comfort.png](docs/journey_assets/18_settings_comfort.png), [19_settings_system.png](docs/journey_assets/19_settings_system.png), [21_sensors_tab_active.png](docs/journey_assets/21_sensors_tab_active.png))*
- **`Display` Tab:** `OLED Brightness`, `Immersion Dial`, `Refresh` (`60 Hz Cool`/`120 Hz`), `Ambient Glow` (`+0.364 ms` GPU edge-sampled room illumination), `Phone CAS Sharpening`, `Color-Blind Filter (LMS)`.
- **`Lens` Tab:** `Screen IPD`, `Optical Zoom`, `Lens Warp k1`, `Lens Warp k2`, `Chromatic Offset`, `Recenter View`, `Lens Profile` (`JioDive Stock` vs `42mm Aspheric` preset for mod lenses), `LUT Mesh Warp` (`17×17` bilinear mesh warp toggle), `Reset Lens Fit` (asks confirmation alert before wiping fit!).
- **`Comfort` Tab:** `Thermal Governor (Auto)`, `Break Reminder Interval` (`Off / 15 / 20 / 30 / 45 min`), `Recline (Bed) Yaw + Pitch Mode`, `Custom Skybox` (applies saved 360° skybox or opens Photo Gallery), `Theater Black`, `Auto-Hide Cursor` (1–2 s movie fade).
- **`System` Tab:** `Connection Transport` (`USB/Wi-Fi`), `Sync Clip` (Win32↔Android clipboard copy), `Setup` (opens `PhoneSetupSheet`), `Dwell Click`, `Reduce Motion`, `Solid Glass`, `UI Sounds`, `Button Haptics`, `Record Clip` (zero-overhead Annex-B `.mp4` saver), `3D Spatial Audio` (WASAPI binaural mixer), `Audio Out` (`PC` / `Phone` / `Both`).
- **`Sensors` Tab *(Phase 13)*:** `Voice` (`Off` -> `PTT (R1)` -> `Auto VAD`), `Cam Peek` (`100%/85%` quick camera view), `Passthrough Blend` (`0–100%` slider), `Room Backdrop` (`F8` camera immersion blend into black void), `Hand Pinch Ray` (`<= 20 fps` JPEG uplink to MediaPipe), `Seated Cam 6DoF` (`lk_imu` seated parallax + `Guardian`), `Recenter 6DoF`, `Cam / Skin` (live readout: `fps · °C · 6DoF/3DoF`).

#### 5C. Workspace, Media, Gallery, Windows & Disconnect Screens
- **`PC Viewing Mode` ([16_mode_switcher_thermal.png](docs/journey_assets/16_mode_switcher_thermal.png)):** `Desktop`, `Media Player`, `3D Room`, `SteamVR`, `Window Displays`, `MTP Test` + footer `Media` controls, `Windows` manager, `Ultrawide` (`132°` wide virtual screen toggle!), `Gaze: ON/OFF`.
- **`Media Controls` (`MEDIA_CONTROLS`):** Video buttons `-10 s`, `Play/Pause`, `+10 s`, `Format`, `Subtitles`, `Cinema Screen Arc` (`55–155°`); Still/Photo buttons swap cleanly to `Prev Photo`, `2.5D Depth` (flat photos) / `Set Skybox` (180/360 photos), `Next Photo`, `Format`, `Set Skybox`, `Cinema Screen Arc`.
- **`PC Apps` & `Media Library / Photo Gallery` ([12_home_apps.png](docs/journey_assets/12_home_apps.png), [13_home_media.png](docs/journey_assets/13_home_media.png)):** `Back`, `Search...` (opens `KEYBD` in local search mode), `Clear Search`, `Refresh`, `Close`, `3×2` cards, `Prev` / `Next` pagination.
- **`Window Displays` & `Window Picker` ([14_windows_3slots.png](docs/journey_assets/14_windows_3slots.png)):** 3 spatial slots (`Left -60°`, `Center 0°`, `Right +60°`), `Choose Window` -> paged Windows list (`Assign`), `Focus` (brings Windows foreground), `Remove`, `Window Scale` (`75–125%`), `Curved Surface` toggle, `Swap` with other slots, **`Place Here`** (anchors window at current head yaw/pitch!), **`Panorama 3x`** (arranges 3 curved arcs around viewer), `Reset Pos`, and `Switch to Window Displays Mode`.
- **`Disconnect Recovery Card` ([10_disconnect_recovery.png](docs/journey_assets/10_disconnect_recovery.png)):** Drawn locally on the phone (`Retry`, `Use Wi-Fi / Use USB`, `Setup`, `Recenter`) so you are never trapped when PC drops.

### Screen 6 — Physical Hardware Shortcuts (JioDive Clicker, Gamepad & PC Hotkeys)
- **JioDive Capacitive Clicker:** `< 0.5 s` tap = Type hovered key / Left Click / Play-Pause / SteamVR Trigger+A (or local recenter if disconnected); `0.5 s` hold = Recenter; `1.4 s` hold = Toggle `KEYBD`.
- **Bluetooth / USB Gamepad (`MainActivity.kt`):** `A / R2` (Click/Accept), `B / L2` (Backspace/Back/Right-Click), `X` (Double-Click), `L1` (Toggle `KEYBD`), `R1` (`Win+H` when mic off, Push-to-Talk hold when mic `PTT`), `Y / Start` (Recenter), `Menu / Select` (Toggle Control Center), `D-Pad / Stick / Hat` (Navigate UI / Scroll desktop / Seek `±10s`).
- **PC Keyboard (`server.py`):** `1..5` modes, `F` format, `[` / `]` arc, `Space` play/pause, `,`/`.` seek, `G` gaze, `B` Theater Black, `S` PC Sharpen, `P` Spectator Mirror, `L` subtitles, `H` OpenTrack, `A`/`D`/`Left`/`Right` IPD, `W`/`Up`/`Down` Zoom, `Q`/`E`/`Y`/`U`/`O`/`I`/`Z`/`X` lens tuning, `C` calibration grid, `R` recenter, `T`/`V`/`M` ATW/Warp/Predict, `K` save `calib.json`.

---

## 5. Internal Architecture, Workflows & Mind Map

### 1. Dual-Device System Architecture (`Phone <-> Transport <-> PC Host`)
```mermaid
flowchart LR
    subgraph Phone["Galaxy A35 (SM-A356E)"]
        IMU["ICM42632M 500Hz Gyro + Accel"] --> ImuTrk["ImuTracker (One-Euro + Recline)"]
        Mic["MicUplink (16kHz ADPCM)"] --> NetC["NetClient"]
        Cam["Camera2 (Unit 8 OES + 240x180 ImageReader)"] --> NetC
        Cam --> GL["VrGlRenderer (1-Pass ATW + CAS + Lens + Rot)"]
        ImuTrk --> NetC
        ImuTrk --> GL
        NetC --> Dec["VideoDecoder (c2.exynos.hevc, 0 B-frames)"]
        NetC --> Aud["PhoneAudioSink (48kHz AudioTrack)"]
        Dec --> GL
        Menu["MenuRenderer (32x8 Curved SDF Glass)"] --> GL
        Kbd["VrKeyboardOverlay (650ms Dwell)"] --> GL
        Gov["ThermalGovernor (3-Stage + Cam Fps)"] --> GL
        Gov --> NetC
    end

    subgraph Link["Transport Layer"]
        T1["TCP 9944: VRP1 Pose / VRI1 Input / VRC1 Calib / VRS1 Sync / VRU1 Uplink"]
        T2["TCP 9945: VRV1 Video / VRAU Audio / VRM1 Menu JSON+Thumbs"]
        T3["UDP 9946: Wi-Fi Discovery + HMAC-SHA256 Pair PIN"]
    end

    NetC <--> T1
    NetC <--> T2
    NetC <--> T3

    subgraph PC["PC Host (RTX 4060 + Windows)"]
        T1 --> Srv["server.py Thread 1 (Pose Fusion, Menu, Audio, Gaze)"]
        Srv --> Desk["desktop_capture Worker (ddagrab/gdigrab)"]
        Srv --> Win["window_capture (t8vr_capture.dll WGC)"]
        Srv --> Med["media_player (PyAV YUV + Depth Card)"]
        Srv --> Voice["voice_whisper (whisper.cpp optional)"]
        Srv --> Pinch["hand_pinch (MediaPipe 1-Slot)"]
        Srv --> Vio["phone_vio_6dof (LK + IMU SLERP + Guardian)"]
        Srv --> SpAud["wasapi_capture (t8vr_audio.dll + Binaural)"]
        Srv --> Stm["steamvr_bridge (driver_t8vr.dll DX11)"]
        Desk --> Comp["stereo_renderer (ModernGL 3840x1776 SBS)"]
        Win --> Comp
        Med --> Comp
        Comp --> Slots["3 RenderSlot Ping-Pong Buffers"]
        Slots --> Enc["server.py Thread 2 (hevc_nvenc CBR + ABR + ClipRecorder)"]
        Enc --> T2
        SpAud --> T2
        Srv --> T1
        Srv --> T2
    end
```

---

### 2. Ultra-Low-Latency ATW Frame Lifecycle (`~8–16 ms` Perceived MTP)
```mermaid
sequenceDiagram
    participant IMU as "500Hz ICM42632M"
    participant Phone as "NetClient & VideoDecoder"
    participant GL as "VrGlRenderer Scanout"
    participant PC1 as "PC Compositor (Thread 1)"
    participant PC2 as "PC NVENC (Thread 2)"

    IMU->>Phone: "Pose q_send, seq_id, client_ts_ns"
    Phone->>PC1: "32B VRP1 PosePacket (Port 9944)"
    PC1->>PC1: "Render 110 deg Overscan SBS using q_send (and VIO 6DoF if active)"
    PC1->>PC2: "Enqueue RenderSlot + Pose Snapshot"
    PC2->>Phone: "44B FRAME_HDR_STRUCT + HEVC IDR/P-frame (Port 9945)"
    Note over Phone,PC2: "Echo RTT measured: ~40-58ms USB / ~60-64ms Wi-Fi"
    Phone->>GL: "MediaCodec Zero-Copy SurfaceTexture (0 B-frame reorder)"
    IMU->>GL: "Fresh scanout prediction q_now (1-2 ms old)"
    GL->>GL: "delta_rot = inv(q_frame) * q_now (96 deg FOV crop + Barrel + CA + CAS)"
    GL-->>IMU: "Pixels hit AMOLED within 1 refresh (<= 16.7ms MTP)"
```

---

### 3. Closed-Loop Thermal Governor & Adaptive Bitrate Workflow
```mermaid
flowchart TD
    Temp["Poll Phone Battery, SKIN Temp, PowerManager ThermalStatus & Headroom"] --> Stage{"Check Thermal Stage"}
    Stage -->|"SKIN < 39.5 C & Status=0"| Cool["STAGE 0 (Cool): soft_dim=1.0, User Hz, 1.0x Scale"]
    Stage -->|"SKIN >= 39.5 C or AP >= 45.0 C"| Stg1["STAGE 1: Software u_soft_dim = 0.72 (OLED >= 35%)"]
    Stage -->|"SKIN >= 41.0 C or LIGHT >= 30s"| Stg2["STAGE 2: Lock 60Hz (221 MHz GPU) + Notify PC cap 60fps"]
    Stage -->|"SKIN >= 42.5 C or MODERATE"| Stg3["STAGE 3: Scale Buffer 0.80x (IPD stays invariant!)"]

    CamChk["Phase 13 Camera Uplink Active?"] -->|"SKIN >= 38.5 C or Headroom >= 0.84"| Cam10["Step Camera Uplink down to 10 fps"]
    CamChk -->|"SKIN >= 40.0 C or ThermalStatus >= 1"| Cam0["Pause Camera Uplink (0 fps) -> PhoneVio 3DoF Fallback"]

    Tel["PC AdaptiveQualityController receives Tel + Dec/Tx timing"] --> Overload{"2 Overload Samples or Tx >= 35ms?"}
    Overload -->|"Yes"| Cut["Back off target bitrate (* 0.85 USB / * 0.72 Wi-Fi)"]
    Overload -->|"Healthy < 12ms Tx"| StepUp["Step bitrate up toward link cap (30 -> 35 Mbps...)"]
```

---

### 4. Phase 13 Camera & Sensor Arbitration State Machine
```mermaid
stateDiagram-v2
    [*] --> Idle3DoF: "Default Cool Boot (0 camera heat, 0 mic threads)"
    Idle3DoF --> PassthroughLocal: "Cam Peek ON / F8 Immersion Backdrop > 0%"
    Idle3DoF --> MicVoice: "Voice Mic PTT (R1) or Auto VAD"
    Idle3DoF --> UplinkVision: "Hand Pinch Ray OR Seated Cam 6DoF ON"
    PassthroughLocal --> UplinkVision: "Enable Hand Pinch Ray or Seated 6DoF"

    state PassthroughLocal {
        [*] --> OesRender
        OesRender: "Camera2 -> SurfaceTexture Unit 8 -> rotCamUv Left 90 deg (0 uplink)"
    }

    state UplinkVision {
        [*] --> ActiveFlow
        ActiveFlow: "240x180 JPEG (<=20fps USB/<=15fps WiFi) & 160x120 GRAY8"
        ActiveFlow --> Safe3DoFFallback: "luma01 < 0.14 (dark) / <8 features / SKIN >= 40 C"
        Safe3DoFFallback --> ActiveFlow: "Light >= 0.18 (2s) & SKIN <= 37.5 C (45s)"
    }

    PassthroughLocal --> Idle3DoF: "Toggle OFF -> Stop Camera2 immediately"
    UplinkVision --> Idle3DoF: "Toggle OFF -> Close ImageReader + 3DoF decay"
    MicVoice --> Idle3DoF: "Voice Mic Off -> Release AudioRecord"
```

---

### 5. Complete `t-8-VR` Feature & Architecture Mind Map
```mermaid
flowchart LR
    Root(("t-8-VR System")) --> Offload["PC GPU Offload & Encoding"]
    Root --> Optics["Optics, Latency & Display"]
    Root --> Content["PC Modes & Spatial Workspace"]
    Root --> UI["visionOS-Inspired Glass UI"]
    Root --> Inputs["Hands-Free & Sensor Inputs"]
    Root --> Safety["Thermals, Reliability & Auth"]

    Offload --> Off1["ModernGL 3840x1776 SBS (RTX 4060)"]
    Offload --> Off2["Thread-2 Direct hevc_nvenc (0 B-frames)"]
    Offload --> Off3["3 RenderSlot Ping-Pong + 16x Anisotropy"]

    Optics --> Opt1["500Hz ICM42632M IMU + One-Euro"]
    Optics --> Opt2["1-Pass GLES3 ATW (<=16.7ms MTP)"]
    Optics --> Opt3["IPD / Zoom / k1-k2 / CA / 17x17 LUT"]
    Optics --> Opt4["Phone 5-Tap CAS (0% Extra Bitrate)"]

    Content --> Con1["Optimus-Clean Curved Desktop (ddagrab)"]
    Content --> Con2["PyAV Planar YUV Media + 180/360 Stills"]
    Content --> Con3["3-Slot Freeform WGC Windows (t8vr_capture.dll)"]
    Content --> Con4["Equirectangular Skyboxes + +0.36ms Ambient Glow"]
    Content --> Con5["WASAPI Spatial Audio (t8vr_audio.dll) + SteamVR"]

    UI --> Ui1["Out-of-Headset PhoneSetupSheet (Pinned CTA)"]
    UI --> Ui2["32x8 SDF Curved Glass Panels + Lucide Icons"]
    UI --> Ui3["Control Center, Home Apps/Media & 5 Settings Tabs"]
    UI --> Ui4["Local Disconnect Recovery + Stereo Gaze KEYBD"]

    Inputs --> Inp1["JioDive Clicker (<0.5s / 0.5s / 1.4s) + Gamepad"]
    Inputs --> Inp2["Phone Mic 16kHz ADPCM Voice (PTT/VAD)"]
    Inputs --> Inp3["Camera Peek (Left 90 deg Fixed) + Hand Pinch"]
    Inputs --> Inp4["Seated Cam 6DoF (lk_imu + Guardian)"]

    Safety --> Saf1["3-Stage ThermalGovernor + 85% Batt Protection"]
    Safety --> Saf2["HMAC-SHA256 Wi-Fi PIN Auth (Ports 9944/9945)"]
    Safety --> Saf3["ADB Tunnel Auto-Recovery + 20m Break Alert"]
```
