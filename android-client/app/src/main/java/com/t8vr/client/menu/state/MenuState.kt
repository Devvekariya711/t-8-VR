package com.t8vr.client.menu.state

/** Screen navigation stack and synchronized phone + PC state driving P0/P1 angular panels. */
enum class ScreenId {
    CONNECT,
    CONTROL_CENTER,
    SETTINGS,
    MODE_SWITCHER,
    MEDIA_CONTROLS,
    HOME_APPS,
    HOME_MEDIA,
    WINDOWS_MANAGER,
}

enum class SettingsTab(val title: String) {
    DISPLAY("Display"),
    LENS("Lens"),
    COMFORT("Comfort"),
    SYSTEM("System"),
    SENSORS("Sensors"),
}

enum class ConnectionPhase {
    CONNECTING,
    CONNECTED,
    LOST,
    RECONNECTING,
    RECOVERED,
}

enum class ToastSeverity(val durationSec: Float) {
    INFO(2.5f),
    WARN(5.0f),
    CRITICAL(99999f),
}

data class PendingDialog(
    val id: String,
    val title: String,
    val body: String,
    val confirmLabel: String = "Reset",
    val cancelLabel: String = "Cancel",
    val destructive: Boolean = true,
)

data class CatalogItem(
    val id: String,
    val title: String,
    val icon: String = "",
    val format: String = "",
    val kind: String = "",
)

data class WindowSlotState(
    val slot: Int,
    val id: String = "",
    val title: String = "",
    val scale: Float = 1.0f,
    val curved: Boolean = true,
    val yaw: Float = 0f,
    val pitch: Float = 0f,
    val distance: Float = 2.2f,
)

fun defaultWindowSlots(): List<WindowSlotState> = listOf(
    WindowSlotState(0),
    WindowSlotState(1),
    WindowSlotState(2),
)

data class MenuSnapshot(
    val linkOk: Boolean = false,
    val connPhase: ConnectionPhase = ConnectionPhase.CONNECTING,
    val linkReason: String = "",
    val wifiMode: Boolean = false,
    val batteryPct: Int = 100,
    val batTempC: Float = 32.0f,
    val echoMs: Float = 0f,
    val fps: Float = 60f,
    val brightness: Float = 0.35f,
    val use60Hz: Boolean = true,
    val ipdMm: Float = 71.5f,
    val zoom: Float = 0.87f,
    val k1: Float = 0.55f,
    val k2: Float = -0.04f,
    val caOffset: Float = 0.012f,
    val casStrength: Float = 0.55f,
    val colorBlindMode: Int = 0,
    val govEnabled: Boolean = true,
    val breakIntervalMin: Int = 20,
    val theaterMode: Boolean = false,
    val autoHideCursor: Boolean = true,
    val reclineMode: Boolean = false,
    val dwellEnabled: Boolean = true,
    val solidGlass: Boolean = false,
    val reduceMotion: Boolean = false,
    val soundsEnabled: Boolean = true,
    val hapticsEnabled: Boolean = true,
    val pcMode: String = "desktop",
    val pendingMode: String? = null,
    val pcPlaying: Boolean = false,
    val pcPosSec: Float = 0f,
    val pcDurSec: Float = 0f,
    val pcFormat: String = "flat",
    val pcArcDeg: Float = 90f,
    val pcSubsEnabled: Boolean = false,
    val pcGazeEnabled: Boolean = true,
    val pcMirrorEnabled: Boolean = false,
    val pcMbps: Float = 30f,
    val pcJitterMs: Float = 0f,
    val pcEnvironment: String = "studio",
    val pcImmersion: Float = 0f,
    val pcAmbientLight: Boolean = true,
    val pcHasCustomSkybox: Boolean = false,
    val pcMediaKind: String = "none",
    val pcDepthCard: Boolean = false,
    val pcMediaId: String = "",
    val mediaFilter: String = "all",
    val windowCaptureAvailable: Boolean = false,
    val windowSlots: List<WindowSlotState> = defaultWindowSlots(),
    val selectedWindowSlot: Int = 1,
    val windowPickerOpen: Boolean = false,
    val pcAppsCatalog: List<CatalogItem> = emptyList(),
    val pcMediaCatalog: List<CatalogItem> = emptyList(),
    val pcWindowsCatalog: List<CatalogItem> = emptyList(),
    val activeCatalogKind: String = "",
    val catalogQuery: String = "",
    val catalogOffset: Int = 0,
    val catalogTotal: Int = 0,
    val catalogLoading: Boolean = false,
    val catalogError: String = "",
    val spatialAudio: Boolean = true,
    val audioOutput: String = "pc",
    val recording: Boolean = false,
    val recordSec: Float = 0f,
    val lensPreset: String = "jiodive_stock",
    val lutEnabled: Boolean = false,
    val clockRttMs: Float = 0f,
    val versionName: String = "0.1.0",
    val voiceMode: String = "off",
    val voiceBackend: String = "unavailable",
    val lastVoiceText: String = "",
    val voiceSeq: Int = 0,
    val voiceUiAction: String = "",
    val voiceSearchQuery: String = "",
    val peek: Boolean = false,
    val camMix: Float = 0f,
    val camBackdrop: Boolean = false,
    val handPinch: Boolean = false,
    val cam6dof: Boolean = false,
    val cam6dofTracking: Boolean = false,
    val cam6dofFallback: String = "",
    val camFps: Int = 0,
    val skinTempC: Float = Float.NaN,
    val dimRoom: Boolean = false,
)

