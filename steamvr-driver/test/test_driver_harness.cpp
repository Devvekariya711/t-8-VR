#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>

#include <atomic>
#include <cassert>
#include <chrono>
#include <cstring>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "openvr_driver.h"
#include "t8vr_ipc.h"

#pragma comment(lib, "d3d11.lib")
#pragma comment(lib, "dxgi.lib")

using Microsoft::WRL::ComPtr;

namespace {

class MockSettings : public vr::IVRSettings {
public:
    const char* GetSettingsErrorNameFromEnum(vr::EVRSettingsError) override { return "None"; }
    void SetBool(const char*, const char*, bool, vr::EVRSettingsError* e) override { if (e) *e = vr::VRSettingsError_None; }
    void SetInt32(const char*, const char*, int32_t, vr::EVRSettingsError* e) override { if (e) *e = vr::VRSettingsError_None; }
    void SetFloat(const char*, const char*, float, vr::EVRSettingsError* e) override { if (e) *e = vr::VRSettingsError_None; }
    void SetString(const char*, const char*, const char*, vr::EVRSettingsError* e) override { if (e) *e = vr::VRSettingsError_None; }
    bool GetBool(const char*, const char* key, vr::EVRSettingsError* e) override {
        if (e) *e = vr::VRSettingsError_None;
        return key && std::strcmp(key, "enableController") == 0;
    }
    int32_t GetInt32(const char*, const char* key, vr::EVRSettingsError* e) override {
        if (e) *e = vr::VRSettingsError_None;
        if (key && std::strcmp(key, "renderWidth") == 0) return 2340;
        if (key && std::strcmp(key, "renderHeight") == 0) return 1080;
        return 0;
    }
    float GetFloat(const char*, const char* key, vr::EVRSettingsError* e) override {
        if (e) *e = vr::VRSettingsError_None;
        if (key && std::strcmp(key, "displayFrequency") == 0) return 60.0f;
        if (key && std::strcmp(key, "fovDeg") == 0) return 96.0f;
        if (key && std::strcmp(key, "ipdMeters") == 0) return 0.064f;
        return 0.0f;
    }
    void GetString(const char*, const char*, char* v, uint32_t len, vr::EVRSettingsError* e) override {
        if (v && len) v[0] = '\0';
        if (e) *e = vr::VRSettingsError_UnsetSettingHasNoDefault;
    }
    void RemoveSection(const char*, vr::EVRSettingsError*) override {}
    void RemoveKeyInSection(const char*, const char*, vr::EVRSettingsError*) override {}
};

class MockProperties : public vr::IVRProperties {
public:
    uint64_t hmdAdapterLuid = 0ULL;

    vr::ETrackedPropertyError ReadPropertyBatch(vr::PropertyContainerHandle_t, vr::PropertyRead_t*, uint32_t) override {
        return vr::TrackedProp_Success;
    }
    vr::ETrackedPropertyError WritePropertyBatch(vr::PropertyContainerHandle_t container, vr::PropertyWrite_t* batch, uint32_t count) override {
        if (container == 100ULL && batch) {
            for (uint32_t i = 0; i < count; ++i) {
                if (batch[i].prop == vr::Prop_GraphicsAdapterLuid_Uint64 &&
                    batch[i].pvBuffer && batch[i].unBufferSize >= sizeof(uint64_t)) {
                    std::memcpy(&hmdAdapterLuid, batch[i].pvBuffer, sizeof(uint64_t));
                }
            }
        }
        return vr::TrackedProp_Success;
    }
    const char* GetPropErrorNameFromEnum(vr::ETrackedPropertyError) override { return "Success"; }
    vr::PropertyContainerHandle_t TrackedDeviceToPropertyContainer(vr::TrackedDeviceIndex_t dev) override {
        return 100ULL + dev;
    }
};

class MockDriverInput : public vr::IVRDriverInput {
public:
    std::mutex mu;
    std::unordered_map<vr::VRInputComponentHandle_t, std::string> names;
    std::unordered_map<std::string, bool> boolStates;
    std::unordered_map<std::string, float> scalarStates;

