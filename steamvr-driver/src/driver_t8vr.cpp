#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstring>
#include <memory>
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

constexpr double kPi = 3.14159265358979323846;

struct SwapTexEntry {
    ComPtr<ID3D11Texture2D> tex;
    ComPtr<IDXGIKeyedMutex> mutex;
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t format = 0;
};

struct SwapSetRecord {
    uint32_t pid = 0;
    uint32_t nextIdx = 0;
    vr::SharedTextureHandle_t handles[3] = {0, 0, 0};
};

struct SubmittedEye {
    vr::SharedTextureHandle_t handle = 0;
    bool flipY = false;
};

class SharedIpcClient {
public:
    ~SharedIpcClient() { Close(); }

    void EnsureOpen() {
        std::lock_guard<std::mutex> lk(mu_);
        if (!hPoseMap_) {
            const SIZE_T poseSize = sizeof(T8VRSteamVRPoseShm);
            hPoseMap_ = CreateFileMappingA(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
                                           static_cast<DWORD>(poseSize), T8VR_POSE_SHM_NAME);
            if (hPoseMap_) {
                posePtr_ = static_cast<volatile T8VRSteamVRPoseShm*>(
                    MapViewOfFile(hPoseMap_, FILE_MAP_ALL_ACCESS, 0, 0, poseSize));
                if (posePtr_ && posePtr_->magic != T8VR_SV_POSE_MAGIC) {
                    std::memset(const_cast<T8VRSteamVRPoseShm*>(posePtr_), 0, poseSize);
                    posePtr_->magic = T8VR_SV_POSE_MAGIC;
                    posePtr_->qw = 1.0f;
                    posePtr_->ipd_m = 0.064f;
                }
            }
        }
        if (!hFrameMap_) {
            const uint64_t totalSize =
                static_cast<uint64_t>(T8VR_FRAME_HEADER_BYTES) + 2ULL * static_cast<uint64_t>(T8VR_SLOT_BYTES);
            hFrameMap_ = CreateFileMappingA(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                            static_cast<DWORD>(totalSize >> 32),
                                            static_cast<DWORD>(totalSize & 0xFFFFFFFFULL),
                                            T8VR_FRAME_SHM_NAME);
            if (hFrameMap_) {
                frameBase_ = static_cast<uint8_t*>(
                    MapViewOfFile(hFrameMap_, FILE_MAP_ALL_ACCESS, 0, 0, static_cast<SIZE_T>(totalSize)));
                if (frameBase_) {
                    auto* hdr = reinterpret_cast<T8VRSteamVRFrameHeader*>(frameBase_);
                    if (hdr->magic != T8VR_SV_FRAME_MAGIC) {
                        std::memset(hdr, 0, sizeof(*hdr));
                        hdr->magic = T8VR_SV_FRAME_MAGIC;
                    }
                }
            }
        }
        if (!hFrameEvent_) {
            hFrameEvent_ = CreateEventA(nullptr, FALSE, FALSE, T8VR_FRAME_EVENT_NAME);
        }
    }

    bool ReadPose(T8VRSteamVRPoseShm& out) {
        EnsureOpen();
        if (!posePtr_ || posePtr_->magic != T8VR_SV_POSE_MAGIC) {
            return false;
        }
        std::memcpy(&out, const_cast<const T8VRSteamVRPoseShm*>(posePtr_), sizeof(out));
        return true;
    }

    void PublishSbsFrame(
        const uint8_t* leftData, uint32_t leftPitch, uint32_t leftW, uint32_t leftH, bool leftFlipY,
        const uint8_t* rightData, uint32_t rightPitch, uint32_t rightW, uint32_t rightH, bool rightFlipY,
        uint32_t pixelFormatCode) {
        EnsureOpen();
        if (!frameBase_) return;
        const uint32_t eyeW = std::min({leftW, rightW, T8VR_MAX_SBS_W / 2u});
        const uint32_t outH = std::min({leftH, rightH, T8VR_MAX_SBS_H});
        const uint32_t outW = eyeW * 2u;
        if (eyeW == 0 || outH == 0) return;

        auto* hdr = reinterpret_cast<T8VRSteamVRFrameHeader*>(frameBase_);
        const uint32_t writeSlot = (hdr->active_slot == 0u) ? 1u : 0u;
        uint8_t* dstSlot = frameBase_ + T8VR_FRAME_HEADER_BYTES + static_cast<size_t>(writeSlot) * T8VR_SLOT_BYTES;
        const size_t dstRowBytes = static_cast<size_t>(outW) * 4u;
        const size_t eyeRowBytes = static_cast<size_t>(eyeW) * 4u;

        for (uint32_t y = 0; y < outH; ++y) {
            const uint32_t syL = leftFlipY ? (leftH - 1u - y) : y;
            const uint32_t syR = rightFlipY ? (rightH - 1u - y) : y;
            uint8_t* dstRow = dstSlot + static_cast<size_t>(y) * dstRowBytes;
            std::memcpy(dstRow, leftData + static_cast<size_t>(syL) * leftPitch, eyeRowBytes);
            std::memcpy(dstRow + eyeRowBytes, rightData + static_cast<size_t>(syR) * rightPitch, eyeRowBytes);
        }

        hdr->magic = T8VR_SV_FRAME_MAGIC;
        hdr->width = outW;
        hdr->height = outH;
        hdr->format = pixelFormatCode;
        hdr->flags = 0u;
        hdr->timestamp_us = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::microseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count());
        MemoryBarrier();
        hdr->active_slot = writeSlot;
        hdr->seq += 1u;
        if (hFrameEvent_) SetEvent(hFrameEvent_);
    }

    void Close() {
        std::lock_guard<std::mutex> lk(mu_);
        if (posePtr_) { UnmapViewOfFile(const_cast<T8VRSteamVRPoseShm*>(posePtr_)); posePtr_ = nullptr; }
        if (hPoseMap_) { CloseHandle(hPoseMap_); hPoseMap_ = nullptr; }
        if (frameBase_) { UnmapViewOfFile(frameBase_); frameBase_ = nullptr; }
        if (hFrameMap_) { CloseHandle(hFrameMap_); hFrameMap_ = nullptr; }
        if (hFrameEvent_) { CloseHandle(hFrameEvent_); hFrameEvent_ = nullptr; }
    }

