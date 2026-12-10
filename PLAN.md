# PC-Rendered VR Streaming Plan for Samsung Galaxy A35 5G + JioDive

> **Goal:** Offload all stereoscopic (2-eye) 3D VR rendering from a **Samsung Galaxy A35 5G** inside a **JioDive** headset to your **Windows PC**, using the phone strictly as a low-overhead **IMU/gyro sender + hardware video decoder + lightweight warp/distortion viewer** to slash phone heat while keeping rotational latency comfortable.

---

## 1. Hardware Baseline (Verified)

### Phone: Samsung Galaxy A35 5G (`SM-A356E`, Verified via ADB)
- **OS & SoC:** **Android 17 (SDK 37)** / **One UI 9 (`90000`)**, **Exynos 1380 (`s5e8835`)** (`arm64-v8a` — 4× Cortex-A78 @ 2.4 GHz, 4× Cortex-A55 @ 2.0 GHz, ARM Mali-G68 MP5 GPU)
- **Display:** 6.6" Super AMOLED, **`1080 × 2340`** FHD+ (450 dpi, supported hardware refresh modes: **120.0 Hz** w/ 9.3 ms presentation deadline and **60.0 Hz** w/ 17.7 ms deadline; max manual luminance 450 nits). In landscape SBS stereo, max physical allocation is `1170 × 1080` per eye.
- **Hardware Video Decoders (`dumpsys media.player`):**
  - `c2.exynos.hevc.decoder` (`hw-accelerated: 1`, Main & Main10 up to Level 6.1, **80 Mbps** max, `1,224,000` blocks/s, measured **415–416 FPS @ 1080p** / **86–87 FPS @ 4K**, supports zero-copy `Surface` output).
  - `c2.exynos.h264.decoder` (`hw-accelerated: 1`, ConstrainedBaseline/Main/High up to Level 6.1, **80 Mbps** max, `1,224,000` blocks/s, measured **411–413 FPS @ 1920×1088**).
  - **Critical Decoder Finding:** Both Exynos hardware decoders report **`feature-low-latency = 0`** in Codec2 HAL! Therefore, the PC encoder bitstream *must* explicitly signal zero frame reordering (`0 B-frames` + VUI `num_reorder_frames=0` / `max_dec_pic_buffering=1`) alongside `KEY_OPERATING_RATE` / `KEY_PRIORITY=0` so frames flush immediately without a 1–3 frame reorder buffer.
  - **AV1 Confirmed Software-Only:** Both `c2.android.av1-dav1d.decoder` and `c2.android.av1.decoder` report `software-only: 1, hw-accelerated: 0` (40 Mbps cap). **Strictly avoid AV1.**
- **USB Port & ADB:** USB Type-C wired at **USB 2.0** speed (`adb reverse` `UsbFfs` verified working; `adb exec-out` shell-piped read measured ~**72.9 Mbps** baseline floor, leaving comfortable headroom for a 25–35 Mbps HEVC stream over raw `adb reverse` TCP sockets).
- **Wireless:** Dual-band **Wi-Fi 6 (802.11ax)** + Wi-Fi Direct.
- **IMU (`dumpsys sensorservice`):**
  - **Critical Sensor Finding:** `Samsung Game Rotation Vector Sensor` caps at **`100.00 Hz`** (10 ms period, slower than the 120 Hz screen), whereas the raw **`ICM42632M Gyroscope`** and **`ICM42632M Accelerometer`** (TDK InvenSense) run up to **`500.00 Hz`** (2 ms period)! Our custom client should read raw 500 Hz gyro/accel (or fuse 500 Hz gyro deltas with `GameRotationVector`) for crisp 120 Hz ATW reprojection.
- **Power / Charging (Verified Live):** Supports **Battery Protection → Maximum (`80–85%`)** (`mProtectBatteryMode: 1` already active on your device). At 85% plugged into PC USB, `dumpsys battery` reported `status: 4` (Not charging), `current_avg: -1 mA` — eliminating active battery charging heat! (*Note:* Samsung *Pause USB Power Delivery* still requires a ≥25W USB-PD PPS wall charger, so keeping Battery Protection on and pre-charging to ≥80% is key over PC USB.)
- **Idle Thermal Baseline (`dumpsys thermalservice`):** `AP: 36.5°C`, `SKIN: 34.4°C`, `BAT: 32.1°C`, `USB: 31.9°C`, `Thermal Status: 0`.

