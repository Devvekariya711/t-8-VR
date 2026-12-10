# Known Limits & Honest Engineering Scorecard

This file separates **verified capabilities** on the tested **Galaxy A35 5G (`SM-A356E`) + JioDive (`JD-003`) + RTX 4060 Laptop** setup from things that are **sidestepped**, **only partially solved**, or **hard physical limits**.

---

## 1. Measurement Ground Truth vs. Estimates

| Metric | Measured Directly vs. Calculated | Observed Range / Notes |
| :--- | :--- | :--- |
| **Network + Decode Echo RTT** | **Measured** (PC & Android logs) | **`46.9–58.3 ms`** steady over USB (`adb reverse`), **`59.5–64.6 ms`** steady over Wi-Fi (`thermal_matrix_summary.csv`). |
| **Phone Decode & GL Draw** | **Measured** (`VideoDecoder` / `VrGlRenderer`) | `Dec 9.7–16.0 ms` (`c2.exynos.hevc.decoder`, `feature-low-latency = 0`); `Draw 3.7–8.5 ms`. |
| **Perceived Rotational MTP (`~8–16 ms`)** | **Calculated Estimate — Not Yet Filmed** | Wait for Phase 6 `240 fps` slow-motion camera test (`--mode mtp`) to verify true photon latency with `ATW:ON`. |
| **Phone GPU Clocks & Battery Draw** | **Measured** (`/sys/kernel/gpu/gpu_clock`, `dumpsys battery`) | `60 Hz = 221.0 MHz` floor; `120 Hz = 453–650 MHz`. USB Battery Protection holds `85% → 84%` over 30 min (`-1 to -2 mA`). |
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
- **PC Laptop Thermal Budget:** Running game/3D rendering + NVENC + DXGI capture + OpenCV vision pulls substantial RTX 4060 + CPU power; keep the laptop on AC power in Performance mode.

---

## 3. Sidestepped / Partially Solved Scope Boundaries
*(These are bypassed for your single-user PC rig rather than solved universally)*
- **Hardware Fragmentation & Multi-Phone Support:** Tuned for Galaxy A35 (`ICM42632M` `500 Hz` gyro + `c2.exynos.hevc`); untested across arbitrary other Android phones.
- **Abandoned Mobile VR SDKs (`Gear VR / Daydream`):** Bypassed cleanly via custom Android APK + PC `OpenVR` / `OpenTrack`, without magically reviving old standalone mobile APKs.
- **SteamVR & OpenXR Live Execution:** `driver_t8vr.dll` passes DX11 SwapSet `SubmitLayer`/`Present` in `test_driver_harness.exe` and is pre-registered in `openvrpaths.vrpath`, **but SteamVR is not yet installed on this PC**, so live SteamVR/OpenXR game execution remains unverified until you install Steam & SteamVR.
- **Biological / Social Factors:** `13+` age guidance, 20-minute eye breaks, social isolation, and online multiplayer moderation sit outside software fixes.
