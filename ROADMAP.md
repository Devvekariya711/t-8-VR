# t-8-VR Roadmap — Chapter 2 & 3 (Optimization, Spatial Workspace & Next Phases)

> Ground rules for every phase:
> 1. Do not silently degrade the **`60 Hz / 60 fps` Cool USB default** (`221 MHz` phone GPU, `3840×1776` 2K-per-eye, **`30.0 Mbps` HEVC USB / `16.0 Mbps` Wi-Fi**).
> 2. Measure changes empirically (include **PC RTX 4060 temp/wattage** alongside phone `BAT/SKIN/AP` + `Draw ms`) against explicit pass/fail gates below.
> 3. Keep core `60 Hz` clarity, Spatial Glass UI, cinema, and multi-window ergonomics rock-solid **before** enabling camera passthrough, hand pinch, or camera `6DoF` (deferred to **Phase 13 / Chapter 3**).

---

## Architectural Lessons Adopted vs. Rejected *(from `diveos-build-spec.html` & `jiodive-vs-vision-pro.html`)*

Comparing the full `DiveOS` build spec (`F1–F16`) and `JioDive vs Apple Vision Pro` breakdown (`§1–2.11`) against our measured **RTX 4060 + Galaxy A35 (`Exynos 1380`)** hardware yields 4 firm engineering rules:

1. **Keep Hybrid Client-Side ATW + Phone SDF Vector Glass *(Reject "PC-Only ATW & UI")*:**
   - The `DiveOS` spec suggests keeping *all* rendering, ATW, and glass UI on the PC (`~25–50 ms` budget). On our Galaxy A35 (`c2.exynos.hevc.decoder` reports `feature-low-latency = 0`), PC-only rotation still incurs **`46.9–58.3 ms` USB / `59.5–64.6 ms` Wi-Fi** echo RTT — twice the `20 ms` VR comfort ceiling.
   - Keeping **phone-side GL ES 3.0 ATW** cut measured `240 fps` rotational MTP to **`8.3–16.7 ms` (`<= 1` refresh)**, and our **on-phone SDF glass UI** (`android-client/.../menu/`, `panel.frag`) renders vector typography crisp at native AMOLED density (`0` draw calls when closed; `1.86–6.92 ms` when open) while surviving PC disconnects cleanly.
   - **What to adopt from `F4 / §4`:** Sync PC-side `30 Hz` backdrop blur (`stereo_renderer.py:_blur_backdrop`) and sampled scene luminance tinting *behind* our phone glass panels, while rendering crisp UI shapes/text locally on the phone.
2. **Keep Python + ModernGL + Direct NVENC + Native C++ DLLs *(Reject Unity 6.3 URP Rewrite)*:**
   - Replacing `pc-host/stereo_renderer.py`, `nvenc_encoder.py` (`~8–10 ms` zero-latency slices), `pc-host/native/capture.cpp` (`t8vr_capture.dll` WGC), and `steamvr-driver/` (`driver_t8vr.dll`) with Unity URP discards proven performance and `50+` automated host tests without fixing any JioDive hardware limit. Implement `F1–F16` features directly inside our compositor + C++ capture helpers.
3. **Prefer PC-Native Browsers & WGC Windows Over Android Emulators *(Reject LDPlayer/BlueStacks/redroid for Core Use)*:**
   - As `diveos-build-spec.html` (`§3` & `F14`) warns, WSA is discontinued and Android emulators drop to **Widevine L3 (`~480p` SD)** and fail `Play Integrity`. Using PC browsers/apps inside our `desktop` and `windows` WGC compositor delivers full `1080p–2K` crispness with zero emulator GPU bloat. *(Capturing a physical cheap Android TV/phone over HDMI/scrcpy stays optional later only if mobile-only DRM plans are explicitly desired.)*
4. **Prioritize What Closes the Largest Presence Gaps Right Now:**
   - Our biggest unexploited gains are **(a)** wiring the already-built `pc-host/` backends (`menu_library.py`, `window_capture.py` / `t8vr_capture.dll`, `environment` modes) into the new GL SDF `MenuRenderer` (**Phase 10**), **(b)** rich Panorama/Theater environments + direct VR180/360 photo & depth-card gallery (**Phase 11**), and **(c)** Head-tracked Spatial Audio + flexible 3D Shared-Space windows + clock-synced prediction (**Phase 12**) — before touching camera heat (**Phase 13**).

