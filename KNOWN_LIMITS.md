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
| **PC RTX 4060 Load & Thermals** | **Measured** (`nvidia-smi` during `20-min` runs) | Peaked at `61.0 °C` (`60 Hz`, avg `56.07 °C`, `7.22 W`) and `62.0 °C` (`120 Hz`, avg `52.74 °C`, `7.34 W`), well under `82 °C`. |
| **Safe Sustained Skin Limit** | **Measured** (`dumpsys thermalservice`) | Android flips `thermal_status` from `0 → 1` (`LIGHT` throttling) when **`SKIN >= 40.1 °C`** (`AP >= 46.0 °C`). |

---

## 2. Hard Physical & Optical Limits (Cannot Be Coded Away)

- **Panel Resolution & Screen-Door Effect (`2340 × 1080`, `1170 × 1080` per eye):** Magnified across ~`90°` FOV by JioDive lenses, tiny Windows desktop text (`100%` DPI) blurs between subpixels. Mitigation: Windows `150%+` DPI scaling + post-decode `CAS` sharpening + zooming virtual screen.
- **`60 Hz` Full-Persistence Motion Blur vs. `120 Hz` Heat:** On a full-persistence OLED without hardware black-frame strobing, `60 Hz` shows visible motion blur during fast head sweeps, while `120 Hz` more than doubles phone GPU clock (`221 → 490 MHz` avg, `+1.1` to `+5.7 °C` AP peak). Both presets are exposed so you can choose **Cool (`60 Hz`)** or **Smooth (`120 Hz` with external cooling/shorter sessions)**.
- **Fixed JioDive Lens Spacing (`Off-Axis Distortion`):** JioDive has focus/diopter wheels, **not** mechanically sliding lenses. Software IPD shifting (`screen_ipd_mm` `52–78 mm`) aligns stereo convergence cleanly, but shifting images off the optical center adds slight edge distortion.
- **No 6DoF Hardware (`3DoF` IMU Only) & Basic Physical Inputs:** JioDive has no cameras, depth sensors, or tracked hand wands; translation (`6DoF`) requires adding outside-in PC webcam tracking (`~50–100+ ms` smoothed latency, good for cockpit lean rather than room-scale dodging).
- **Thermal Ceiling of Passive Phone Chassis:** PC offload eliminates heavy 3D shader heat, but AMOLED + PMIC + hardware decode in a semi-closed shell still gradually warms over long sessions unless vented/cooled.
- **JioDive Ergonomics & Condensation:** Face weight, glasses clearance, and lens fogging are physical shell constraints.
- **Wireless RF Airtime Variance:** Even with UDP `9946` discovery + ABR (`10.0 Mbps` baseline), shared Wi-Fi adds `~5–12+ ms` jitter vs. `USB` (`24.0 Mbps`). Use USB for serious latency/thermal runs.
- **PC Laptop Thermal Budget:** Running game/3D rendering + NVENC + DXGI capture + OpenCV vision pulls more RTX 4060 + CPU power than synthetic Desktop Cinema (`61–62 °C` max measured at `~7.3 W` GPU); keep the laptop on AC power in Performance mode when adding live 3D games + webcam 6DoF.

---

## 3. Sidestepped / Partially Solved Scope Boundaries
*(These are bypassed for your single-user PC rig rather than solved universally)*
- **Hardware Fragmentation & Multi-Phone Support:** Tuned for Galaxy A35 (`ICM42632M` `500 Hz` gyro + `c2.exynos.hevc`); untested across arbitrary other Android phones.
- **Abandoned Mobile VR SDKs (`Gear VR / Daydream`):** Bypassed cleanly via custom Android APK + PC `OpenVR` / `OpenTrack`, without magically reviving old standalone mobile APKs.
- **SteamVR & OpenXR Live Execution:** `driver_t8vr.dll` passes DX11 SwapSet `SubmitLayer`/`Present` in `test_driver_harness.exe` and is pre-registered in `openvrpaths.vrpath`, **but SteamVR is not yet installed on this PC**, so live SteamVR/OpenXR game execution remains unverified until you install Steam & SteamVR.
- **Biological / Social Factors:** `13+` age guidance, 20-minute eye breaks, social isolation, and online multiplayer moderation sit outside software fixes.