sealed class MenuEvent {
    data object Close : MenuEvent()
    data object Recenter : MenuEvent()
    data class OpenScreen(val screen: ScreenId) : MenuEvent()
    data class OpenSettingsTab(val tab: SettingsTab) : MenuEvent()
    data class SelectSettingsTab(val tab: SettingsTab) : MenuEvent()
    data object Back : MenuEvent()
    data object OpenKeyboard : MenuEvent()
    data object OpenPhoneSetup : MenuEvent()
    data object ToggleRefresh : MenuEvent()
    data object ToggleLink : MenuEvent()
    data object RetryConnect : MenuEvent()
    data class SetBrightness(val value: Float) : MenuEvent()
    data class AdjustIpd(val delta: Float) : MenuEvent()
    data class AdjustZoom(val delta: Float) : MenuEvent()
    data class AdjustK1(val delta: Float) : MenuEvent()
    data class AdjustK2(val delta: Float) : MenuEvent()
    data class AdjustCa(val delta: Float) : MenuEvent()
    data object CycleCas : MenuEvent()
    data object CycleColorBlind : MenuEvent()
    data object ToggleGov : MenuEvent()
    data object CycleBreakInterval : MenuEvent()
    data object ToggleTheater : MenuEvent()
    data object ToggleAutoHideCursor : MenuEvent()
    data object ToggleRecline : MenuEvent()
    data object ToggleDwell : MenuEvent()
    data object ToggleReduceMotion : MenuEvent()
    data object ToggleSolidGlass : MenuEvent()
    data object ToggleSounds : MenuEvent()
    data object ToggleHaptics : MenuEvent()
    data object AskResetFit : MenuEvent()
    data object ConfirmResetFit : MenuEvent()
    data class SetMode(val mode: String) : MenuEvent()
    data object TogglePlayPause : MenuEvent()
    data class SeekMedia(val deltaSec: Float) : MenuEvent()
    data object CycleFormat : MenuEvent()
    data object ToggleSubtitles : MenuEvent()
    data class AdjustArc(val deltaDeg: Float) : MenuEvent()
    data object ToggleGazeMouse : MenuEvent()
    data class OpenSearchKeyboard(val kind: String) : MenuEvent()
    data class ClearSearch(val kind: String) : MenuEvent()
    data class RefreshCatalog(val kind: String) : MenuEvent()
    data class CatalogPage(val kind: String, val delta: Int) : MenuEvent()
    data class LaunchApp(val id: String, val title: String = "") : MenuEvent()
    data class PlayMedia(val id: String, val title: String = "") : MenuEvent()
    data class SelectWindowSlot(val slot: Int) : MenuEvent()
    data object OpenWindowPicker : MenuEvent()
    data object CloseWindowPicker : MenuEvent()
    data class AssignWindow(val slot: Int, val id: String) : MenuEvent()
    data class WindowOp(val slot: Int, val op: String, val value: Any? = null) : MenuEvent()
    data class SetEnvironment(val environment: String) : MenuEvent()
    data class SetImmersion(val value: Float) : MenuEvent()
    data object ToggleAmbientLight : MenuEvent()
    data class SetCustomSkybox(val mediaId: String) : MenuEvent()
    data object SetActiveAsSkybox : MenuEvent()
    data class StepMedia(val delta: Int) : MenuEvent()
    data object ToggleDepthCard : MenuEvent()
    data class OpenMediaGallery(val filter: String = "image") : MenuEvent()
    data object ToggleSpatialAudio : MenuEvent()
    data object CycleAudioOutput : MenuEvent()
    data object ToggleRecord : MenuEvent()
    data object CycleLensPreset : MenuEvent()
    data object ToggleLut : MenuEvent()
    data object ToggleUltrawide : MenuEvent()
    data class SyncClipboard(val toPc: Boolean = true) : MenuEvent()
    data class SetVoiceMode(val mode: String) : MenuEvent()
    data object ToggleQuickVoice : MenuEvent()
    data class SetPeek(val enabled: Boolean) : MenuEvent()
    data class SetCamMix(val value: Float) : MenuEvent()
    data class SetCamBackdrop(val enabled: Boolean) : MenuEvent()
    data class SetHandPinch(val enabled: Boolean) : MenuEvent()
    data class SetCam6Dof(val enabled: Boolean) : MenuEvent()
    data object Recenter6Dof : MenuEvent()
    data object DismissToast : MenuEvent()
    data object DismissDialog : MenuEvent()
}