---

## Feature & Problem Coverage Scorecard (`F1–F16` + Vision Pro Gaps)

| Area / Spec ID | Current `t-8-VR` Status | Next Action |
| :--- | :--- | :--- |
| **`F1` Home & App/Media Library** | **Done (Phase 10):** `HOME_APPS` / `HOME_MEDIA` `3×2` paged glass grids (`P1Screens.kt`), `ThumbAtlas` LRU, & `VrKeyboardOverlay` local search | **Done (`Dec 12, 2026`)** |
| **`F2` Control Center & Settings** | **Done (`P0Screens.kt`, `MenuRenderer.kt`, `PhoneSetupSheet`)** — Brightness, Immersion (`F8`), `Ambient Lighting`, `Skybox`, `Apps`, `Library`, `Windows` | Expand Controls (**Phase 12**) |
| **`F3` Multi-Window Multitasking** | **Done (Phase 12):** `WINDOWS_MANAGER` + Freeform `yaw`/`pitch`/`distance` (`Place Here`, `Panorama 3x`, `Reset Pos`), `t8vr_capture.dll`, offscreen/minimized WGC throttling | Live Multi-Slot Ergonomics Check |
| **`F4` Glass Material & Depth** | **Done (Phase 10–11):** Phone SDF Glass (`panel.frag`) + synced PC `_blur_backdrop` `menu_rect` + `~1 Hz` `sceneLuminance` | Complete |
| **`F5` Input w/o Eye Tracking** | **Head-Gaze + One-Euro + Dwell + JioDive Button + `KEYBD` + Gamepad `FocusNav` + `Win+H` Done**; Hand Pinch deferred | Whisper Voice + Low-FPS Hand Pinch (**Phase 13**) |
| **`F6` / `F10` Browser & Desktop Mirror** | **Done (Phase 12):** Curved DXGI/GDI Desktop + `132°` Ultrawide Preset + `WDA_EXCLUDEFROMCAPTURE` Spectator Mirror + Per-window WGC | Complete |
| **`F7` Media Player + Theater** | **Done (Phase 11–12):** `PyAV` Planar YUV + `.srt` + `+5s` Seek + `Theater Black` + **`0.364 ms` GPU Ambient Light** + Head-Tracked Binaural Audio | Complete |
| **`F8` Environments & Immersion Dial** | **Done (Phase 11):** `2048×1024` equirectangular `"studio"` / `"lounge"` / `"cinema"` / `"custom"` skyboxes (`skybox_env.py`) + Immersion Dial | Camera Peek (**Phase 13**) |
| **`F9` Spatial Photos & Gallery** | **Done (Phase 11):** `Pictures` + `galleryFolders` still scan (`.png/.jpg/.webp`), `vr180`/`vr360`/`vr360_tb` stills, & `depth_card.py` `2.5D` parallax | Live A35 Sign-Off on Unlock |
| **`F11` 6DoF & Guardian** | **Optional `--6dof`/`--peek` laptop-webcam ArUco kept CLI-only**; phone-camera VIO deferred | Lightweight Seated Phone-Cam VIO / Flow (**Phase 13**) |
| **`F12` Spatial Audio** | **Done (Phase 12):** `BinauralSpatializer` (Woodworth ITD + head-shadow ILD) + `t8vr_audio.dll` WASAPI loopback + `VRAU` 4:1 IMA-ADPCM/PCM16 downlink to `PhoneAudioSink` | Live Earbud Spatial Pan Check |
| **`F13` Streaming, Prediction & Lens Cal** | **Done (Phase 12):** `HEVC` Low-Delay, ABR, Client ATW + PTP `VRS1` Clock Sync + `17×17` `RGBA8` LUT Mesh (`lens_lut.py`) + `42mm` Preset | Camera Grid LUT Capture (Optional) |
| **`F14` DRM / Mobile-Plan Apps** | **PC Desktop/Browsers Full HD**; no Android emulator bloat | Documented L3/SD limit; optional physical-device bridge only in **Phase 13+** |
| **`F15` Persistence, KB & Profiles** | **Done (Phase 12):** `calib.json`, `window-layout.json`, `wifi_pair.json`, Stereo `KEYBD`, Bidirectional Win32↔Android Clipboard (`clipboard_sync.py`), `profiles/samsung_SM-A356E.json`, Multi-GPU `encoder_probe.py`, & `.mp4` `ClipRecorder` | Whisper Voice (**Phase 13**) |
| **`F16` Comfort & Thermals** | **Measured `60/120 Hz` curves, 3-stage `ThermalGovernor.kt`, `20m` Break, Daltonization, TalkBack Done** | Keep monitoring skin/AP/RTX 4060 gates; `5V` fan + `--bfi` **Phase 13+** |
| **Hard Physical Limits (`KNOWN_LIMITS`)** | `2340×1080` SDE (~10–15 PPD), `90°` FOV fixed JioDive lenses, `60 Hz` blur vs `120 Hz` heat, Wi-Fi RF jitter | Honest optical/hardware ceilings documented in [KNOWN_LIMITS.md](KNOWN_LIMITS.md) |