    vr::EVRInputError CreateBooleanComponent(vr::PropertyContainerHandle_t c, const char* path, vr::VRInputComponentHandle_t* h) override {
        std::lock_guard<std::mutex> lk(mu);
        uint64_t id = ++nextHandle_;
        if (path) names[id] = std::to_string(c) + ":" + path;
        if (h) *h = id;
        return vr::VRInputError_None;
    }
    vr::EVRInputError UpdateBooleanComponent(vr::VRInputComponentHandle_t h, bool val, double) override {
        std::lock_guard<std::mutex> lk(mu);
        auto it = names.find(h);
        if (it != names.end()) boolStates[it->second] = val;
        return vr::VRInputError_None;
    }
    vr::EVRInputError CreateScalarComponent(vr::PropertyContainerHandle_t c, const char* path, vr::VRInputComponentHandle_t* h, vr::EVRScalarType, vr::EVRScalarUnits) override {
        std::lock_guard<std::mutex> lk(mu);
        uint64_t id = ++nextHandle_;
        if (path) names[id] = std::to_string(c) + ":" + path;
        if (h) *h = id;
        return vr::VRInputError_None;
    }
    vr::EVRInputError UpdateScalarComponent(vr::VRInputComponentHandle_t h, float val, double) override {
        std::lock_guard<std::mutex> lk(mu);
        auto it = names.find(h);
        if (it != names.end()) scalarStates[it->second] = val;
        return vr::VRInputError_None;
    }
    vr::EVRInputError CreateHapticComponent(vr::PropertyContainerHandle_t, const char*, vr::VRInputComponentHandle_t* h) override {
        if (h) *h = ++nextHandle_;
        return vr::VRInputError_None;
    }
    vr::EVRInputError CreateSkeletonComponent(vr::PropertyContainerHandle_t, const char*, const char*, const char*, vr::EVRSkeletalTrackingLevel, const vr::VRBoneTransform_t*, uint32_t, vr::VRInputComponentHandle_t* h) override {
        if (h) *h = ++nextHandle_;
        return vr::VRInputError_None;
    }
    vr::EVRInputError UpdateSkeletonComponent(vr::VRInputComponentHandle_t, vr::EVRSkeletalMotionRange, const vr::VRBoneTransform_t*, uint32_t) override {
        return vr::VRInputError_None;
    }
    vr::EVRInputError CreatePoseComponent(vr::PropertyContainerHandle_t, const char*, vr::VRInputComponentHandle_t* h) override {
        if (h) *h = ++nextHandle_;
        return vr::VRInputError_None;
    }
    vr::EVRInputError UpdatePoseComponent(vr::VRInputComponentHandle_t, const vr::HmdMatrix34_t*, double) override {
        return vr::VRInputError_None;
    }
    vr::EVRInputError CreateEyeTrackingComponent(vr::PropertyContainerHandle_t, const char*, vr::VRInputComponentHandle_t* h) override {
        if (h) *h = ++nextHandle_;
        return vr::VRInputError_None;
    }
    vr::EVRInputError UpdateEyeTrackingComponent(vr::VRInputComponentHandle_t, const vr::VREyeTrackingData_t*, double) override {
        return vr::VRInputError_None;
    }
private:
    uint64_t nextHandle_ = 1000;
};

class MockDriverLog : public vr::IVRDriverLog {
public:
    void Log(const char* msg) override { if (msg) std::cout << "[driver] " << msg; }
};

class MockDriverManager : public vr::IVRDriverManager {
public:
    uint32_t GetDriverCount() const override { return 1; }
    uint32_t GetDriverName(vr::DriverId_t, char*, uint32_t) override { return 0; }
    vr::DriverHandle_t GetDriverHandle(const char*) override { return 1; }
    bool IsEnabled(vr::DriverId_t) const override { return true; }
};

class MockResources : public vr::IVRResources {
public:
    uint32_t LoadSharedResource(const char*, char*, uint32_t) override { return 0; }
    uint32_t GetResourceFullPath(const char*, const char*, char*, uint32_t) override { return 0; }
};

class MockServerHost : public vr::IVRServerDriverHost {
public:
    vr::ITrackedDeviceServerDriver* hmd = nullptr;
    vr::ITrackedDeviceServerDriver* ctrl = nullptr;
    std::atomic<uint32_t> hmdPoses{0};
    std::atomic<uint32_t> ctrlPoses{0};
    std::atomic<uint32_t> vsyncs{0};
    std::mutex poseMu;
    vr::DriverPose_t lastHmdPose{};
    vr::DriverPose_t lastCtrlPose{};