class MenuStateStore {
    var open: Boolean = false
        private set
    var screen: ScreenId = ScreenId.CONTROL_CENTER
        private set
    var settingsTab: SettingsTab = SettingsTab.DISPLAY
        private set
    private val backStack = ArrayList<ScreenId>()
    private var preserveBackStackOnReopen = false
    var dialog: PendingDialog? = null
        private set
    var snapshot: MenuSnapshot = MenuSnapshot()

    fun backStackDepth(): Int = backStack.size

    fun openScreen(target: ScreenId) {
        if (!open) {
            if (!preserveBackStackOnReopen || screen != target) {
                backStack.clear()
            }
            preserveBackStackOnReopen = false
        } else if (screen != target && screen != ScreenId.CONNECT) {
            backStack.add(screen)
        }
        screen = target
        open = true
        dialog = null
    }

    fun showConnectionPanel() {
        dialog = null
        screen = ScreenId.CONNECT
    }

    fun switchTab(tab: SettingsTab) {
        settingsTab = tab
    }

    fun showDialog(pending: PendingDialog) {
        dialog = pending
    }

    fun dismissDialog() {
        dialog = null
    }

    /** Pops back stack, or closes the menu cleanly if at root. */
    fun navigateBack(): Boolean {
        if (dialog != null) {
            dialog = null
            return true
        }
        val prev = backStack.removeLastOrNull()
        if (prev != null) {
            screen = prev
            return true
        }
        open = false
        return false
    }

    fun close(preserveBackStack: Boolean = false) {
        open = false
        dialog = null
        if (!preserveBackStack) {
            backStack.clear()
            preserveBackStackOnReopen = false
        } else {
            preserveBackStackOnReopen = true
        }
    }
}
