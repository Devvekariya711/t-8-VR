# t-8-VR Roadmap — Chapter 2 (Validation, Optimization & Software)

> Ground rules for every Chapter 2 phase:
> 1. Do not silently degrade the **`60 Hz` Cool USB default** (`221 MHz` phone GPU, `24.0 Mbps` HEVC USB / `10.0 Mbps` Wi-Fi).
> 2. Measure changes empirically (include **PC RTX 4060 temp/wattage** alongside phone `BAT/SKIN/AP`) against explicit pass/fail gates below.
> 3. Keep the phone **SteamVR / 6DoF** track realistic for seated cockpit sims, cinema, and gamepad play rather than over-promising wireless 6DoF dodging.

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

## Phase 7 — Image Clarity & Physically Valid Thermal Governor

1. **Phone-Side Post-Decode `CAS` vs. Mild PC Pre-Sharpen A/B:**
   - Implement lightweight single-pass **Contrast-Adaptive Sharpening (`CAS`)** directly in `VrGlRenderer.kt` *after* HEVC decode (`0` extra NVENC bits, avoids sharpening compression artifacts) and benchmark against mild PC pre-sharpening + Windows `150%+` DPI scaling.
   - **Pass/Fail Criteria:** Body text and taskbar icons on virtual desktop clearly readable at `150%` Windows scaling with **`<= +0.5 ms` Draw** overhead and zero added compression macroblocking at `24.0 Mbps`.

2. **Thermal Governor Ordered by Real Power Levers:**
   - Lowering HEVC bitrate barely changes fixed-function `c2.exynos.hevc` ASIC wattage. Order automatic steps strictly by real power savings when `SKIN >= 38.0 °C`:
     1. **Shader software dim** (`u_soft_dim`) keeping panel out of harsh low-hardware OLED PWM flicker (`35%` floor when needed).
     2. Step **`120 Hz → 60 Hz`** display refresh (`453–650 MHz → 221 MHz` Mali GPU drop).
     3. Step render resolution scale slightly down (lower pixel fill/decode block rate).
   - Add an optional **20-minute comfort break reminder** and record PC GPU temperature/watts alongside phone telemetry.
   - **Pass/Fail Criteria:** Automated governor holds `SKIN < 40.0 °C` (`thermal_status == 0`) continuously over `45–60 min` without OS-forced stutter.

---

## Phase 8 — Ergonomic Inputs, Spectator Mirror & Media Accessibility

1. **PC Spectator Mirror Window (`--mirror`, key `P`):**
   - Lightweight left-eye window on PC monitor so friends can watch cleanly or co-op (`Pass/Fail`: `< 0.3 ms` frame overhead).
2. **In-VR Gaze / Dwell Mini-Keyboard (`KEYBD`) + Gamepad Polish:**
   - On-screen gaze QWERTY overlay sending UTF-16 keystrokes via `InputPacket` (`VRI1` → Windows `SendInput` `KEYEVENTF_UNICODE`) plus one-tap `Win+H` dictation trigger.
   - **Pass/Fail Criteria:** Type a 5-word URL/search query hands-free inside Desktop Cinema without removing JioDive.
3. **Media & Accessibility:**
   - Render `.srt` subtitles onto `media`/`desktop` frames, optional GLSL color-blind correction, and Android `contentDescription` TalkBack labels across all HUD controls.

---

## Phase 9 — Outside-In PC Webcam 6DoF & Safety Passthrough

1. **OpenTrack ArUco Prototype First, Then Integrated Tracker (`pc-host/webcam_6dof.py`):**
   - Calibrate laptop webcam intrinsics once (`chessboard`), attach a crisp printed `ArUco`/`AprilTag` board to JioDive's flat front cover, and **first validate via OpenTrack's built-in ArUco input** before building custom OpenCV `solvePnP` + Kalman fusion with `500 Hz` IMU.
   - Design explicitly for **`50–100+ ms` smoothed camera position lag**: keep translation gain conservative/smooth (suited for **cockpit sims & gentle cinema leans**, *not* high-speed dodging), with zero phone camera load.
2. **Safety Boundary & Webcam Peek (`--peek`):**
   - Fade subtle warning tint when leaving calibrated seated zone and add instant laptop webcam overlay toggle to grab drinks or keyboard without removing the headset.
   - **Pass/Fail Criteria:** `< 2 mm` idle translation jitter at `50 cm`, graceful fallback to center-damped `3DoF` when looking `> 55°` off-camera, zero added phone temp (`+0.0 °C`).

---

## Phase 10 — Optional Advanced Experiments

*(Only pursue after Phases 6–9 pass)*
- **Hardware Mod Support:** Document external `5V` USB fan + graphite pad temps at `120 Hz`, optional per-eye measured distortion mesh LUT JSON (for custom `42 mm` lenses), and strictly opt-in experimental `--bfi` test flag.
- **Portability & Controllers:** Multi-encoder probe (`NVENC` / `AMF` / `QSV`), device profile JSONs (`profiles/<model>.json`) + 1st-run wizard, and optional `MediaPipe Hands` / Bluetooth Joy-Con / 2nd-phone IMU wand drivers (ranked below physical gamepad + gaze keyboard).