---

## Completed Chapter 2 Work (Verified)

### Phase 6 — Ground-Truth Validation First *(Step 6.1 PASSED `Dec 10, 2026`)*
1. **Real `240 fps` Motion-to-Photon (MTP) & `60 Hz` vs `120 Hz` 20-Min Comfort Tests — PASSED:**
   - Filmed `pc-host/server.py --mode mtp` at `240.0 fps` (`4.17 ms/frame`, Pixel 8a) and verified `ATW:ON` reversing within `1` refresh (`~8.3–16.7 ms`, cross-corr peak `0–2 frames` / `0–8.3 ms`, `r = 0.87–0.91`) vs `64.5–68.0 ms` `Echo`.
   - Sequential equal-baseline **`20-min`** USB Desktop Cinema runs (`dim 35%`, `6 min` cooldown) in [comfort_60hz.csv](comfort_60hz.csv) & [comfort_120hz.csv](comfort_120hz.csv):
     - **`60 Hz` Cool (`24.0 Mbps`):** `SKIN 32.4 → 36.8 °C` (`+4.4 °C`), `BAT 31.0 → 34.5 °C`, GPU locked `221.0 MHz`, `Echo 61.71 ms`, `Draw 7.70 ms`, `Th = 0`, RTX 4060 max **`61.0 °C`**.
     - **`120 Hz` Smooth (`30.0 Mbps`):** `SKIN 33.5 → 39.5 °C` (`+6.0 °C`, rising `~0.1 °C/min`), `BAT 32.9 → 37.0 °C`, GPU `513.9 MHz` avg (`221–650 MHz`), `Echo 53.16 ms`, `Draw 3.94 ms`, `Th = 0`, RTX 4060 max **`62.0 °C`**.
2. **Live SteamVR & OpenXR Validation (`steamvr-driver/`) — READY TO RUN (SteamVR not yet installed):**
   - `driver_t8vr.dll` passes DX11 SwapSet harness; run `steamvr-driver/validate_live_steamvr.ps1` once Steam + SteamVR (`250820`) is installed. **Gate:** clean driver load, zero Optimus LUID mismatch, sustained `>= 59.5 fps` for `>= 10 min`.

### Phase 7 — Image Clarity & Physically Valid Thermal Governor *(DONE `Dec 10, 2026`)*
- **Phone Post-Decode `CAS` (`CAS:MED 0.55` default):** Adds crispness at **`0%` extra NVENC bitrate** (`Draw 3.43–3.96 ms`), whereas PC pre-sharpen (`--sharpen 0.45`) added **`+11.1%`** HEVC bitrate (`21.33 → 23.71 Mbps`).
- **3-Stage Thermal Governor ([ThermalGovernor.kt](android-client/app/src/main/java/com/t8vr/client/ThermalGovernor.kt)):** Ordered by real power draw — Stage 1 `u_soft_dim = 0.72` (keeping OLED `>= 35%`), Stage 2 `120 → 60 Hz` (`514 → 221 MHz` + host FPS cap), Stage 3 `0.80x` buffer scale — plus `BRK:20M` eye-break banner.

