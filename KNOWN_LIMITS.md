# Known Limits & Honest Engineering Scorecard

This file separates **verified capabilities** on the tested **Galaxy A35 5G (`SM-A356E`) + JioDive (`JD-003`) + RTX 4060 Laptop** setup from things that are **sidestepped**, **only partially solved**, or **hard physical limits**.

---

## 1. Measurement Ground Truth vs. Estimates

| Metric | Measured Directly vs. Calculated | Observed Range / Notes |
| :--- | :--- | :--- |
| **Network + Decode Echo RTT** | **Measured** (PC & Android logs) | **`46.9–58.3 ms`** steady over USB (`adb reverse`), **`59.5–64.6 ms`** steady over Wi-Fi (`thermal_matrix_summary.csv`). |
| **Phone Decode & GL Draw** | **Measured** (`VideoDecoder` / `VrGlRenderer`) | `Dec 9.7–16.0 ms` (`c2.exynos.hevc.decoder`, `feature-low-latency = 0`); `Draw 3.7–8.5 ms`. |
| **Perceived Rotational MTP (`<= 16.7 ms` @ `60 Hz`)** | **Measured** (`240 fps` camera, Pixel 8a `4.17 ms/frame` + screen rec) | In `--mode mtp` at `60 Hz`, world-locked bar reversed within `1` refresh (`~8.3–16.7 ms`; cross-corr peak `0–2 frames` / `0–8.3 ms`, `r = 0.87–0.91`) instead of waiting `64.5–68.0 ms` (`~16` frames) `Echo`. Continuous hand-rock overlaps roll/pan within `~1` refresh (`<= 16.7 ms`). |
| **Phone GPU Clocks & 20-Min Comfort** | **Measured** (`comfort_60hz.csv`, `comfort_120hz.csv`) | `60 Hz` (`20 min`): `SKIN 32.4 → 36.8 °C` (`+4.4 °C`), `AP 36.3 → 40.4 °C`, GPU `221.0 MHz`, `Echo 61.71 ms`, `Draw 7.70 ms`, `Th=0`. `120 Hz` (`20 min`): `SKIN 33.5 → 39.5 °C` (`+6.0 °C`), `AP 39.3 → 44.9 °C`, GPU `513.9 MHz` avg (`221–650 MHz`), `Echo 53.16 ms`, `Draw 3.94 ms`, `Th=0`. |
| **PC RTX 4060 Load & Thermals** | **Measured** (`nvidia-smi` during `20-min` runs & Phase 13 `pytest`) | `20-min` runs peaked at `61.0 °C` (`60 Hz`, avg `56.07 °C`, `7.22 W`) and `62.0 °C` (`120 Hz`, avg `52.74 °C`, `7.34 W`), well under `82 °C`. Phase 13 host verification (`137/137` `pytest` on AC power) measured RTX 4060 `58 °C` at `15.60 W`. |
| **Safe Sustained Skin Limit** | **Measured** (`dumpsys thermalservice`) | Android flips `thermal_status` from `0 → 1` (`LIGHT` throttling) when **`SKIN >= 40.1 °C`** (`AP >= 46.0 °C`). |

---

## 2. Hard Physical & Optical Limits (Cannot Be Coded Away)

