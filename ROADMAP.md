# t-8-VR Roadmap — Chapter 2 (Validation, Optimization & Software)

> Ground rules for every Chapter 2 phase:
> 1. Do not silently degrade the **`60 Hz / 60 fps` Cool USB default** (`221 MHz` phone GPU, `3840×1776` 2K-per-eye, **`30.0 Mbps` HEVC USB / `16.0 Mbps` Wi-Fi**).
> 2. Measure changes empirically (include **PC RTX 4060 temp/wattage** alongside phone `BAT/SKIN/AP`) against explicit pass/fail gates below.
> 3. Keep interactive VR practical and clutter-free first (`60 Hz` clarity, cinema/cockpit/gamepad play), deferring `6DoF` to a future ultra-low-FPS phone-camera pass.

---

## Phase 6 — Ground-Truth Validation First *(Highest Priority)*

Before adding new tracking or shader features, validate the two unmeasured/untested assumptions in Chapter 1:

1. **Real `240 fps` Motion-to-Photon (MTP) & `60 Hz` vs `120 Hz` Blur/Comfort Test — PASSED (`Dec 10, 2026`):**
   - Filmed `pc-host/server.py --mode mtp` at `240.0 fps` (`4.17 ms/frame`, Pixel 8a) and toggled `60 Hz → 120 Hz` in screen recording (`Draw 13.44 ms → 5.16–6.01 ms` at `Disp 117–119 Hz`).
   - Optical tracking across `97.5s–100.3s` showed `ATW:ON` reversing within `1` refresh (`~8.3–16.7 ms`, cross-correlation peak `0–2 frames` / `0–8.3 ms`, `r = 0.87–0.91`), far below `64.5–68.0 ms` `Echo`, passing the **`<= 20 ms`** gate.
   - Completed sequential equal-baseline **`20-min`** USB Desktop Cinema runs (`dim 35%`, `6 min` black-screen cooldown between runs) in [comfort_60hz.csv](comfort_60hz.csv) and [comfort_120hz.csv](comfort_120hz.csv):
     - **`60 Hz` Cool (`24.0 Mbps`):** `SKIN 32.4 → 36.8 °C` (`+4.4 °C`), `BAT 31.0 → 34.5 °C`, GPU locked `221.0 MHz`, `Echo 61.71 ms`, `Draw 7.70 ms`, `Th = 0`, RTX 4060 max **`61.0 °C`**.
     - **`120 Hz` Smooth (`30.0 Mbps`):** `SKIN 33.5 → 39.5 °C` (`+6.0 °C`, rising `~0.1 °C/min`), `BAT 32.9 → 37.0 °C`, GPU `513.9 MHz` avg (`221–650 MHz`), `Echo 53.16 ms`, `Draw 3.94 ms`, `Th = 0`, RTX 4060 max **`62.0 °C`**. *(Passes `>= 20 min < 40.0 °C`, confirming Phase 7's `120 → 60 Hz` governor is needed beyond ~25–30 min passive `120 Hz`.)*

2. **Live SteamVR & OpenXR Validation (`steamvr-driver/`):**
   - Install **Steam + SteamVR** on PC, run `steamvr-driver/validate_live_steamvr.ps1`, register `driver_t8vr.dll`, verify room setup, compositor `Present`, and SteamVR as OpenXR runtime in a real SteamVR/OpenXR app.
   - **Pass/Fail Criteria:** `vrserver.exe` loads `driver_t8vr.dll` cleanly, zero D3D11 adapter LUID mismatch errors on Optimus, sustained **`>= 59.5 fps`** delivered to Galaxy A35 for `>= 10 min` inside an actual SteamVR/OpenXR scene.

---

## Phase 7 — Image Clarity & Physically Valid Thermal Governor *(Implemented & Live-Verified `Dec 10, 2026`)*

1. **Phone-Side Post-Decode `CAS` vs. Mild PC Pre-Sharpen A/B — DONE:**
   - Implemented single-pass FidelityFX-style 5-tap contrast-adaptive sharpening (`casDetail`, default **`CAS:MED 0.55`**, cycle `OFF / MED / HIGH` in phone `FIT` drawer) directly inside `VrGlRenderer.kt` *after* Exynos HEVC decode (`0` extra NVENC bits, eye-clamped SBS borders, single green-channel detail tap pass even with CA enabled).
   - Added `--sharpen` / `[S]` console key / Launcher `PC Sharpen` checkbox in [pc-host/server.py](pc-host/server.py) and [pc-host/stereo_renderer.py](pc-host/stereo_renderer.py) for live A/B comparison alongside Windows `150%+` DPI scaling.
   - **Live Measurement (`RZCY82B1JHY` & NVENC):** `CAS:MED (0.55)` ran smoothly at `Disp 60.5 | Draw 3.43 ms` (`CAS:HIGH 0.85` `Draw 3.96 ms`, well inside `16.6 ms`) with `0%` extra NVENC bitrate; PC pre-sharpening (`--sharpen 0.45`) increased 30-frame HEVC payload by **`+11.1%`** (`21.33 → 23.71 Mbps`), confirming phone-side CAS is strictly more bandwidth-efficient.

2. **Thermal Governor Ordered by Real Power Levers — DONE:**
   - Implemented [ThermalGovernor.kt](android-client/app/src/main/java/com/t8vr/client/ThermalGovernor.kt) calibrated to Galaxy A35 HAL headroom `[0.833, 0.90, 1.0]` (`PowerManager.getThermalHeadroom(0)` + `currentThermalStatus` + `BAT °C` fallback) with `10s` step-up / `45s` cooldown hysteresis:
     1. **Stage 1 (`DIM`):** Shader software dim `u_soft_dim = 0.72` while keeping hardware OLED panel `>= 35%` out of low-hardware PWM flicker.
     2. **Stage 2 (`60HZ`):** Steps `120 Hz → 60 Hz` (`514 MHz → 221 MHz` GPU drop) and sends `INPUT_ACTION_THERMAL_HINT` (`VRI1` action `9`) so PC caps encoding `120 → 60 fps`.
     3. **Stage 3 (`SCALE`):** Steps `GLSurfaceView` buffer to `0.80x` (`1872x864` GPU fragment fill reduction).
   - Added **`GOV:AUTO`/`OFF`** and **`BRK:20M`/`OFF`** (20-minute eye-break banner) inside the phone `FIT` drawer.
   - **Live End-to-End Check:** Triggering Stage 3 while streaming at `120 Hz` dropped A35 `Disp → 61.0 Hz` (`scale=0.8`, `softDim=0.72`, `Draw=4.64 ms`) and synced `[thermal] phone governor -> scale=0.80 target_fps=60` to PC `server.py`, stabilizing PC pacing at `59.6–60.2 fps`. *(Long `60-min` sustained soak run still optional before moving to Phase 8.)*

---

## Phase 8 — Ergonomic Inputs, Spectator Mirror & Media Accessibility *(Implemented & Live-Verified `Dec 10, 2026`)*

1. **PC Spectator Mirror Window (`--mirror`, key `P`, Launcher checkbox) — DONE:**
   - Implemented [pc-host/spectator_mirror.py](pc-host/spectator_mirror.py) rendering a capture-excluded (`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`) left-eye preview window on a background Win32 thread using BT.709 NV12 -> BGRA slice conversion (`585x540` at `<= 33 Hz`, preventing Desktop Duplication feedback loops).
   - **Measured Result:** RTX 4060 `render_nv12` benchmark `base=2.279ms` vs `with_mirror=2.253ms` (`0.000 ms` overhead, well below `< 0.3 ms` gate); live USB `60 Hz` Desktop Cinema with `--mirror` held `59.1–60.3 fps` (`render=2.54–3.35ms`).
2. **In-VR Gaze / Dwell Mini-Keyboard (`KEYBD`) + Gamepad Polish — DONE:**
   - Added [VrKeyboardOverlay.kt](android-client/app/src/main/java/com/t8vr/client/VrKeyboardOverlay.kt) & world-locked stereoscopic quad overlay inside [VrGlRenderer.kt](android-client/app/src/main/java/com/t8vr/client/VrGlRenderer.kt) (`650 ms` dwell ring or instant JioDive button tap, `Shift`, `.com`/`https://`, `Win+H` dictation button, and live typed preview bar).
   - Added UTF-16 `KEYEVENTF_UNICODE`, virtual-key `VK_*`, `Win+H` dictation chord, and automatic desktop gaze-cursor pause (`INPUT_ACTION_KB_ACTIVE` `VRI1` action `13`) across [Protocol.kt](android-client/app/src/main/java/com/t8vr/client/Protocol.kt), [protocol.py](pc-host/protocol.py), [gaze_input.py](pc-host/gaze_input.py), and [server.py](pc-host/server.py).
   - Added `1.4s` JioDive hold-gesture to toggle `KEYBD` hands-free inside the headset plus `onGenericMotionEvent` analog stick / `AXIS_HAT` / trigger / `L1` (`KEYBD`) / `R1` (`Win+H`) gamepad support in [MainActivity.kt](android-client/app/src/main/java/com/t8vr/client/MainActivity.kt).
   - **Verified:** End-to-end 5-word UTF-16 `InputPacket` + `VK_RETURN` + `Win+H` dispatch test in [pc-host/tests/test_phase8.py](pc-host/tests/test_phase8.py), and live A35 `KEYBD` launch (`gl_errs=0`, `Draw=6.67ms` at `60 Hz`). *(Interactive hands-free URL typing inside a live browser window remains ready for real-eyes use.)*
3. **Media & Accessibility — DONE:**
   - Added [pc-host/subtitles.py](pc-host/subtitles.py) (`SrtSubtitleTrack`, auto-discovery `<video>.srt`/`.en.srt`, `--srt`, `[L]` toggle, cached Win32 GDI outline rasterizer) overlaid onto curved `cinema` screens and `sphere` `VR180`/`VR360` views in [stereo_renderer.py](pc-host/stereo_renderer.py).
   - Added Vienot LMS GLSL Daltonization color-blind correction (`CB:OFF / PROT / DEUT / TRIT` in `FIT` drawer) inside [VrGlRenderer.kt](android-client/app/src/main/java/com/t8vr/client/VrGlRenderer.kt).
   - Added TalkBack `contentDescription` labels and `ACCESSIBILITY_LIVE_REGION_POLITE` announcements across all HUD controls in [MainActivity.kt](android-client/app/src/main/java/com/t8vr/client/MainActivity.kt).

---

## Phase 9 — Outside-In PC Webcam 6DoF *(Optional Hidden CLI / Deprioritized)*

- `pc-host/webcam_6dof.py` + stereo parallax + `--6dof`/`--peek` CLI flags remain intact in backend/tests, but webcam ArUco/Peek UI controls were removed from the Android `FIT` drawer and PC Launcher in the Wrap-Up Pass (`Dec 11, 2026`) per user workflow preference.
- **Future Direction (Phase 10+):** Low-rate, lightweight on-phone camera visual odometry (`6DoF`) for untethered/no-webcam use once core `60 Hz` visual polish is complete.

---

## Wrap-Up Optimization & Bugfix Pass *(Completed `Dec 11, 2026`)*

1. **Android Black-Screen Fix (`VrGlRenderer.kt`, `MainActivity.kt`, `VideoDecoder.kt`, `NetClient.kt`):**
   - Fixed ES 3.0 `GL_INVALID_OPERATION (0x502)` caused by `u_kb_tex` sharing unit `0` with `samplerExternalOES` when `KEYBD` was closed, plus removed `onNewIntent -> recreate()` teardown on launcher re-launches.
   - Added Exynos `c2.exynos.hevc.decoder` `4096×1920` max-size hints, leak-safe codec cleanup, and `crop-left/right/top/bottom` texel-step alignment; deferred `USB OK` status until the first valid `VRI1` video header arrives.
2. **2K-Per-Eye Supersampling, Anisotropy & Bitrate Optimization (`stereo_renderer.py`, `nvenc_encoder.py`, `server.py`, `launcher.py`):**
   - Upgraded default resolution from `2340×1080` (`1170×1080`/eye) to **`3840×1776` (`1920×1776`/eye)** (`2.70×` pixels) locked at **`60 fps / 60 Hz`** (`1920×1200` desktop capture matches `105°` cinema width `~1:1`), with `Quality` presets (`native`, `balanced`, `2k`, `max`).
   - Added `16x` anisotropic filtering on curved desktop/cinema mipmaps (`media_bgra_tex.anisotropy`) and optional `spatial_aq` support on `NvencZeroLatencyEncoder` (kept off by default at `3840×1776` so live encode stays `~8–10 ms` inside `60 fps`, well within `16.67 ms` vs `15–22 ms` with CUDA AQ).
   - Set default bitrates to **`30.0 Mbps` USB** (`12.0 Mbps` ABR floor) and **`16.0 Mbps` 5 GHz Wi-Fi** (`6.0 Mbps` ABR floor).
3. **Security, Media A/V, SteamVR & Decoder Hardening Pass (`Dec 11, 2026`):**
   - **Wi-Fi Mutual Auth (`wifi_auth.py`, `protocol.py`, `server.py`, `NetClient.kt`, `MainActivity.kt`):** Added persistent 8-char `wifi_pair.json` Pair Code (`--pin` / `--new-pair`, auto-synced over USB ADB via Launcher), HMAC-SHA256 challenge-response on **both** pose/control (`9944`) and video (`9945`) TCP connections, and IP brute-force rate limiting.
   - **Non-blocking Pose Replacement & SteamVR Keyboard (`server.py`):** Moved pose receive loops onto per-connection worker threads with idle timeout (`10s`) so a stalled socket never blocks replacement reconnects, cleared SteamVR buttons on disconnect, and moved `KEY_UNICODE`/`KEY_VK`/`DICTATE` ahead of SteamVR early return so `KEYBD` works inside SteamVR.
   - **SteamVR Disconnect State (`driver_t8vr.cpp`):** Added `500 ms` sequence-staleness detection clearing HMD/controller `poseIsValid` (`deviceIsConnected = false` on controller) and releasing all HMD/controller buttons/axis values when updates stop.
   - **Media Audio & Accurate Seeking (`media_player.py`):** Added stereo `48 kHz` S16LE PCM audio decode + Windows `winmm.dll` `WaveOutAudioSink` playback synced with video PTS/pause/seek, plus `backward=True` forward keyframe-to-target decode so `+5s` seeks land cleanly at `~5.0s`.
   - **Decoder Overload GOP Protection (`VideoDecoder.kt`):** Synchronized frame queue with bounded `dequeueInputBuffer` retries and automatic keyframe-wait + `mc.flush()` reset instead of dropping P-frames mid-GOP.

---

## Spatial Glass UI & Ergonomics (Phase 1 P0 — *Implemented `Dec 11, 2026`*)

- **Cinema Ergonomics (`gaze_input.py`, `stereo_renderer.py`, `protocol.py`, `server.py`):**
  - Head-stillness desktop cursor auto-hide (`2.0 s` idle, `1.0 s` in Theater mode) with smooth reticle fade (`1.0 -> 0.0`) and deliberate-motion (`>= 0.012` UV) or tap/scroll wake (`INPUT_ACTION_GAZE_AUTOHIDE = 16`, `AUTOHIDE` stdin control).
  - Lights-out **Theater Black** void (`u_floor_brightness = 0.0`) via console hotkey `[B]`, `THEATER` stdin command, or `INPUT_ACTION_THEATER_MODE = 15`.
- **VisionOS-Inspired Design Tokens & Stereo Glass System (`SpatialUiTokens.kt`, `SpatialSystemOverlay.kt`, `PhoneSetupSheet.kt`, `VrGlRenderer.kt`, `ImuTracker.kt`, `MainActivity.kt`):**
  - `1280×720` (`~55°` FOV @ `2 m`) stereoscopically rendered glass overlays bound cleanly on GLES texture unit `2`, driven by interruptible critically-damped `UiSpring` (`dampingRatio=1.0`, `0.28–0.30 s`) and subtle procedural `UiSoundEngine` PCM cues.
  - Phone-rendered **Disconnect / Reconnecting Recovery Card** (`Retry`, `Use USB / Use Wi-Fi`, `Setup`, `Center`, `Hide Alert`) plus peripheral top-rim alert banners, `100 ms` hover glow, `0.97×` press scale, and `850 ms` dwell progress ring.
  - World-anchored **Control Center** (`MENU` bottom button / `VR MENU` inside `KEYBD`) with **Controls**, **Display**, and **Comfort** tabs (`Recline (Bed)` yaw+pitch recentering in `ImuTracker.kt`, `Theater Black`, `Movie Cursor`, `IPD`/`Zoom`/`CAS`/`Brightness`, `Solid Glass`, `Reduce Motion`, `Color-Blind`, `Reset JioDive Fit`).
  - Non-split flat-screen **Phone Setup Lobby** (`PhoneSetupSheet.kt`) with link switcher, UDP `9946` scan, manual IP/Pair Code input, dwell speed / UI sound / accessibility switches, and a `3 s` JioDive insert countdown (auto-skipped when launched with `--ez auto_enter_vr true` from [pc-host/launcher.py](pc-host/launcher.py)).

---

## Phase 10 — Future Experiments (Backlog)

- **Lightweight Phone-Camera 6DoF:** Low-FPS/low-heat optical flow or corner tracking when user revisits 6DoF.
- **Hardware Mod Support:** External `5V` USB fan + graphite pad temps at `120 Hz`, per-eye measured distortion mesh LUT JSON (for custom `42 mm` lenses), and strictly opt-in experimental `--bfi` test flag.
- **Portability & Controllers:** Multi-encoder probe (`NVENC` / `AMF` / `QSV`), device profile JSONs (`profiles/<model>.json`) + 1st-run wizard, and optional gamepads/IMU wands.