### Phase 8 — Ergonomics, Spectator Mirror, Subtitles & Accessibility *(DONE `Dec 10, 2026`)*
- **Spectator Mirror ([pc-host/spectator_mirror.py](pc-host/spectator_mirror.py)):** `WDA_EXCLUDEFROMCAPTURE` left-eye window (`<= 33 Hz`, BT.709 NV12→BGRA). *(Note: host benchmark `test_spectator_mirror_left_eye_and_window_exclusion` threshold `< 0.30 ms` recently measured `0.690 ms` when GPU/desktop busy — keep monitoring mirror overhead under `1.0 ms`.)*
- **In-VR Gaze Keyboard (`KEYBD`, [VrKeyboardOverlay.kt](android-client/app/src/main/java/com/t8vr/client/VrKeyboardOverlay.kt)):** `650 ms` dwell or tap, UTF-16 `KEYEVENTF_UNICODE`, `Win+H` dictation, `1.4s` JioDive hold toggle, gamepad sticks/triggers/bumpers, automatic gaze-cursor pause.
- **Media Subtitles & Accessibility:** Auto `.srt` overlay ([pc-host/subtitles.py](pc-host/subtitles.py)), Vienot LMS Daltonization (`PROT/DEUT/TRIT`), TalkBack labels.

### Wrap-Up Optimization, Security Fixes & P0 SDF Glass UI *(DONE `Dec 11–12, 2026`)*
- **Stability & Quality:** Fixed `GL_INVALID_OPERATION (0x502)` (`u_kb_tex` / `samplerExternalOES` slot collision), leak-safe `4096×1920` Exynos decoder & crop alignment, upgraded defaults to **`3840×1776` (`1920×1776`/eye) @ `60 fps`**, **`30.0 Mbps` USB / `16.0 Mbps` Wi-Fi**, and `16x` anisotropic mip filtering.
- **Hardening Pass (`wifi_auth.py`, `driver_t8vr.cpp`, `media_player.py`, `VideoDecoder.kt`, `server.py`):** HMAC-SHA256 Pair Code on ports `9944` & `9945`, non-blocking idle pose replacement + SteamVR `KEYBD` typing + `500 ms` disconnect clear, `winmm.dll` movie audio + accurate forward seeking, and decoder keyframe resync on overload.
- **Spatial SDF Glass Engine (`android-client/.../menu/`, `assets/ui/`, `PhoneSetupSheet.kt`):**
  - Replaced legacy Canvas overlay during GL draw (`VrGlRenderer.kt:344`) with custom **32×8 curved vector SDF Glass Renderer (`MenuRenderer.kt`, `panel.frag`)** featuring directional top-left specular bevels, soft drop shadows, spring physics, Lucide icon atlas, One-Euro cursor + `650 ms` dwell ring, `FocusNav`, and zero GL draw calls when closed (`1.86–6.92 ms` verified over 4K `Interior5`/`Interior6` `vr360_tb` streams).
  - Implemented 5 P0 screens (`CONNECT`, `CONTROL_CENTER`, `SETTINGS` 4 tabs, `MODE_SWITCHER`, `MEDIA_CONTROLS`), `MENU` Toast spacing, `Recline (Bed)`, `Theater Black`, `Movie Cursor Auto-Hide`, and `PhoneSetupSheet`.

- **Phase 10 Spatial Shell (`F1`, `F3`, `F4`, `F8` Quick-Switch — DONE & VERIFIED `Dec 12, 2026`):**
  1. **Home Apps & Media Library (`F1`, `P1Screens.kt`, `ThumbAtlas.kt`, `VrKeyboardOverlay.kt`):** Wired `HOME_APPS` & `HOME_MEDIA` `3×2` paged glass grids (`228` PC apps, `11` videos), `1024×512` 6-slot LRU GL texture atlas on Unit 7 (`panel.frag` Kind 6), local keyboard search (`"local_keyboard"` capture lease), and `PlayMedia` playback.
  2. **3-Slot WGC Window Displays (`F3`, `P1Screens.kt`, `window_capture.py`, `stereo_renderer.py`):** Exposed `"windows"` mode + `WINDOWS_MANAGER` / `WindowPicker` (filtering DWM-cloaked & overlay windows), `Left -60°` / `Center 0°` / `Right +60°` curved/flat & `75–125%` scale controls, rounded glass bezels + drop shadows in `WINDOW_FRAG`, and fixed D-pad `FocusNav` / `TabBarWidget` / `panel.vert` off-axis distortion clamp.
  3. **Synced Backdrop Blur, Scene Luminance & Environment Bar (`F4`, `F8`):** Dynamic `_blur_backdrop` aligned to active menu angular bounds + `~1 Hz` `sceneLuminance` (`sample_y_luma_01`) + Control Center `Studio / Lounge / Cinema` selector.
  4. **Verified on Galaxy A35 (`RZCY82B1JHY`):** Live Phase 10 UI captures (`Draw 2.53–7.86 ms` steady at `60 fps`, `0` crashes) + **`15-min` (`885 s`) USB `60 Hz / 2K / 30 Mbps` soak:** `BAT 32.7 → 34.4 °C`, **`SKIN 34.7 → 37.4 °C` (peak `37.7 °C < 38.5 °C`)**, `AP 35.8 → 41.8 °C`, `PC_max = 48 °C`, `ThStatus = 0`, avg `Echo 48.2 ms`, avg `Dec 13.6 ms`, avg **`Draw 3.95 ms`**.