    bool TrackedDeviceAdded(const char*, vr::ETrackedDeviceClass cls, vr::ITrackedDeviceServerDriver* drv) override {
        if (cls == vr::TrackedDeviceClass_HMD) {
            hmd = drv;
            drv->Activate(0);
            return true;
        }
        if (cls == vr::TrackedDeviceClass_Controller) {
            ctrl = drv;
            drv->Activate(1);
            return true;
        }
        return false;
    }
    void TrackedDevicePoseUpdated(uint32_t id, const vr::DriverPose_t& pose, uint32_t) override {
        std::lock_guard<std::mutex> lk(poseMu);
        if (id == 0) {
            lastHmdPose = pose;
            hmdPoses.fetch_add(1);
        } else if (id == 1) {
            lastCtrlPose = pose;
            ctrlPoses.fetch_add(1);
        }
    }
    void VsyncEvent(double) override { vsyncs.fetch_add(1); }
    void VendorSpecificEvent(uint32_t, vr::EVREventType, const vr::VREvent_Data_t&, double) override {}
    bool IsExiting() override { return false; }
    bool PollNextEvent(vr::VREvent_t*, uint32_t) override { return false; }
    void GetRawTrackedDevicePoses(float, vr::TrackedDevicePose_t*, uint32_t) override {}
    void RequestRestart(const char*, const char*, const char*, const char*) override {}
    uint32_t GetFrameTimings(vr::Compositor_FrameTiming*, uint32_t) override { return 0; }
    void SetDisplayEyeToHead(uint32_t, const vr::HmdMatrix34_t&, const vr::HmdMatrix34_t&) override {}
    void SetDisplayProjectionRaw(uint32_t, const vr::HmdRect2_t&, const vr::HmdRect2_t&) override {}
    void SetRecommendedRenderTargetSize(uint32_t, uint32_t, uint32_t) override {}
};

class MockDriverContext : public vr::IVRDriverContext {
public:
    MockSettings settings;
    MockProperties props;
    MockDriverInput input;
    MockDriverLog log;
    MockDriverManager mgr;
    MockResources res;
    MockServerHost host;

    void* GetGenericInterface(const char* ver, vr::EVRInitError* err) override {
        if (err) *err = vr::VRInitError_None;
        if (!ver) return nullptr;
        if (std::strcmp(ver, vr::IVRSettings_Version) == 0) return &settings;
        if (std::strcmp(ver, vr::IVRProperties_Version) == 0) return &props;
        if (std::strcmp(ver, vr::IVRDriverInput_Version) == 0) return &input;
        if (std::strcmp(ver, vr::IVRDriverLog_Version) == 0) return &log;
        if (std::strcmp(ver, vr::IVRDriverManager_Version) == 0) return &mgr;
        if (std::strcmp(ver, vr::IVRResources_Version) == 0) return &res;
        if (std::strcmp(ver, vr::IVRServerDriverHost_Version) == 0) return &host;
        if (err) *err = vr::VRInitError_Init_InterfaceNotFound;
        return nullptr;
    }
    vr::DriverHandle_t GetDriverHandle() override { return 1; }
};

using HmdDriverFactoryFn = void* (*)(const char*, int*);

}  // namespace