private:
    std::mutex mu_;
    HANDLE hPoseMap_ = nullptr;
    volatile T8VRSteamVRPoseShm* posePtr_ = nullptr;
    HANDLE hFrameMap_ = nullptr;
    uint8_t* frameBase_ = nullptr;
    HANDLE hFrameEvent_ = nullptr;
};

static SharedIpcClient& GlobalIpc() {
    static SharedIpcClient inst;
    return inst;
}

static uint32_t ClassifyFormat(uint32_t dxgiFmt) {
    // 0 = BGRA8, 1 = RGBA8
    if (dxgiFmt == DXGI_FORMAT_B8G8R8A8_UNORM || dxgiFmt == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB ||
        dxgiFmt == DXGI_FORMAT_B8G8R8A8_TYPELESS) {
        return 0u;
    }
    return 1u;
}

class T8vrHmdDriver : public vr::ITrackedDeviceServerDriver,
                      public vr::IVRDisplayComponent,
                      public vr::IVRDriverDirectModeComponent {
public:
    T8vrHmdDriver() = default;
    virtual ~T8vrHmdDriver() { Deactivate(); }

    void Configure(uint32_t eyeW, uint32_t eyeH, float hz, float fovDeg, float ipdMeters) {
        eyeW_ = std::max<uint32_t>(320u, std::min<uint32_t>(eyeW, T8VR_MAX_SBS_W / 2u));
        eyeH_ = std::max<uint32_t>(320u, std::min<uint32_t>(eyeH, T8VR_MAX_SBS_H));
        displayHz_ = std::clamp(hz, 30.0f, 144.0f);
        fovDeg_ = std::clamp(fovDeg, 60.0f, 130.0f);
        ipdMeters_ = std::clamp(ipdMeters, 0.050f, 0.078f);
    }

    // ITrackedDeviceServerDriver
    vr::EVRInitError Activate(uint32_t unObjectId) override {
        objectId_ = unObjectId;
        GlobalIpc().EnsureOpen();

        if (!EnsureD3D11()) {
            if (vr::VRDriverLog()) vr::VRDriverLog()->Log("t8vr: failed to create D3D11 device\n");
            return vr::VRInitError_Driver_Failed;
        }

        auto* props = vr::VRProperties();
        if (props) {
            vr::PropertyContainerHandle_t container = props->TrackedDeviceToPropertyContainer(objectId_);
            props->SetStringProperty(container, vr::Prop_TrackingSystemName_String, "t8vr");
            props->SetStringProperty(container, vr::Prop_ModelNumber_String, "t8vr_jiodive_a35");
            props->SetStringProperty(container, vr::Prop_SerialNumber_String, "T8VR-A35-JIODIVE-01");
            props->SetStringProperty(container, vr::Prop_ManufacturerName_String, "t8vr");
            props->SetStringProperty(container, vr::Prop_ResourceRoot_String, "t8vr");
            props->SetStringProperty(container, vr::Prop_InputProfilePath_String, "{t8vr}/input/t8vr_hmd_profile.json");
            props->SetUint64Property(container, vr::Prop_CurrentUniverseId_Uint64, 2);
            if (adapterLuid_ != 0ULL) {
                props->SetUint64Property(container, vr::Prop_GraphicsAdapterLuid_Uint64, adapterLuid_);
            }
            props->SetBoolProperty(container, vr::Prop_IsOnDesktop_Bool, false);
            props->SetBoolProperty(container, vr::Prop_ContainsProximitySensor_Bool, true);
            props->SetBoolProperty(container, vr::Prop_HasDisplayComponent_Bool, true);
            props->SetBoolProperty(container, vr::Prop_HasDriverDirectModeComponent_Bool, true);
            props->SetBoolProperty(container, vr::Prop_DriverDirectModeSendsVsyncEvents_Bool, true);
            props->SetBoolProperty(container, vr::Prop_ReportsTimeSinceVSync_Bool, false);
            props->SetFloatProperty(container, vr::Prop_UserIpdMeters_Float, ipdMeters_);
            props->SetFloatProperty(container, vr::Prop_DisplayFrequency_Float, displayHz_);
            props->SetFloatProperty(container, vr::Prop_SecondsFromVsyncToPhotons_Float, 0.035f);

            if (vr::VRDriverInput()) {
                vr::VRDriverInput()->CreateBooleanComponent(container, "/proximity", &proxHandle_);
                vr::VRDriverInput()->CreateBooleanComponent(container, "/input/system/click", &sysClickHandle_);
            }
        }

        running_.store(true);
        worker_ = std::thread(&T8vrHmdDriver::PoseAndVsyncLoop, this);
        if (vr::VRDriverLog()) vr::VRDriverLog()->Log("t8vr: HMD activated cleanly\n");
        return vr::VRInitError_None;
    }

    void Deactivate() override {
        running_.store(false);
        if (worker_.joinable()) {
            worker_.join();
        }
        objectId_ = vr::k_unTrackedDeviceIndexInvalid;
        ReleaseSwapResources();
    }

    void EnterStandby() override {}

    void* GetComponent(const char* pchComponentNameAndVersion) override {
        if (!pchComponentNameAndVersion) return nullptr;
        if (std::strcmp(pchComponentNameAndVersion, vr::IVRDisplayComponent_Version) == 0) {
            return static_cast<vr::IVRDisplayComponent*>(this);
        }
        if (std::strcmp(pchComponentNameAndVersion, vr::IVRDriverDirectModeComponent_Version) == 0) {
            return static_cast<vr::IVRDriverDirectModeComponent*>(this);
        }
        return nullptr;
    }

    void DebugRequest(const char*, char* pchResponseBuffer, uint32_t unResponseBufferSize) override {
        if (pchResponseBuffer && unResponseBufferSize > 0) pchResponseBuffer[0] = '\0';
    }

    vr::DriverPose_t GetPose() override {
        std::lock_guard<std::mutex> lk(poseMu_);
        return latestPose_;
    }

    // IVRDisplayComponent
    void GetWindowBounds(int32_t* pnX, int32_t* pnY, uint32_t* pnWidth, uint32_t* pnHeight) override {
        if (pnX) *pnX = 0;
        if (pnY) *pnY = 0;
        if (pnWidth) *pnWidth = eyeW_ * 2u;
        if (pnHeight) *pnHeight = eyeH_;
    }

    bool IsDisplayOnDesktop() override { return false; }
    bool IsDisplayRealDisplay() override { return false; }

    void GetRecommendedRenderTargetSize(uint32_t* pnWidth, uint32_t* pnHeight) override {
        if (pnWidth) *pnWidth = eyeW_;
        if (pnHeight) *pnHeight = eyeH_;
    }

    void GetEyeOutputViewport(vr::EVREye eEye, uint32_t* pnX, uint32_t* pnY, uint32_t* pnWidth, uint32_t* pnHeight) override {
        if (pnY) *pnY = 0;
        if (pnWidth) *pnWidth = eyeW_;
        if (pnHeight) *pnHeight = eyeH_;
        if (pnX) *pnX = (eEye == vr::Eye_Left) ? 0u : eyeW_;
    }

    void GetProjectionRaw(vr::EVREye, float* pfLeft, float* pfRight, float* pfTop, float* pfBottom) override {
        const float halfFovY = static_cast<float>(fovDeg_ * 0.5 * kPi / 180.0);
        const float aspect = static_cast<float>(eyeW_) / static_cast<float>(std::max<uint32_t>(1u, eyeH_));
        const float tanY = std::tan(halfFovY);
        const float tanX = tanY * aspect;
        if (pfLeft) *pfLeft = -tanX;
        if (pfRight) *pfRight = tanX;
        if (pfTop) *pfTop = -tanY;
        if (pfBottom) *pfBottom = tanY;
    }

    vr::DistortionCoordinates_t ComputeDistortion(vr::EVREye, float fU, float fV) override {
        // Android VrGlRenderer performs tuned JioDive k1/k2/CA + ATW on device
        return {{fU, fV}, {fU, fV}, {fU, fV}};
    }

    bool ComputeInverseDistortion(vr::HmdVector2_t* pResult, vr::EVREye, uint32_t, float fU, float fV) override {
        if (pResult) { pResult->v[0] = fU; pResult->v[1] = fV; }
        return true;
    }

    // IVRDriverDirectModeComponent
    void CreateSwapTextureSet(uint32_t unPid, const SwapTextureSetDesc_t* pDesc, SwapTextureSet_t* pOutSet) override {
        if (!pDesc || !pOutSet || !EnsureD3D11()) return;
        std::lock_guard<std::mutex> lk(d3dMu_);
        std::memset(pOutSet, 0, sizeof(*pOutSet));

        D3D11_TEXTURE2D_DESC td{};
        td.Width = pDesc->nWidth;
        td.Height = pDesc->nHeight;
        td.MipLevels = 1;
        td.ArraySize = 1;
        td.Format = static_cast<DXGI_FORMAT>(pDesc->nFormat);
        td.SampleDesc.Count = std::max<uint32_t>(1u, pDesc->nSampleCount);
        td.Usage = D3D11_USAGE_DEFAULT;
        td.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
        td.MiscFlags = D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX;

        SwapSetRecord rec;
        rec.pid = unPid;
        for (int i = 0; i < 3; ++i) {
            ComPtr<ID3D11Texture2D> tex;
            if (FAILED(device_->CreateTexture2D(&td, nullptr, &tex))) continue;
            ComPtr<IDXGIResource> res;
            HANDLE hShare = nullptr;
            if (FAILED(tex.As(&res)) || FAILED(res->GetSharedHandle(&hShare)) || !hShare) continue;
            ComPtr<IDXGIKeyedMutex> km;
            tex.As(&km);

            vr::SharedTextureHandle_t sh = reinterpret_cast<vr::SharedTextureHandle_t>(hShare);
            pOutSet->rSharedTextureHandles[i] = sh;
            rec.handles[i] = sh;
            SwapTexEntry entry;
            entry.tex = tex;
            entry.mutex = km;
            entry.width = pDesc->nWidth;
            entry.height = pDesc->nHeight;
            entry.format = pDesc->nFormat;
            texMap_[sh] = std::move(entry);
        }
        pOutSet->unTextureFlags = 0u;
        if (rec.handles[0]) {
            swapSets_.push_back(rec);
        }
    }

    void DestroySwapTextureSet(vr::SharedTextureHandle_t sharedTextureHandle) override {
        if (!sharedTextureHandle) return;
        std::lock_guard<std::mutex> lk(d3dMu_);
        for (auto it = swapSets_.begin(); it != swapSets_.end(); ++it) {
            if (it->handles[0] == sharedTextureHandle || it->handles[1] == sharedTextureHandle ||
                it->handles[2] == sharedTextureHandle) {
                for (int i = 0; i < 3; ++i) {
                    if (it->handles[i]) texMap_.erase(it->handles[i]);
                }
                swapSets_.erase(it);
                return;
            }
        }
        texMap_.erase(sharedTextureHandle);
    }

    void DestroyAllSwapTextureSets(uint32_t unPid) override {
        std::lock_guard<std::mutex> lk(d3dMu_);
        for (auto it = swapSets_.begin(); it != swapSets_.end();) {
            if (it->pid == unPid) {
                for (int i = 0; i < 3; ++i) {
                    if (it->handles[i]) texMap_.erase(it->handles[i]);
                }
                it = swapSets_.erase(it);
            } else {
                ++it;
            }
        }
    }

    void GetNextSwapTextureSetIndex(vr::SharedTextureHandle_t sharedHandles[2], uint32_t(*pIndices)[2]) override {
        if (!sharedHandles || !pIndices) return;
        std::lock_guard<std::mutex> lk(d3dMu_);
        for (int eye = 0; eye < 2; ++eye) {
            uint32_t chosen = 0u;
            for (auto& s : swapSets_) {
                if (s.handles[0] == sharedHandles[eye] || s.handles[1] == sharedHandles[eye] ||
                    s.handles[2] == sharedHandles[eye]) {
                    chosen = s.nextIdx;
                    s.nextIdx = (s.nextIdx + 1u) % 3u;
                    break;
                }
            }
            (*pIndices)[eye] = chosen;
        }
    }

    void SubmitLayer(const SubmitLayerPerEye_t(&perEye)[2]) override {
        std::lock_guard<std::mutex> lk(submitMu_);
        for (int i = 0; i < 2; ++i) {
            submitted_[i].handle = perEye[i].hTexture;
            submitted_[i].flipY = (perEye[i].bounds.vMin > perEye[i].bounds.vMax);
        }
    }

    void Present(vr::SharedTextureHandle_t syncTexture) override {
        SubmittedEye eyes[2];
        {
            std::lock_guard<std::mutex> lk(submitMu_);
            eyes[0] = submitted_[0];
            eyes[1] = submitted_[1];
        }
        if (!eyes[0].handle || !eyes[1].handle) return;

        std::lock_guard<std::mutex> lk(d3dMu_);
        if (!device_ || !context_) return;

        auto itL = texMap_.find(eyes[0].handle);
        auto itR = texMap_.find(eyes[1].handle);
        if (itL == texMap_.end() || itR == texMap_.end()) return;

        ComPtr<IDXGIKeyedMutex> syncKm;
        if (syncTexture) {
            auto syncIt = syncCache_.find(syncTexture);
            if (syncIt == syncCache_.end()) {
                ComPtr<ID3D11Texture2D> sTex;
                if (SUCCEEDED(device_->OpenSharedResource(
                        reinterpret_cast<HANDLE>(syncTexture), IID_PPV_ARGS(&sTex)))) {
                    sTex.As(&syncKm);
                    syncCache_[syncTexture] = syncKm;
                }
            } else {
                syncKm = syncIt->second;
            }
            if (syncKm && FAILED(syncKm->AcquireSync(0, 15))) {
                syncKm.Reset();
            }
        }

        const bool acquiredL = itL->second.mutex && SUCCEEDED(itL->second.mutex->AcquireSync(0, 10));
        const bool sameTex = (eyes[0].handle == eyes[1].handle);
        const bool acquiredR = !sameTex && itR->second.mutex && SUCCEEDED(itR->second.mutex->AcquireSync(0, 10));

        const uint32_t copyWL = std::min(itL->second.width, T8VR_MAX_SBS_W / 2u);
        const uint32_t copyHL = std::min(itL->second.height, T8VR_MAX_SBS_H);
        const uint32_t copyWR = std::min(itR->second.width, T8VR_MAX_SBS_W / 2u);
        const uint32_t copyHR = std::min(itR->second.height, T8VR_MAX_SBS_H);

        EnsureStaging(stagingL_, copyWL, copyHL, static_cast<DXGI_FORMAT>(itL->second.format));
        EnsureStaging(stagingR_, copyWR, copyHR, static_cast<DXGI_FORMAT>(itR->second.format));

        if (stagingL_.tex && stagingR_.tex) {
            D3D11_BOX boxL{0, 0, 0, copyWL, copyHL, 1};
            D3D11_BOX boxR{0, 0, 0, copyWR, copyHR, 1};
            context_->CopySubresourceRegion(stagingL_.tex.Get(), 0, 0, 0, 0, itL->second.tex.Get(), 0, &boxL);
            context_->CopySubresourceRegion(stagingR_.tex.Get(), 0, 0, 0, 0, itR->second.tex.Get(), 0, &boxR);
            context_->Flush();
        }

        if (acquiredR) itR->second.mutex->ReleaseSync(0);
        if (acquiredL) itL->second.mutex->ReleaseSync(0);
        if (syncKm) syncKm->ReleaseSync(0);

        if (stagingL_.tex && stagingR_.tex) {
            D3D11_MAPPED_SUBRESOURCE mapL{}, mapR{};
            if (SUCCEEDED(context_->Map(stagingL_.tex.Get(), 0, D3D11_MAP_READ, 0, &mapL))) {
                if (SUCCEEDED(context_->Map(stagingR_.tex.Get(), 0, D3D11_MAP_READ, 0, &mapR))) {
                    GlobalIpc().PublishSbsFrame(
                        static_cast<const uint8_t*>(mapL.pData), mapL.RowPitch, copyWL, copyHL, eyes[0].flipY,
                        static_cast<const uint8_t*>(mapR.pData), mapR.RowPitch, copyWR, copyHR, eyes[1].flipY,
                        ClassifyFormat(itL->second.format));
                    context_->Unmap(stagingR_.tex.Get(), 0);
                }
                context_->Unmap(stagingL_.tex.Get(), 0);
            }
        }
    }

private:
    struct StagingBuf {
        ComPtr<ID3D11Texture2D> tex;
        uint32_t w = 0;
        uint32_t h = 0;
        DXGI_FORMAT fmt = DXGI_FORMAT_UNKNOWN;
    };

    bool EnsureD3D11() {
        std::lock_guard<std::mutex> lk(d3dMu_);
        if (device_) return true;

        ComPtr<IDXGIFactory1> factory;
        ComPtr<IDXGIAdapter1> chosenAdapter;
        if (SUCCEEDED(CreateDXGIFactory1(IID_PPV_ARGS(&factory)))) {
            for (UINT i = 0;; ++i) {
                ComPtr<IDXGIAdapter1> adp;
                if (factory->EnumAdapters1(i, &adp) == DXGI_ERROR_NOT_FOUND) break;
                DXGI_ADAPTER_DESC1 desc{};
                if (SUCCEEDED(adp->GetDesc1(&desc)) && desc.VendorId == 0x10DE) {
                    chosenAdapter = adp;
                    break;
                }
            }
        }

        D3D_FEATURE_LEVEL fl = D3D_FEATURE_LEVEL_11_0;
        HRESULT hr = D3D11CreateDevice(
            chosenAdapter.Get(),
            chosenAdapter ? D3D_DRIVER_TYPE_UNKNOWN : D3D_DRIVER_TYPE_HARDWARE,
            nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            &fl, 1, D3D11_SDK_VERSION, &device_, nullptr, &context_);
        if (FAILED(hr) && chosenAdapter) {
            hr = D3D11CreateDevice(
                nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
                D3D11_CREATE_DEVICE_BGRA_SUPPORT, &fl, 1, D3D11_SDK_VERSION, &device_, nullptr, &context_);
        }
        if (SUCCEEDED(hr) && device_) {
            ComPtr<IDXGIDevice> dxgiDev;
            ComPtr<IDXGIAdapter> adp;
            DXGI_ADAPTER_DESC adesc{};
            if (SUCCEEDED(device_.As(&dxgiDev)) && SUCCEEDED(dxgiDev->GetAdapter(&adp)) &&
                SUCCEEDED(adp->GetDesc(&adesc))) {
                std::memcpy(&adapterLuid_, &adesc.AdapterLuid, sizeof(adapterLuid_));
            }
        }
        return SUCCEEDED(hr);
    }

    void EnsureStaging(StagingBuf& s, uint32_t w, uint32_t h, DXGI_FORMAT fmt) {
        if (s.tex && s.w == w && s.h == h && s.fmt == fmt) return;
        s.tex.Reset();
        D3D11_TEXTURE2D_DESC sd{};
        sd.Width = w;
        sd.Height = h;
        sd.MipLevels = 1;
        sd.ArraySize = 1;
        sd.Format = fmt;
        sd.SampleDesc.Count = 1;
        sd.Usage = D3D11_USAGE_STAGING;
        sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        if (SUCCEEDED(device_->CreateTexture2D(&sd, nullptr, &s.tex))) {
            s.w = w;
            s.h = h;
            s.fmt = fmt;
        }
    }

    void ReleaseSwapResources() {
        std::lock_guard<std::mutex> lk(d3dMu_);
        texMap_.clear();
        swapSets_.clear();
        syncCache_.clear();
        stagingL_.tex.Reset();
        stagingR_.tex.Reset();
        context_.Reset();
        device_.Reset();
    }

    void PoseAndVsyncLoop() {
        auto nextVsync = std::chrono::steady_clock::now();
        const auto period = std::chrono::microseconds(
            static_cast<int64_t>(1'000'000.0 / std::max(30.0f, displayHz_)));
        constexpr auto kStaleTimeout = std::chrono::milliseconds(500);

        T8VRSteamVRPoseShm shmPose{};
        while (running_.load()) {
            const auto now = std::chrono::steady_clock::now();
            const bool hasPose = GlobalIpc().ReadPose(shmPose);
            if (hasPose && shmPose.seq != 0u && (!seenPoseUpdate_ || shmPose.seq != lastSeq_)) {
                lastSeq_ = shmPose.seq;
                seenPoseUpdate_ = true;
                lastUpdateTime_ = now;
            }
            const bool poseFresh = hasPose && seenPoseUpdate_ && ((now - lastUpdateTime_) <= kStaleTimeout);

            vr::DriverPose_t pose{};
            pose.qWorldFromDriverRotation = {1.0, 0.0, 0.0, 0.0};
            pose.qDriverFromHeadRotation = {1.0, 0.0, 0.0, 0.0};
            pose.vecPosition[1] = 1.60;
            pose.qRotation = {1.0, 0.0, 0.0, 0.0};
            pose.shouldApplyHeadModel = true;
            pose.willDriftInYaw = false;
            pose.deviceIsConnected = true;
            if (poseFresh) {
                pose.result = vr::TrackingResult_Running_OK;
                pose.poseIsValid = true;
                pose.qRotation = {
                    static_cast<double>(shmPose.qw),
                    static_cast<double>(shmPose.qx),
                    static_cast<double>(shmPose.qy),
                    static_cast<double>(shmPose.qz),
                };
                if ((shmPose.pos_flags & 1u) != 0u) {
                    pose.vecPosition[0] += static_cast<double>(shmPose.px);
                    pose.vecPosition[1] += static_cast<double>(shmPose.py);
                    pose.vecPosition[2] += static_cast<double>(shmPose.pz);
                }
            } else {
                pose.result = seenPoseUpdate_ ? vr::TrackingResult_Calibrating_OutOfRange : vr::TrackingResult_Uninitialized;
                pose.poseIsValid = false;
            }
            {
                std::lock_guard<std::mutex> lk(poseMu_);
                latestPose_ = pose;
            }
            if (objectId_ != vr::k_unTrackedDeviceIndexInvalid && vr::VRServerDriverHost()) {
                vr::VRServerDriverHost()->TrackedDevicePoseUpdated(objectId_, pose, sizeof(pose));
            }
            if (vr::VRDriverInput()) {
                if (proxHandle_) {
                    vr::VRDriverInput()->UpdateBooleanComponent(proxHandle_, poseFresh, 0.0);
                }
                if (sysClickHandle_) {
                    vr::VRDriverInput()->UpdateBooleanComponent(
                        sysClickHandle_, poseFresh && ((shmPose.buttons & T8VR_SV_BTN_SYSTEM) != 0u), 0.0);
                }
            }

            if (now >= nextVsync) {
                if (vr::VRServerDriverHost()) {
                    vr::VRServerDriverHost()->VsyncEvent(0.0);
                }
                nextVsync += period;
                if (now - nextVsync > period * 3) nextVsync = now + period;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
        }
    }

    uint32_t objectId_ = vr::k_unTrackedDeviceIndexInvalid;
    uint32_t eyeW_ = 1170u;
    uint32_t eyeH_ = 1080u;
    float displayHz_ = 60.0f;
    float fovDeg_ = 96.0f;
    float ipdMeters_ = 0.064f;

    vr::VRInputComponentHandle_t proxHandle_ = 0;
    vr::VRInputComponentHandle_t sysClickHandle_ = 0;

    std::mutex poseMu_;
    vr::DriverPose_t latestPose_{};
    uint32_t lastSeq_ = 0u;
    bool seenPoseUpdate_ = false;
    std::chrono::steady_clock::time_point lastUpdateTime_{};

    std::atomic<bool> running_{false};
    std::thread worker_;

    std::mutex submitMu_;
    SubmittedEye submitted_[2]{};

    std::mutex d3dMu_;
    uint64_t adapterLuid_ = 0ULL;
    ComPtr<ID3D11Device> device_;
    ComPtr<ID3D11DeviceContext> context_;
    StagingBuf stagingL_;
    StagingBuf stagingR_;
    std::unordered_map<vr::SharedTextureHandle_t, SwapTexEntry> texMap_;
    std::vector<SwapSetRecord> swapSets_;
    std::unordered_map<vr::SharedTextureHandle_t, ComPtr<IDXGIKeyedMutex>> syncCache_;
};

class T8vrControllerDriver : public vr::ITrackedDeviceServerDriver {
public:
    virtual ~T8vrControllerDriver() { Deactivate(); }

    vr::EVRInitError Activate(uint32_t unObjectId) override {
        objectId_ = unObjectId;
        auto* props = vr::VRProperties();
        if (props) {
            vr::PropertyContainerHandle_t c = props->TrackedDeviceToPropertyContainer(objectId_);
            props->SetStringProperty(c, vr::Prop_TrackingSystemName_String, "t8vr");
            props->SetStringProperty(c, vr::Prop_ModelNumber_String, "t8vr_gaze_controller");
            props->SetStringProperty(c, vr::Prop_SerialNumber_String, "T8VR-CTRL-RIGHT-01");
            props->SetStringProperty(c, vr::Prop_ManufacturerName_String, "t8vr");
            props->SetStringProperty(c, vr::Prop_ResourceRoot_String, "t8vr");
            props->SetStringProperty(c, vr::Prop_ControllerType_String, "t8vr_controller");
            props->SetStringProperty(c, vr::Prop_InputProfilePath_String, "{t8vr}/input/t8vr_controller_profile.json");
            props->SetInt32Property(c, vr::Prop_ControllerRoleHint_Int32, vr::TrackedControllerRole_RightHand);
            props->SetUint64Property(c, vr::Prop_CurrentUniverseId_Uint64, 2);

            if (vr::VRDriverInput()) {
                vr::VRDriverInput()->CreateBooleanComponent(c, "/input/trigger/click", &trigClick_);
                vr::VRDriverInput()->CreateScalarComponent(
                    c, "/input/trigger/value", &trigVal_,
                    vr::VRScalarType_Absolute, vr::VRScalarUnits_NormalizedOneSided);
                vr::VRDriverInput()->CreateBooleanComponent(c, "/input/a/click", &aClick_);
                vr::VRDriverInput()->CreateBooleanComponent(c, "/input/b/click", &bClick_);
                vr::VRDriverInput()->CreateBooleanComponent(c, "/input/grip/click", &gripClick_);
                vr::VRDriverInput()->CreateBooleanComponent(c, "/input/system/click", &sysClick_);
            }
        }
        return vr::VRInitError_None;
    }

    void Deactivate() override { objectId_ = vr::k_unTrackedDeviceIndexInvalid; }
    void EnterStandby() override {}
    void* GetComponent(const char*) override { return nullptr; }
    void DebugRequest(const char*, char* buf, uint32_t sz) override { if (buf && sz) buf[0] = '\0'; }

    vr::DriverPose_t GetPose() override {
        std::lock_guard<std::mutex> lk(poseMu_);
        return latestPose_;
    }

    void RunFrameUpdate() {
        if (objectId_ == vr::k_unTrackedDeviceIndexInvalid) return;
        constexpr auto kStaleTimeout = std::chrono::milliseconds(500);
        const auto now = std::chrono::steady_clock::now();
        T8VRSteamVRPoseShm shm{};
        const bool ok = GlobalIpc().ReadPose(shm);
        if (ok && shm.seq != 0u && (!seenPoseUpdate_ || shm.seq != lastSeq_)) {
            lastSeq_ = shm.seq;
            seenPoseUpdate_ = true;
            lastUpdateTime_ = now;
        }
        const bool poseFresh = ok && seenPoseUpdate_ && ((now - lastUpdateTime_) <= kStaleTimeout);

        vr::DriverPose_t p{};
        p.qWorldFromDriverRotation = {1.0, 0.0, 0.0, 0.0};
        p.qDriverFromHeadRotation = {1.0, 0.0, 0.0, 0.0};
        p.qRotation = {1.0, 0.0, 0.0, 0.0};
        p.vecPosition[0] = 0.08;
        p.vecPosition[1] = 1.42;
        p.vecPosition[2] = -0.35;
        if (poseFresh) {
            p.result = vr::TrackingResult_Running_OK;
            p.poseIsValid = true;
            p.deviceIsConnected = true;
            // Rotate a 35cm gaze laser offset right in front of the user's head pose
            const double w = shm.qw, x = shm.qx, y = shm.qy, z = shm.qz;
            p.qRotation = {w, x, y, z};
            const double r00 = 1.0 - 2.0 * (y * y + z * z);
            const double r10 = 2.0 * (x * y + w * z);
            const double r20 = 2.0 * (x * z - w * y);
            const double r01 = 2.0 * (x * y - w * z);
            const double r11 = 1.0 - 2.0 * (x * x + z * z);
            const double r21 = 2.0 * (y * z + w * x);
            const double r02 = 2.0 * (x * z + w * y);
            const double r12 = 2.0 * (y * z - w * x);
            const double r22 = 1.0 - 2.0 * (x * x + y * y);
            const double hpx = ((shm.pos_flags & 1u) != 0u) ? static_cast<double>(shm.px) : 0.0;
            const double hpy = ((shm.pos_flags & 1u) != 0u) ? static_cast<double>(shm.py) : 0.0;
            const double hpz = ((shm.pos_flags & 1u) != 0u) ? static_cast<double>(shm.pz) : 0.0;
            const double lx = 0.06, ly = -0.14, lz = -0.35;
            p.vecPosition[0] = hpx + r00 * lx + r01 * ly + r02 * lz;
            p.vecPosition[1] = 1.60 + hpy + r10 * lx + r11 * ly + r12 * lz;
            p.vecPosition[2] = hpz + r20 * lx + r21 * ly + r22 * lz;
        } else {
            p.result = seenPoseUpdate_ ? vr::TrackingResult_Calibrating_OutOfRange : vr::TrackingResult_Uninitialized;
            p.poseIsValid = false;
            p.deviceIsConnected = false;
        }
        {
            std::lock_guard<std::mutex> lk(poseMu_);
            latestPose_ = p;
        }
        if (vr::VRServerDriverHost()) {
            vr::VRServerDriverHost()->TrackedDevicePoseUpdated(objectId_, p, sizeof(p));
        }
        if (vr::VRDriverInput()) {
            const bool trig = poseFresh && ((shm.buttons & T8VR_SV_BTN_TRIGGER) != 0u);
            const bool grip = poseFresh && ((shm.buttons & T8VR_SV_BTN_GRIP) != 0u);
            const bool sys = poseFresh && ((shm.buttons & T8VR_SV_BTN_SYSTEM) != 0u);
            const bool a = poseFresh && ((shm.buttons & T8VR_SV_BTN_A) != 0u);
            if (trigClick_) vr::VRDriverInput()->UpdateBooleanComponent(trigClick_, trig, 0.0);
            if (trigVal_) vr::VRDriverInput()->UpdateScalarComponent(trigVal_, trig ? 1.0f : 0.0f, 0.0);
            if (aClick_) vr::VRDriverInput()->UpdateBooleanComponent(aClick_, a || trig, 0.0);
            if (bClick_) vr::VRDriverInput()->UpdateBooleanComponent(bClick_, grip, 0.0);
            if (gripClick_) vr::VRDriverInput()->UpdateBooleanComponent(gripClick_, grip, 0.0);
            if (sysClick_) vr::VRDriverInput()->UpdateBooleanComponent(sysClick_, sys, 0.0);
        }
    }

private:
    uint32_t objectId_ = vr::k_unTrackedDeviceIndexInvalid;
    std::mutex poseMu_;
    vr::DriverPose_t latestPose_{};
    uint32_t lastSeq_ = 0u;
    bool seenPoseUpdate_ = false;
    std::chrono::steady_clock::time_point lastUpdateTime_{};
    vr::VRInputComponentHandle_t trigClick_ = 0;
    vr::VRInputComponentHandle_t trigVal_ = 0;
    vr::VRInputComponentHandle_t aClick_ = 0;
    vr::VRInputComponentHandle_t bClick_ = 0;
    vr::VRInputComponentHandle_t gripClick_ = 0;
    vr::VRInputComponentHandle_t sysClick_ = 0;
};

class T8vrServerProvider : public vr::IServerTrackedDeviceProvider {
public:
    vr::EVRInitError Init(vr::IVRDriverContext* pDriverContext) override {
        VR_INIT_SERVER_DRIVER_CONTEXT(pDriverContext);

        uint32_t eyeW = 1170u;
        uint32_t eyeH = 1080u;
        float hz = 60.0f;
        float fov = 96.0f;
        float ipd = 0.064f;
        bool enableController = true;

        if (vr::VRSettings()) {
            vr::EVRSettingsError err = vr::VRSettingsError_None;
            int rw = vr::VRSettings()->GetInt32("driver_t8vr", "renderWidth", &err);
            if (err == vr::VRSettingsError_None && rw >= 640) eyeW = static_cast<uint32_t>(rw / 2);
            err = vr::VRSettingsError_None;
            int rh = vr::VRSettings()->GetInt32("driver_t8vr", "renderHeight", &err);
            if (err == vr::VRSettingsError_None && rh >= 320) eyeH = static_cast<uint32_t>(rh);
            err = vr::VRSettingsError_None;
            float fHz = vr::VRSettings()->GetFloat("driver_t8vr", "displayFrequency", &err);
            if (err == vr::VRSettingsError_None && fHz >= 30.0f) hz = fHz;
            err = vr::VRSettingsError_None;
            float fFov = vr::VRSettings()->GetFloat("driver_t8vr", "fovDeg", &err);
            if (err == vr::VRSettingsError_None && fFov >= 60.0f) fov = fFov;
            err = vr::VRSettingsError_None;
            float fIpd = vr::VRSettings()->GetFloat("driver_t8vr", "ipdMeters", &err);
            if (err == vr::VRSettingsError_None && fIpd >= 0.05f) ipd = fIpd;
            err = vr::VRSettingsError_None;
            bool bCtrl = vr::VRSettings()->GetBool("driver_t8vr", "enableController", &err);
            if (err == vr::VRSettingsError_None) enableController = bCtrl;
        }

        hmd_ = std::make_unique<T8vrHmdDriver>();
        hmd_->Configure(eyeW, eyeH, hz, fov, ipd);
        vr::VRServerDriverHost()->TrackedDeviceAdded(
            "T8VR-A35-JIODIVE-01", vr::TrackedDeviceClass_HMD, hmd_.get());

        if (enableController) {
            ctrl_ = std::make_unique<T8vrControllerDriver>();
            vr::VRServerDriverHost()->TrackedDeviceAdded(
                "T8VR-CTRL-RIGHT-01", vr::TrackedDeviceClass_Controller, ctrl_.get());
        }
        return vr::VRInitError_None;
    }

    void Cleanup() override {
        if (ctrl_) { ctrl_->Deactivate(); ctrl_.reset(); }
        if (hmd_) { hmd_->Deactivate(); hmd_.reset(); }
        GlobalIpc().Close();
        VR_CLEANUP_SERVER_DRIVER_CONTEXT();
    }

    const char* const* GetInterfaceVersions() override { return vr::k_InterfaceVersions; }

    void RunFrame() override {
        if (ctrl_) ctrl_->RunFrameUpdate();
    }

    bool ShouldBlockStandbyMode() override { return false; }
    void EnterStandby() override {}
    void LeaveStandby() override {}

private:
    std::unique_ptr<T8vrHmdDriver> hmd_;
    std::unique_ptr<T8vrControllerDriver> ctrl_;
};

T8vrServerProvider g_provider;

}  // namespace

extern "C" __declspec(dllexport) void* HmdDriverFactory(const char* pInterfaceName, int* pReturnCode) {
    if (pInterfaceName && std::strcmp(pInterfaceName, vr::IServerTrackedDeviceProvider_Version) == 0) {
        if (pReturnCode) *pReturnCode = vr::VRInitError_None;
        return &g_provider;
    }
    if (pReturnCode) *pReturnCode = vr::VRInitError_Init_InterfaceNotFound;
    return nullptr;
}