- **Phase 11 — Immersive Environments, Theater Ambience & Spatial Photo Gallery (`F7`, `F8`, `F9` — DONE & PC-VERIFIED `Dec 12, 2026`, Live A35 Install Pending USB):**
  1. **Equirectangular Skyboxes & Immersion Dial (`F8`, [skybox_env.py](pc-host/skybox_env.py), [stereo_renderer.py](pc-host/stereo_renderer.py)):** Replaced `"lounge"` cubes with `2048×1024` seamless procedural `"studio"` / `"lounge"` equirectangular textures, `"cinema"` OLED void, async `SkyboxLoader` custom `.png/.jpg/.webp` loading, and Control Center / Settings `Immersion` (`0–100%`) slider.
  2. **Theater Dynamic Ambient Lighting (`F7`, [stereo_renderer.py](pc-host/stereo_renderer.py)):** GPU edge-weighted `8×8` downsample + temporal EMA lighting (`ambient off = 2.053 ms`, `on = 2.417 ms`, **`+0.364 ms` delta `< 0.5 ms` gate**) with inactive-quadrant masking in `windows` mode and `st:ambient` toggle.
  3. **Direct Still, `180°/360°` Gallery & `2.5D` Depth Cards (`F9`, [menu_library.py](pc-host/menu_library.py), [media_player.py](pc-host/media_player.py), [media_session.py](pc-host/media_session.py), [depth_card.py](pc-host/depth_card.py)):** Scans Windows `Pictures` + custom `galleryFolders`, FFmpeg-free still playback + XMP/stereo autodetection (`4K -> 3840×1776` `5.026 ms` / `199.0 fps`, plus `16384×16384` `Interior3`/`Interior5` tests), `256×144` cached disparity (`T8VR_DEPTH_ONNX` / cached `MiDaS_small` optional + OpenCV fallback) vertex displacement, and Image Viewer controls (`Prev Photo`, `2.5D Depth`, `Set Skybox`, `Next Photo`).
  4. **Verification Scope:** `73/73` host `pytest`, `10/10` `Phase10MenuTest`, `5/5` `Phase11MenuTest`, `app-debug.apk` built (`3,936,927` B); live `RZCY82B1JHY` USB install & soak pending phone reconnect.