int main() {
    const wchar_t* dllPath = L"t8vr\\bin\\win64\\driver_t8vr.dll";
    HMODULE mod = LoadLibraryW(dllPath);
    if (!mod) {
        std::cerr << "Failed to load driver_t8vr.dll (err=" << GetLastError() << ")\n";
        return 1;
    }
    auto factory = reinterpret_cast<HmdDriverFactoryFn>(GetProcAddress(mod, "HmdDriverFactory"));
    assert(factory != nullptr);

    int rc = 0;
    auto* provider = static_cast<vr::IServerTrackedDeviceProvider*>(
        factory(vr::IServerTrackedDeviceProvider_Version, &rc));
    assert(provider != nullptr && rc == vr::VRInitError_None);

    MockDriverContext ctx;
    assert(provider->Init(&ctx) == vr::VRInitError_None);
    assert(ctx.host.hmd != nullptr);
    assert(ctx.host.ctrl != nullptr);

    auto* disp = static_cast<vr::IVRDisplayComponent*>(
        ctx.host.hmd->GetComponent(vr::IVRDisplayComponent_Version));
    auto* direct = static_cast<vr::IVRDriverDirectModeComponent*>(
        ctx.host.hmd->GetComponent(vr::IVRDriverDirectModeComponent_Version));
    assert(disp != nullptr && direct != nullptr);

    uint32_t eyeW = 0, eyeH = 0;
    disp->GetRecommendedRenderTargetSize(&eyeW, &eyeH);
    assert(eyeW == 1170u && eyeH == 1080u);

    // Match SteamVR compositor behavior: create D3D11 device on the GPU LUID reported by HMD properties
    assert(ctx.props.hmdAdapterLuid != 0ULL);
    ComPtr<IDXGIFactory1> dxgiFactory;
    ComPtr<IDXGIAdapter1> matchedAdapter;
    assert(SUCCEEDED(CreateDXGIFactory1(IID_PPV_ARGS(&dxgiFactory))));
    for (UINT i = 0;; ++i) {
        ComPtr<IDXGIAdapter1> cand;
        if (dxgiFactory->EnumAdapters1(i, &cand) == DXGI_ERROR_NOT_FOUND) break;
        DXGI_ADAPTER_DESC1 desc1{};
        if (SUCCEEDED(cand->GetDesc1(&desc1))) {
            uint64_t candLuid = 0ULL;
            std::memcpy(&candLuid, &desc1.AdapterLuid, sizeof(candLuid));
            if (candLuid == ctx.props.hmdAdapterLuid) {
                matchedAdapter = cand;
                break;
            }
        }
    }
    assert(matchedAdapter != nullptr);

    ComPtr<ID3D11Device> appDev;
    ComPtr<ID3D11DeviceContext> appCtx;
    D3D_FEATURE_LEVEL fl = D3D_FEATURE_LEVEL_11_0;
    HRESULT hr = D3D11CreateDevice(
        matchedAdapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
        &fl, 1, D3D11_SDK_VERSION, &appDev, nullptr, &appCtx);
    assert(SUCCEEDED(hr));

    vr::IVRDriverDirectModeComponent::SwapTextureSetDesc_t desc{eyeW, eyeH, DXGI_FORMAT_B8G8R8A8_UNORM, 1};
    vr::IVRDriverDirectModeComponent::SwapTextureSet_t setL{}, setR{};
    direct->CreateSwapTextureSet(1234, &desc, &setL);
    direct->CreateSwapTextureSet(1234, &desc, &setR);
    assert(setL.rSharedTextureHandles[0] != 0 && setR.rSharedTextureHandles[0] != 0);

    ComPtr<ID3D11Texture2D> appTexL, appTexR;
    ComPtr<IDXGIKeyedMutex> kmL, kmR;
    assert(SUCCEEDED(appDev->OpenSharedResource(reinterpret_cast<HANDLE>(setL.rSharedTextureHandles[0]), IID_PPV_ARGS(&appTexL))));
    assert(SUCCEEDED(appDev->OpenSharedResource(reinterpret_cast<HANDLE>(setR.rSharedTextureHandles[0]), IID_PPV_ARGS(&appTexR))));
    assert(SUCCEEDED(appTexL.As(&kmL)) && SUCCEEDED(appTexR.As(&kmR)));

    // Paint distinct solid colors into Left (Cyan BGRA) and Right (Amber BGRA) textures
    std::vector<uint32_t> pxL(eyeW * eyeH, 0xFF00E0FFu);  // A=FF, R=00, G=E0, B=FF
    std::vector<uint32_t> pxR(eyeW * eyeH, 0xFFFF8820u);  // A=FF, R=FF, G=88, B=20
    assert(SUCCEEDED(kmL->AcquireSync(0, 100)));
    appCtx->UpdateSubresource(appTexL.Get(), 0, nullptr, pxL.data(), eyeW * 4, 0);
    kmL->ReleaseSync(0);
    assert(SUCCEEDED(kmR->AcquireSync(0, 100)));
    appCtx->UpdateSubresource(appTexR.Get(), 0, nullptr, pxR.data(), eyeW * 4, 0);
    kmR->ReleaseSync(0);
    appCtx->Flush();

    vr::IVRDriverDirectModeComponent::SubmitLayerPerEye_t layers[2]{};
    layers[0].hTexture = setL.rSharedTextureHandles[0];
    layers[0].bounds = {0.0f, 0.0f, 1.0f, 1.0f};
    layers[1].hTexture = setR.rSharedTextureHandles[0];
    layers[1].bounds = {0.0f, 0.0f, 1.0f, 1.0f};
    direct->SubmitLayer(layers);
    direct->Present(0);

    // Write rotated pose to shared memory and confirm pose & controller RunFrame update
    HANDLE hPose = OpenFileMappingA(FILE_MAP_ALL_ACCESS, FALSE, T8VR_POSE_SHM_NAME);
    assert(hPose != nullptr);
    auto* pShm = static_cast<T8VRSteamVRPoseShm*>(MapViewOfFile(hPose, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(T8VRSteamVRPoseShm)));
    assert(pShm != nullptr);
    pShm->qw = 0.7071f;
    pShm->qx = 0.0f;
    pShm->qy = 0.7071f;
    pShm->qz = 0.0f;
    pShm->buttons = T8VR_SV_BTN_TRIGGER | T8VR_SV_BTN_SYSTEM;
    pShm->seq += 1u;
    provider->RunFrame();
    std::this_thread::sleep_for(std::chrono::milliseconds(40));

    {
        std::lock_guard<std::mutex> lk(ctx.host.poseMu);
        assert(ctx.host.lastHmdPose.poseIsValid == true);
        assert(ctx.host.lastCtrlPose.poseIsValid == true);
        assert(ctx.host.lastCtrlPose.deviceIsConnected == true);
    }
    {
        std::lock_guard<std::mutex> lk(ctx.input.mu);
        assert(ctx.input.boolStates["101:/input/trigger/click"] == true);
        assert(ctx.input.scalarStates["101:/input/trigger/value"] > 0.5f);
        assert(ctx.input.boolStates["100:/input/system/click"] == true);
        assert(ctx.input.boolStates["100:/proximity"] == true);
    }

    // Verify stale pose (>500ms without seq updates) marks tracking unavailable & releases buttons
    std::this_thread::sleep_for(std::chrono::milliseconds(560));
    provider->RunFrame();
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    {
        std::lock_guard<std::mutex> lk(ctx.host.poseMu);
        assert(ctx.host.lastHmdPose.poseIsValid == false);
        assert(ctx.host.lastHmdPose.result == vr::TrackingResult_Calibrating_OutOfRange);
        assert(ctx.host.lastCtrlPose.poseIsValid == false);
        assert(ctx.host.lastCtrlPose.deviceIsConnected == false);
    }
    assert(ctx.host.hmd->GetPose().poseIsValid == false);
    assert(ctx.host.ctrl->GetPose().poseIsValid == false);
    {
        std::lock_guard<std::mutex> lk(ctx.input.mu);
        assert(ctx.input.boolStates["101:/input/trigger/click"] == false);
        assert(ctx.input.scalarStates["101:/input/trigger/value"] == 0.0f);
        assert(ctx.input.boolStates["101:/input/a/click"] == false);
        assert(ctx.input.boolStates["101:/input/grip/click"] == false);
        assert(ctx.input.boolStates["100:/input/system/click"] == false);
        assert(ctx.input.boolStates["100:/proximity"] == false);
    }

    // Verify published SBS frame in Local\T8VR_SteamVR_Frame
    HANDLE hFrame = OpenFileMappingA(FILE_MAP_READ, FALSE, T8VR_FRAME_SHM_NAME);
    assert(hFrame != nullptr);
    const uint64_t fSize = static_cast<uint64_t>(T8VR_FRAME_HEADER_BYTES) + 2ULL * T8VR_SLOT_BYTES;
    const uint8_t* fBase = static_cast<const uint8_t*>(MapViewOfFile(hFrame, FILE_MAP_READ, 0, 0, static_cast<SIZE_T>(fSize)));
    assert(fBase != nullptr);
    const auto* hdr = reinterpret_cast<const T8VRSteamVRFrameHeader*>(fBase);
    assert(hdr->magic == T8VR_SV_FRAME_MAGIC);
    assert(hdr->width == eyeW * 2u && hdr->height == eyeH && hdr->seq >= 1u);
    const uint32_t* slotPx = reinterpret_cast<const uint32_t*>(
        fBase + T8VR_FRAME_HEADER_BYTES + static_cast<size_t>(hdr->active_slot) * T8VR_SLOT_BYTES);
    assert(slotPx[0] == 0xFF00E0FFu);
    assert(slotPx[eyeW] == 0xFFFF8820u);
    assert(ctx.host.hmdPoses.load() >= 1 && ctx.host.vsyncs.load() >= 1);

    std::cout << "[PASS] driver_t8vr DX11 SwapSet + SubmitLayer + Present SBS ("
              << hdr->width << "x" << hdr->height << ", hmdPoses=" << ctx.host.hmdPoses.load()
              << ", vsyncs=" << ctx.host.vsyncs.load() << ")\n";

    UnmapViewOfFile(fBase);
    CloseHandle(hFrame);
    UnmapViewOfFile(pShm);
    CloseHandle(hPose);
    direct->DestroyAllSwapTextureSets(1234);
    provider->Cleanup();
    FreeLibrary(mod);
    return 0;
}