### Headset: JioDive (Model JD-003)
- **Optics:** ~90° FOV custom aspheric lenses with center & side focus/diopter wheels; physical bottom-right center-click button.
- **Electronics:** None (no onboard IMU, display, or fan; relies 100% on the phone).
- **Cooling:** Semi-open front frame + breathable face mesh/foam (better than fully sealed plastic viewers, but still traps screen and SoC heat against your face).
- **Software Lock-in:** Official QR code targets JioImmerse (Jio-network locked). Custom/SteamVR pipelines must supply their own lens barrel-distortion parameters tuned for ~90° FOV.

### Host PC (Detected Locally)
- **GPU:** **NVIDIA GeForce RTX 4060 Laptop GPU** (Ada Lovelace — 8th-gen **NVENC** with ultra-low-latency H.264/HEVC encoding) + Intel UHD Graphics (Optimus hybrid: VR rendering and NVENC *must* be pinned to the RTX 4060).
- **CPU / RAM:** 13th Gen Intel Core i7-13650HX, 32 GB RAM.
- **Current Network:** Connected via **Intel Wi-Fi 6 AX201 160MHz** (currently 272 Mbps link speed; no active Ethernet cable connected).
- **Toolchain Already Installed:** Android SDK (`adb.exe`, NDK, CMake, build-tools), JDK 21, Python, Node.js, FFmpeg. (*SteamVR is not currently installed at the default Steam path.*)

---

## 2. Research Findings: Effectiveness, Thermals, Latency & Efficiency

### A. How Effective Is PC Offloading?
**High visual & thermal effectiveness, with two critical engineering caveats:**

1. **Massive Quality & GPU Offload Win:** Your RTX 4060 Laptop GPU easily drives dual-eye stereo scenes at 60–120 FPS with full PC fidelity, freeing the A35's Mali-G68 MP5 from heavy shaders, geometry, and game logic.
2. **Caveat 1 — 3DoF Limit:** Because JioDive + Galaxy A35 only provide gyro/accel/compass data, tracking is **3DoF** (look around: pitch, yaw, roll). It is great for VR media/cinema, virtual monitors, seated cockpit sims (racing/flight), and 3DoF experiences, but cannot track leaning or walking without adding an external camera/ARCore tracker.
3. **Caveat 2 — A "Dumb Video Player" Alone Feels Laggy:** If the phone only decodes raw video frames with zero on-device reprojection, every head turn incurs the full round-trip (`Gyro → Transport → PC Render → NVENC → Transport → MediaCodec → Display` = **25–65+ ms**). In VR, rotational latency above **20 ms** feels swimmy and causes motion sickness. Keeping a tiny **single-pass Asynchronous Timewarp (ATW) + barrel-distortion shader** on the phone (~1–2 ms GPU cost) cuts *perceived* rotational latency down to **~8–16 ms** while still keeping the phone cool.

---

### B. Thermal Benefit Analysis (What Improves vs. Hidden Heat Traps)

Why did the Galaxy A35 overheat quickly before? Inside a strap-on headset, a passive smartphone has only ~**3–5 W** of sustained thermal dissipation headroom before throttling. Native mobile VR stacks 4 simultaneous heat sources:
- Exynos 1380 CPU + Mali-G68 stereo 3D rendering (~3–6 W+ sustained die heat)
- AMOLED screen at high brightness + 120 Hz (~1.5–4 W+ across the front glass)
- 5G cellular modem (if streaming online VR content, ~1–2 W+ radio/PMIC heat)
- Warm face-pocket enclosure blocking airflow

**What PC offloading actually buys you:**
- Moving 3D rendering off the phone replaces heavy Mali-G68 shader execution and CPU game ticks with the Exynos 1380's **fixed-function hardware video decoder (ASIC)**, which decompresses H.264/HEVC at much lower wattage and predictable thermal load.

**The 4 Hidden Heat Traps That Still Overheat the A35 (and How to Eliminate Them):**