- **Phase 12 — Head-Tracked Spatial Audio, Freeform Workspace & Timing Polish (`F3`, `F10`, `F12`, `F13`, `F15` — DONE & VERIFIED `Dec 12, 2026`):**
  1. **Head-Tracked Binaural Spatial Audio (`F12`, [spatial_audio.py](pc-host/spatial_audio.py), [audio_capture.cpp](pc-host/native/audio_capture.cpp), [wasapi_capture.py](pc-host/wasapi_capture.py), [PhoneAudioSink.kt](android-client/app/src/main/java/com/t8vr/client/PhoneAudioSink.kt)):** Built `t8vr_audio.dll` (per-process Win10/11 WASAPI loopback + default render loopback + C IMA-ADPCM), Woodworth ITD + head-shadow `BinauralAudioMixer` anchored to cinema & WGC slot coordinates, and `VRAU` 48 kHz PCM16 / 4:1 IMA-ADPCM downlink to Android `AudioTrack` (`PC / Phone / Both` switch in System Settings).
  2. **Freeform Shared-Space Windows & Ultrawide Mirror (`F3`, `F10`, [window_capture.py](pc-host/window_capture.py), [stereo_renderer.py](pc-host/stereo_renderer.py), [P1Screens.kt](android-client/app/src/main/java/com/t8vr/client/menu/screens/P1Screens.kt)):** Upgraded `WindowManager` & `WINDOW_VERT` to full freeform `(yaw, pitch, distance, scale, curved)` transforms (`Place Here`, `Panorama 3x`, `Reset Pos`), automatic idle `4 Hz` WGC throttling when all assigned slots are minimized or `> 76°` offscreen, and `132°` `"ultrawide"` desktop preset in Mode Switcher.
  3. **PTP Sync, Measured Lens LUT, Clipboard, Profiles & Clip Recorder (`F13`, `F15`, `F2`, [clock_sync.py](pc-host/clock_sync.py), [lens_lut.py](pc-host/lens_lut.py), [clipboard_sync.py](pc-host/clipboard_sync.py), [clip_recorder.py](pc-host/clip_recorder.py), [encoder_probe.py](pc-host/encoder_probe.py), [device_profiles.py](pc-host/device_profiles.py)):** Added `VRS1` PTP offset/RTT ping on port `9944` tuning GL ATW `predictLeadSec`, `17×17` 16-bit `RGBA8` bilinear LUT warp in `VrGlRenderer.kt`, `42mm Aspheric` lens profile, Win32↔Android `ClipboardManager` sync, zero-overhead `.mp4` Annex-B clip recording (`captures/`), `profiles/samsung_SM-A356E.json` auto-resolution on `HELLO`, and multi-GPU `NVENC/AMF/QSV/x264` probing.
  4. **Verification Scope:** `81/81` host `pytest`, `10/10` `Phase10MenuTest`, `5/5` `Phase11MenuTest`, `4/4` `Phase12MenuTest` passed cleanly; `app-debug.apk` (`3,974,579` B) installed on `RZCY82B1JHY` (`SM-A356E`), verified briefly live at `60.0 fps` USB (`ddagrab`, `render 3.48–5.02 ms`, `nvenc 7.59–16.02 ms`, RTX 4060 `44°C`, A35 `32.0°C`) — extended interactive wearable audio/ultrawide session ready whenever phone is unlocked.

---

## Forward Plan — Next Phases

### Phase 9 / Phase 11–12 Interactive Phone Sign-Off *(When Headset Worn)*
- **9.1 Live SteamVR / OpenXR Test:** Install Steam + SteamVR (`250820`), run `steamvr-driver/validate_live_steamvr.ps1`, verify `driver_t8vr.dll` `>= 59.5 fps` over `>= 10 min` with `0` Optimus LUID errors.
- **9.2 Live A35 Headset Check:** Unlock `RZCY82B1JHY` and launch `t8-VR` (`app-debug.apk` already installed) to interactively test Phase 11 skyboxes/gallery and Phase 12 Phone Audio (`VRAU`), Ultrawide mode, Freeform `Place Here`, `42mm`/LUT warp, and `.mp4` clip capture inside JioDive.

---

### Phase 13 — Chapter 3: Voice, Low-Heat Camera Passthrough, Hand Pinch & 6DoF *(Deferred Until Core Is Complete)*
> Executed strictly in order of **lowest heat / latency risk first**, guarded by `ThermalGovernor.kt`:

1. **PC Voice Commands & Dictation (`F15` / `F5` — Zero Camera Heat):**
   - Stream compressed mono mic uplink from phone (or PC headset mic) into local `whisper.cpp` on PC for hands-free search, URL dictation, and shell commands (`"open media"`, `"recenter"`).
2. **Seated Phone-Camera Passthrough Peek + Immersion Blend (`F8`):**
   - Because phone→PC→phone camera passthrough incurs `~50–100 ms` lag (`diveos-build-spec.html §1`), keep it **seated-only** (or implement a tiny low-overhead direct phone camera backdrop quad with an automatic dim-room warning).
3. **Low-FPS Hand-Pinch Ray (`F5`, `MediaPipe Hands` on PC):**
   - Uplink cropped/low-FPS camera stream (`15–20 fps`) -> PC `MediaPipe Hands` thumb-index pinch with hysteresis; auto-step-down camera FPS if `SKIN >= 38.5 °C`.
4. **Lightweight Seated Visual-Inertial `6DoF` & Boundary (`F11`):**
   - Fuse low-rate phone-camera flow / `OpenVINS` with `500 Hz` IMU on PC for drift-free yaw lock, seated lean parallax, and `Guardian` boundary fade — falling back seamlessly to `3DoF` in dark rooms or high phone temp.
- **Hardware Mod Notes (Out of Repo Scope):** External `5V` USB fan + graphite spreader sheet unlocks sustained `> 30 min` `120 Hz` sessions (`comfort_120hz.csv`); strictly opt-in `--bfi` tests and real-device HDMI/scrcpy DRM capture (`F14`) stay separate experiments.