- **Panel Resolution & Screen-Door Effect (`2340 × 1080`, `1170 × 1080` per eye):** Magnified across ~`90°` FOV by JioDive lenses, tiny Windows desktop text (`100%` DPI) blurs between subpixels. Mitigation: Windows `150%+` DPI scaling + post-decode `CAS` sharpening + zooming virtual screen.
- **`60 Hz` Full-Persistence Motion Blur vs. `120 Hz` Heat:** On a full-persistence OLED without hardware black-frame strobing, `60 Hz` shows visible motion blur during fast head sweeps, while `120 Hz` more than doubles phone GPU clock (`221 → 490 MHz` avg, `+1.1` to `+5.7 °C` AP peak). Both presets are exposed so you can choose **Cool (`60 Hz`)** or **Smooth (`120 Hz` with external cooling/shorter sessions)**.
- **Fixed JioDive Lens Spacing (`Off-Axis Distortion`):** JioDive has focus/diopter wheels, **not** mechanically sliding lenses. Software IPD shifting (`screen_ipd_mm` `52–78 mm`) aligns stereo convergence cleanly, but shifting images off the optical center adds slight edge distortion.
- **No Native Multi-Cam 6DoF Hardware (`Monocular Seated VIO` Only):** JioDive is a passive shell (`3DoF` IMU only) with no stereo tracking cameras, depth sensors, or tracked hand wands. Phase 13.4's built-in `PhoneVio6DoF` (`lk_imu`) estimates seated lean parallax (`|px|,|pz| <= 0.42 m`, `|py| <= 0.28 m`, `Guardian` boundary fade `0.30..0.46 m`) from a **monocular camera with an assumed `1.8 m` scene depth** (`160×120` LK optical flow + `500 Hz` IMU SLERP + stationary yaw-bias lock), so translation scale is approximate parallax rather than true metric room-scale SLAM. Outside-in PC webcam tracking (`--6dof`/`--peek`, `~50–100+ ms` smoothed latency) remains CLI-only.
- **Dim-Room & Low-Feature `3DoF` Fallback (`luma01 < 0.14`):** Monocular optical flow and `MediaPipe` hand tracking lose track in dim lighting or textureless rooms. `LumaDimStateMachine` raises a dim-room warning (`luma01 < 0.14` for `2000 ms`, cleared `>= 0.18` for `2000 ms`), and `PhoneVio6DoF` smoothly decays translation and yaw-bias back to `3DoF` (`tau = 0.55 s`) on `"dark"` (`luma01 < 0.14`) or `"low_features"` (`< 8` inliers for `> 0.5 s`).
- **Camera Thermal Step-Downs (`38.5 °C` / `40.0 °C`):** Camera2 capture + JPEG/GRAY8 encoding adds heat on top of `HEVC` decode. `ThermalGovernor.kt` caps hand/6DoF uplink to `<= 20 fps` USB / `<= 15 fps` Wi-Fi, steps down to **`10 fps`** when `effSkinC >= 38.5 °C` (or `headroom >= 0.84`), and pauses `VRU1` camera uplink (**`0 fps`**) + triggers `PhoneVio6DoF` **`3DoF` fallback** when `effSkinC >= 40.0 °C` (`thermalStatus >= 1` or `headroom >= 0.92`), requiring `<= 37.5 °C` for `45 s` to recover. (Peek / `F8` Backdrop uses local GL `SurfaceTexture` with zero `VRU1` camera uplink, though Camera2 preview still draws modest power.)
- **Thermal Ceiling of Passive Phone Chassis:** PC offload eliminates heavy 3D shader heat, but AMOLED + PMIC + hardware decode in a semi-closed shell still gradually warms over long sessions unless vented/cooled.
- **JioDive Ergonomics & Condensation:** Face weight, glasses clearance, and lens fogging are physical shell constraints.
- **Wireless RF Airtime Variance:** Even with UDP `9946` discovery + ABR (`10.0 Mbps` baseline), shared Wi-Fi adds `~5–12+ ms` jitter vs. `USB` (`24.0 Mbps`). Use USB for serious latency/thermal runs.
- **PC Laptop Thermal Budget & Windows Optimus GPU Routing:** Running game/3D rendering + NVENC + DXGI capture + vision pipelines pulls more RTX 4060 + CPU power than synthetic Desktop Cinema (`61–62 °C` max measured at `~7.3 W` GPU). Furthermore, on Windows Optimus laptops, running on **battery** can route standalone `ModernGL` processes (including `pytest` GPU tests in `test_pipeline.py` and `test_phase11.py`) onto the **Intel iGPU** instead of the **NVIDIA GeForce RTX 4060**, causing NVENC/GL renderer mismatches. Always keep the laptop on **AC power** (and/or set Windows **Graphics Preference -> High Performance** for `.venv\Scripts\python.exe`).

---

## 3. Sidestepped / Partially Solved Scope Boundaries
*(These are bypassed for your single-user PC rig rather than solved universally)*
- **Hardware Fragmentation & Multi-Phone Support:** Tuned for Galaxy A35 (`ICM42632M` `500 Hz` gyro + `c2.exynos.hevc`); untested across arbitrary other Android phones.
- **Abandoned Mobile VR SDKs (`Gear VR / Daydream`):** Bypassed cleanly via custom Android APK + PC `OpenVR` / `OpenTrack`, without magically reviving old standalone mobile APKs.
- **`OpenVinsAdapter` Optional IPC Stub & Optional External Phase 13 Binaries:** `OpenVinsAdapter` (`T8VR_OPENVINS_PIPE` / `ov_msckf`) is an optional external IPC bridge stub; when no external `ov_msckf` runtime is installed, `PhoneVio6DoF` actively uses its built-in `lk_imu` optical-flow + Kalman tracker. Similarly, `whisper.cpp` (`T8VR_WHISPER_BIN`, `T8VR_WHISPER_MODEL`) and `mediapipe` are optional external dependencies not bundled in the repository; all Phase 13 logic and fallback paths are verified (`137/137` `pytest`, `31/31` Android unit tests), while live wearable A35 testing (`RZCY82B1JHY` currently disconnected) remains pending USB reconnection.
- **SteamVR & OpenXR Live Execution:** `driver_t8vr.dll` passes DX11 SwapSet `SubmitLayer`/`Present` in `test_driver_harness.exe` and is pre-registered in `openvrpaths.vrpath`, **but SteamVR is not yet installed on this PC**, so live SteamVR/OpenXR game execution remains unverified until you install Steam & SteamVR.
- **Biological / Social Factors:** `13+` age guidance, 20-minute eye breaks, social isolation, and online multiplayer moderation sit outside software fixes.