| Heat Trap | Why It Still Happens in "Video-Only" Mode | Concrete Fix |
| :--- | :--- | :--- |
| **1. AMOLED Brightness (1.5–4 W)** | AMOLED power scales nonlinearly: 100% brightness uses ~3–4× more watts than 30% brightness, heating the screen right against the phone chassis. | Inside the dark JioDive housing, lock manual brightness to **25–40%** (~0.3–0.8 W) and turn off Auto-Brightness. |
| **2. USB Trickle-Charging Heat** | Plugging into a PC USB port delivers 5V charging into the battery (and *cannot* trigger Samsung's "Pause USB Power Delivery", which needs ≥25W PD PPS). Charging + decoding generates double heat in the PMIC/battery. | Enable **Battery Protection → Maximum (80%)** and charge to 80% before playing so active charging stops, **or** stream over clean direct 5 GHz Wi-Fi. |
| **3. 5G Modem & Weak Wi-Fi TX** | Active 5G data or weak/congested Wi-Fi causes continuous RF power ramping and packet retransmissions, wiping out SoC GPU savings. | Turn on **Airplane Mode** first, then enable **only Wi-Fi** (or keep Airplane Mode fully on when using wired USB `adb`). |
| **4. AV1 Software Decode Trap** | Exynos 1380 lacks hardware AV1 decoding. Streaming AV1 from RTX 4060 forces CPU software decoding, spiking Cortex-A78 heat back up. | Strictly force **HEVC (H.265)** or **H.264** on the PC encoder. Never send AV1 to the A35. |

---

### C. Motion-to-Photon (MTP) Latency Breakdown

Target VR comfort threshold: **< 20 ms** rotational MTP.

| Pipeline Stage | Double-Hop Wi-Fi *(PC↔Router↔Phone)* | Wired USB 2.0 *(`adb reverse`)* | Wired USB 2.0 + **Client ATW** |
| :--- | :--- | :--- | :--- |
| **1. Gyro Read & Fusion** | 2–5 ms | 2–4 ms | 1–2 ms *(sampled at scanout)* |
| **2. Pose Upload (Phone → PC)** | 4–10 ms *(+ jitter)* | 0.5–1.5 ms | *(Used for scene/parallax, not rotation)* |
| **3. PC Render (RTX 4060)** | 3–6 ms | 3–6 ms | *(Async to head rotation)* |
| **4. NVENC Encode (ULL P1–P4)** | 3–5 ms | 3–5 ms | *(Async)* |
| **5. Video Transport (PC → Phone)** | 5–15 ms *(shared airtime)* | 1–2 ms *(~40 Mbps vs ~300 Mbps cap)* | *(Async)* |
| **6. `MediaCodec` (`KEY_LOW_LATENCY`)** | 7–12 ms | 7–12 ms | *(Async)* |
| **7. Phone ATW + Barrel Warp** | — | — | **1–2 ms** *(single GLES pass)* |
| **8. Display Scanout (120Hz / 60Hz)** | 4–12 ms | 4–12 ms | 4–8 ms *(at 120Hz)* / 8–16 ms *(at 60Hz)* |
| **Perceived Rotational MTP** | **~30–65+ ms (spikes >80 ms)** | **~18–35 ms** | **~8–16 ms *(est.; see `KNOWN_LIMITS.md`)*** |

> **Important Network Finding for Your PC:** Your laptop is currently connected to your router over **Wi-Fi (272 Mbps)**, not Ethernet. If both your PC and phone talk through the router over Wi-Fi, every packet crosses the wireless air twice (double airtime contention + jitter). Either use **USB (`adb reverse`)**, plug the PC into **Ethernet**, or test a **direct 5 GHz Windows Mobile Hotspot / Wi-Fi Direct** link from the Intel AX201 adapter.

---

### D. Existing Software Options vs. Custom Build

| Option | Stack | Latency / Thermal Fit | Pros | Cons / Blockers for Your Setup |
| :--- | :--- | :--- | :--- | :--- |
| **PhoneVR v2.0.0-beta + ALVR v20.8.0** *(Open Source)* | SteamVR + ALVR v20.8.0 server + PhoneVR APK | **Good** (~20–35 ms); hardware NVENC + MediaCodec | Free, open source, USB/ADB & Wi-Fi support, actively uses ALVR's low-latency pipeline | Requires installing SteamVR + exact matching ALVR `v20.8.0`; built around legacy Cardboard/GVR APIs that can hit Android 15–17 foreground/refresh-rate quirks |
| **iVRy** *(Freemium)* | SteamVR driver + Android client | **Good** (~20–30 ms over USB) | Easiest SteamVR setup; reliable USB mode | Free tier turns grayscale after ~5–10 mins; paid license needed; Windows USB RNDIS driver quirks |
| **VRidge (RiftCat)** *(Commercial)* | Proprietary server + Android client | **Moderate** | Polished UI | Paid with short free trial; higher pipeline latency than ALVR |
| **Sunshine + Moonlight + OpenTrack** *(Open Source)* | NVENC desktop/game stream + UDP gyro → mouse/TrackIR | **Poor–Moderate** (40–80+ ms) | Works for non-VR/sim games without SteamVR | No lens barrel distortion; no ATW; OpenTrack Accela smoothing adds 10–30 ms lag |
| **Custom Minimal Streamer (`t-8-VR`)** *(Recommended if building)* | Custom PC Host (NVENC + OpenXR/3D/Desktop SBS) + Thin Android Client (`MediaCodec` + Single-Pass ATW/Distortion) | **Best** (**~8–16 ms perceived MTP**, minimal thermal footprint) | Zero bloat; `adb reverse` avoids RNDIS bugs; locked `KEY_LOW_LATENCY=1` + HEVC; exact JioDive distortion + overscan ATW; built-in telemetry | Requires development (~3 phases); SteamVR bridge is optional/later if you only need custom 3D apps, VR cinema, or virtual monitor first |

---

## 3. Recommended Efficiency Blueprint (Applies to Any Option)

1. **Video Codec & Resolution Sweet Spot:**
   - Codec: **HEVC (H.265) 8-bit** (or H.264 Constrained Baseline/High if decode flush jitter is lower during A/B testing). **Never AV1** (`software-only` on A35).
   - Resolution: **`2340 × 1080`** (exact native panel, fits `1,224,000` blocks/s up to **120 FPS**) or **`2560 × 1280` Side-by-Side (SBS)** (gives ~10–15% ATW overscan margin; `1,224,000` blocks/s hardware decoder limit tops out around **95 FPS**, ideal for **60 FPS stream + 120 Hz ATW**!).
   - Bitrate: **24.0 Mbps CBR** (USB `adb reverse` default) / **10.0 Mbps CBR** (Wi-Fi default w/ ABR; Zero B-frames, IDR / intra-refresh, NVENC `P1` + `Ultra Low Latency` + explicit VUI zero-reorder-frames).
   - Frame rate: **60 FPS** for maximum battery/thermal endurance (120Hz display refresh with 60fps video + 120fps ATW reprojection gives buttery head tracking at half the decode/encode wattage!), or **90/120 FPS** (`2340×1080`) for high-speed sim/action if thermals hold.
2. **Android Client Efficiency:**
   - `MediaFormat.KEY_LOW_LATENCY = 1` + `KEY_OPERATING_RATE = 120` + `KEY_PRIORITY = 0`, paired with a **zero-reorder bitstream** (`max_dec_pic_buffering=1` / `0 B-frames`) since `c2.exynos` reports `feature-low-latency = 0`.
   - Zero-copy path: `MediaCodec` → `SurfaceTexture` (`GL_TEXTURE_EXTERNAL_OES`) → **Single-Pass OpenGL ES 3.0 Fragment Shader** (ATW rotational warp + JioDive radial barrel distortion `k1`/`k2` + slight chromatic aberration offset).
   - `SensorManager.SENSOR_DELAY_FASTEST` (`HIGH_SAMPLING_RATE_SENSORS` permission) reading raw **`ICM42632M Gyroscope` + `Accelerometer` at up to 500 Hz** (avoiding the 100 Hz cap of `Samsung Game Rotation Vector Sensor`) with lightweight Madgwick/complementary fusion + manual recenter trigger via JioDive's bottom-right click button (`MotionEvent`).
3. **Thermal & Power Hygiene on Galaxy A35:**
   - Turn on **Airplane Mode → Wi-Fi ON** (or Wi-Fi OFF too if using `adb reverse` USB).
   - Set **Battery Protection → Maximum (80%)** and pre-charge to 80% before plugging into PC USB.
   - Lock screen brightness manually to **30–40%**.
   - Pin PC server/renderer process to **NVIDIA RTX 4060** in Windows Graphics Settings (avoid Intel UHD capture/encode overhead).

---

## 4. Phased Implementation `@plan`

### Phase 0 — Baseline Benchmark & Hardware Validation *(Completed — Hardware Checks Passed)*
*Verified directly on your `SM-A356E` over ADB:*
1. ✅ USB Debugging authorized (`RZCY82B1JHY`, Android `17` / SDK `37`, One UI `9.0`).
2. ✅ Confirmed **500 Hz** raw `ICM42632M` gyro/accel vs. **100 Hz** fused `Game Rotation Vector`, **`c2.exynos.hevc/h264`** hardware decode (~415 FPS @ 1080p, `feature-low-latency = 0`), software-only AV1, **120 Hz** OLED mode, active **80–85% Battery Protection** (`0 mA` active charging at 85%), and working `adb reverse` (`UsbFfs`).
3. *(Optional)* Benchmark **PhoneVR v2.0.0-beta + ALVR v20.8.0** (or **iVRy** free demo) if you want to compare turnkey SteamVR before building custom, or proceed straight to **Phase 1**.

### Phase 1 — Custom Ultra-Low-Latency Transport & Echo Loop *(Completed)*
*Verified on RTX 4060 + Galaxy A35 over USB `adb reverse`:*
- ✅ Pipelined GPU stereo renderer (`pc-host/stereo_renderer.py`, GPU RGBA→NV12) + zero-delay `hevc_nvenc` (`pc-host/nvenc_encoder.py`) holding **60.0 FPS** (`~2.4–6.8 ms` render, `~3.8–15 ms` NVENC).
- ✅ **487–490 Hz** `ICM42632M` IMU (`ImuTracker.kt`) + `c2.exynos.hevc.decoder` (`~8–12 ms` decode) + `25–39 ms` Echo RTT and **+2 °C** thermal stability over extended sessions.

### Phase 2 — Client-Side Asynchronous Timewarp (ATW) & JioDive Calibration *(Completed)*
*Eliminates rotational swimminess, aligns JioDive optics, and eliminates tremor:*
- ✅ **Single-Pass OpenGL ES 3.0 Fragment Shader (`VrGlRenderer.kt`):**
  1. `110°` overscan PC rendering (`2560×1280`) reprojected onto `96°` viewer FOV via `delta_rot = inv(frame_q) * predicted_q` (`~5 ms` forward IMU scanout prediction).
  2. Physical screen IPD shift (`74.0 mm` saved default for Galaxy A35 + JioDive), radial `k1`/`k2` barrel pre-distortion (`0.25`/`0.06`), and lateral chromatic aberration (`CA 0.010`) in one pass.
- ✅ **Anti-Shake Filtering (`ImuTracker.kt`):** Factory-calibrated `500 Hz` `TYPE_GYROSCOPE` + gentle horizon lock (`alpha = 0.0015`) + adaptive One-Euro quaternion smoothing.
- ✅ **Dual Calibration (`calib.json` + `SharedPreferences`):** On-phone `CALIB` drawer + live PC keyboard hotkeys (`C` optical grid, `A/D`, `W/S`, `Q/E`, `Y/U`, `O/P`, `Z/X`, `T/V/M/R`).

### Phase 3 — Real PC Content Sources *(Completed — Modes A, B & Non-SteamVR Bridge)*
Implemented directly on RTX 4060 + PyAV + ModernGL without requiring SteamVR:
1. **Mode A — Virtual Cinema & Giant Curved Desktop Monitor (`pc-host/desktop_capture.py`):**
   - ✅ Spawns an Optimus-clean capture worker (`SHIM_MCCOMPAT` stripped so Intel UHD sees the laptop panel while RTX 4060 renders & encodes!) trying DXGI `ddagrab` (w/ `scale_d3d11`) → `gdigrab` → `BitBlt` over lock-free double-buffered shared memory onto a curved 3D theater screen with mipmaps. Supports flat, 3D SBS, Over-Under, and direct HMD SBS passthrough.
2. **Mode B — GPU-Accelerated 2D / 3D-SBS / OU / VR180 / VR360 Media Player (`pc-host/media_player.py`):**
   - ✅ Streams video files via PyAV directly as planar YUV420p GPU textures (`upload_yuv420p`, skipping CPU RGB conversion) onto curved cinema (`flat`, `sbs`, `ou`) or pixel-exact raycast spherical projections (`vr180`, `vr360`, `vr360_tb`), plus built-in procedural VR180 demo when no file is specified.
3. **Mode C — OpenTrack Head-Tracking Bridge & SteamVR Status (`pc-host/opentrack_bridge.py`):**
   - ✅ Streams real-time `yaw/pitch/roll` (`48-byte` UDP `127.0.0.1:4242`) to OpenTrack/sim games alongside `--mode desktop --stereo sbs` / `sbs_immersive`. (*Full SteamVR HMD bridge remains optional whenever SteamVR + ALVR / OpenVR SDK are installed.*)

### Phase 4 — Thermal, Power & Wireless Polish *(Completed)*
- ✅ **Untethered 5 GHz Wi-Fi Streaming (`pc-host/wifi_discovery.py`, `--wifi`):** Added UDP port `9946` beacon/probe auto-discovery, dynamic `USB ↔ Wi-Fi` switcher + manual IP dialog on the phone (`NetClient.kt` / `MainActivity.kt`), live inter-frame network jitter (`Jit ms`), and automatic NVENC bitrate adaptation (`set_bitrate_mbps`) + IDR recovery on Wi-Fi stalls.
- ✅ **Thermal & Latency Stress Profiler (`pc-host/thermal_profile.py`):** Logs `dumpsys battery`, `thermalservice` (`AP` / `SKIN` / `BAT`), Mali GPU clock (`MHz`), and `T8VR` telemetry (`Echo`, `Jit`, `Dec`, `Draw`) to CSV with ΔT summary.
- ✅ **Cool HUD Polish (`MainActivity.kt`):** Added 3-step AMOLED dimming (`DIM:35%` / `15%` / `70%`), `AUTO-HIDE HUD` (5s after connecting), and locked finalized cool defaults (`USB + 60 Hz + Desktop Cinema + minimal 5-button HUD`).

### Phase 5 — Native SteamVR Driver, Hands-Free Clicker & 1-Click Launcher *(Completed)*
- ✅ **OpenVR / SteamVR DirectMode Driver (`steamvr-driver/t8vr/bin/win64/driver_t8vr.dll`, `pc-host/steamvr_bridge.py`):** Built native C++ driver exposing `IServerTrackedDeviceProvider`, `IVRDisplayComponent`, `IVRDriverDirectModeComponent` (RTX 4060 Adapter LUID + D3D11 shared texture sets + `SubmitLayer`/`Present`), 60 Hz vsync/pose pacing, and a 3DoF gaze controller (`Setup_SteamVR_Driver.bat` registers into `%LOCALAPPDATA%\openvr\openvrpaths.vrpath`).
- ✅ **Hands-Free JioDive Clicker & Gaze Mouse Control (`pc-host/gaze_input.py`, `protocol.py`, Android `NetClient.kt`/`MainActivity.kt`):** 32-byte `InputPacket` (`VRI1`), analytical curved-monitor raycast cursor reticle (`stereo_renderer.py`), Windows `SendInput` click/scroll (yielding automatically to physical mouse motion), JioDive tap-to-click / `0.5s` hold-to-recenter, and full Android Gamepad/media remote key support.
- ✅ **1-Click Desktop Launcher (`pc-host/launcher.py`, `t-8-VR.bat`, Desktop `t-8-VR.lnk`):** Dark compact `tkinter` launcher that auto-starts USB Desktop Cinema + wakes/launches the phone app in 1 click without PowerShell.

---

## CHAPTER 2 — Solution Optimization & Next Phases
Chapter 2 (Phases 6–10) and the full engineering scorecard / hardware limits were split into dedicated documents for clarity:
- **[ROADMAP.md](ROADMAP.md)** — Forward plan, validated measurement tests, pass/fail acceptance criteria per phase, and controller/6DoF priorities.
- **[KNOWN_LIMITS.md](KNOWN_LIMITS.md)** — Ground-truth observed metrics vs. estimates, physical hardware limits, and sidestepped scope boundaries.
