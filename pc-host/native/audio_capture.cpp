#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <propsys.h>
#include <wrl/client.h>
#include <wrl/implements.h>

#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>

using Microsoft::WRL::ComPtr;
using Microsoft::WRL::FtmBase;
using Microsoft::WRL::Make;
using Microsoft::WRL::RuntimeClass;
using Microsoft::WRL::RuntimeClassFlags;
using Microsoft::WRL::ClassicCom;

namespace {

constexpr size_t kRingFrames = 16384; // ~341 ms at 48 kHz

inline int16_t float_to_i16(float s) {
    if (s >= 1.0f) return 32767;
    if (s <= -1.0f) return -32767;
    return static_cast<int16_t>(std::lrintf(s * 32767.0f));
}

class ActivateHandler final
    : public RuntimeClass<RuntimeClassFlags<ClassicCom>, FtmBase, IActivateAudioInterfaceCompletionHandler> {
public:
    explicit ActivateHandler(HANDLE evt) : event_(evt) {}

    STDMETHOD(ActivateCompleted)(IActivateAudioInterfaceAsyncOperation* op) override {
        if (op) {
            HRESULT hrAct = E_FAIL;
            ComPtr<IUnknown> unk;
            HRESULT hrRes = op->GetActivateResult(&hrAct, &unk);
            if (SUCCEEDED(hrRes) && SUCCEEDED(hrAct) && unk) {
                hr = unk.As(&client);
            } else {
                hr = FAILED(hrRes) ? hrRes : hrAct;
            }
        }
        SetEvent(event_);
        return S_OK;
    }

    HRESULT hr = E_FAIL;
    ComPtr<IAudioClient> client;

private:
    HANDLE event_;
};

struct WasapiCaptureHandle {
    uint32_t target_pid = 0;
    uint32_t target_rate = 48000;
    uint32_t target_ch = 2;
    std::atomic<bool> stop_flag{false};
    std::atomic<bool> ready{false};
    std::atomic<int32_t> is_process_loopback{0};
    std::atomic<int32_t> last_hr{0};

    std::mutex ring_mtx;
    std::vector<int16_t> ring; // interleaved stereo (kRingFrames * 2)
    size_t ring_write_frame = 0;
    size_t ring_count_frames = 0;

    std::thread worker;
};

void push_frames(WasapiCaptureHandle* h, const int16_t* stereo, size_t nframes) {
    if (!stereo || nframes == 0) return;
    std::lock_guard<std::mutex> lk(h->ring_mtx);
    if (nframes >= kRingFrames) {
        stereo += (nframes - kRingFrames) * 2;
        std::memcpy(h->ring.data(), stereo, kRingFrames * 2 * sizeof(int16_t));
        h->ring_write_frame = 0;
        h->ring_count_frames = kRingFrames;
        return;
    }
    size_t first = std::min(nframes, kRingFrames - h->ring_write_frame);
    std::memcpy(
        h->ring.data() + h->ring_write_frame * 2,
        stereo,
        first * 2 * sizeof(int16_t)
    );
    if (nframes > first) {
        std::memcpy(
            h->ring.data(),
            stereo + first * 2,
            (nframes - first) * 2 * sizeof(int16_t)
        );
    }
    h->ring_write_frame = (h->ring_write_frame + nframes) % kRingFrames;
    h->ring_count_frames = std::min(kRingFrames, h->ring_count_frames + nframes);
}

void convert_and_push(
    WasapiCaptureHandle* h,
    const uint8_t* data,
    UINT32 frames,
    DWORD flags,
    uint32_t src_rate,
    uint16_t src_ch,
    bool src_is_float,
    uint16_t src_bits,
    std::vector<int16_t>& scratch
) {
    if (frames == 0) return;
    if ((flags & AUDCLNT_BUFFERFLAGS_SILENT) || data == nullptr) {
        // Keep output cadence steady with digital zeros matching output rate
        size_t out_frames = (src_rate == h->target_rate)
            ? static_cast<size_t>(frames)
            : std::max<size_t>(1, static_cast<size_t>(
                std::llround(static_cast<double>(frames) * h->target_rate / std::max(1u, src_rate))
            ));
        scratch.assign(out_frames * 2, 0);
        push_frames(h, scratch.data(), out_frames);
        return;
    }

    // First convert src buffer -> interleaved float32 stereo at src_rate
    std::vector<float> src_stereo(frames * 2, 0.0f);
    if (src_is_float && src_bits == 32) {
        const float* fp = reinterpret_cast<const float*>(data);
        for (UINT32 i = 0; i < frames; ++i) {
            const float* row = fp + i * src_ch;
            float l = src_ch >= 1 ? row[0] : 0.0f;
            float r = src_ch >= 2 ? row[1] : l;
            src_stereo[i * 2 + 0] = l;
            src_stereo[i * 2 + 1] = r;
        }
    } else if (!src_is_float && src_bits == 16) {
        const int16_t* ip = reinterpret_cast<const int16_t*>(data);
        constexpr float inv = 1.0f / 32768.0f;
        for (UINT32 i = 0; i < frames; ++i) {
            const int16_t* row = ip + i * src_ch;
            float l = (src_ch >= 1 ? row[0] : 0) * inv;
            float r = (src_ch >= 2 ? row[1] : (src_ch >= 1 ? row[0] : 0)) * inv;
            src_stereo[i * 2 + 0] = l;
            src_stereo[i * 2 + 1] = r;
        }
    } else if (!src_is_float && src_bits == 32) {
        const int32_t* ip = reinterpret_cast<const int32_t*>(data);
        constexpr double inv = 1.0 / 2147483648.0;
        for (UINT32 i = 0; i < frames; ++i) {
            const int32_t* row = ip + i * src_ch;
            float l = static_cast<float>((src_ch >= 1 ? row[0] : 0) * inv);
            float r = static_cast<float>((src_ch >= 2 ? row[1] : (src_ch >= 1 ? row[0] : 0)) * inv);
            src_stereo[i * 2 + 0] = l;
            src_stereo[i * 2 + 1] = r;
        }
    } else {
        return;
    }

    if (src_rate == h->target_rate || src_rate == 0) {
        scratch.resize(frames * 2);
        for (size_t i = 0; i < static_cast<size_t>(frames) * 2; ++i) {
            scratch[i] = float_to_i16(src_stereo[i]);
        }
        push_frames(h, scratch.data(), frames);
        return;
    }

    // Linear resample to target_rate (used only if AUTOCONVERTPCM was unavailable)
    const double ratio = static_cast<double>(src_rate) / static_cast<double>(h->target_rate);
    const size_t out_frames = std::max<size_t>(1, static_cast<size_t>(std::llround(static_cast<double>(frames) / ratio)));
    scratch.resize(out_frames * 2);
    for (size_t o = 0; o < out_frames; ++o) {
        double src_pos = o * ratio;
        size_t i0 = std::min<size_t>(static_cast<size_t>(src_pos), frames - 1);
        size_t i1 = std::min<size_t>(i0 + 1, frames - 1);
        float frac = static_cast<float>(src_pos - static_cast<double>(i0));
        float l = src_stereo[i0 * 2 + 0] * (1.0f - frac) + src_stereo[i1 * 2 + 0] * frac;
        float r = src_stereo[i0 * 2 + 1] * (1.0f - frac) + src_stereo[i1 * 2 + 1] * frac;
        scratch[o * 2 + 0] = float_to_i16(l);
        scratch[o * 2 + 1] = float_to_i16(r);
    }
    push_frames(h, scratch.data(), out_frames);
}

bool try_activate_process_loopback(uint32_t pid, ComPtr<IAudioClient>& out_client, HRESULT& out_hr) {
    AUDIOCLIENT_ACTIVATION_PARAMS params = {};
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.TargetProcessId = pid;
    params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;

    PROPVARIANT activateParams = {};
    activateParams.vt = VT_BLOB;
    activateParams.blob.cbSize = sizeof(params);
    activateParams.blob.pBlobData = reinterpret_cast<BYTE*>(&params);

    HANDLE evt = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!evt) {
        out_hr = HRESULT_FROM_WIN32(GetLastError());
        return false;
    }

    auto handler = Make<ActivateHandler>(evt);
    ComPtr<IActivateAudioInterfaceAsyncOperation> op;
    HRESULT hr = ActivateAudioInterfaceAsync(
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        __uuidof(IAudioClient),
        &activateParams,
        handler.Get(),
        &op
    );
    if (FAILED(hr)) {
        CloseHandle(evt);
        out_hr = hr;
        return false;
    }

    DWORD waitRes = WaitForSingleObject(evt, 2500);
    CloseHandle(evt);
    if (waitRes != WAIT_OBJECT_0) {
        out_hr = HRESULT_FROM_WIN32(ERROR_TIMEOUT);
        return false;
    }
    out_hr = handler->hr;
    if (FAILED(handler->hr) || !handler->client) {
        return false;
    }
    out_client = handler->client;
    return true;
}

bool try_activate_default_loopback(ComPtr<IAudioClient>& out_client, HRESULT& out_hr) {
    ComPtr<IMMDeviceEnumerator> enumerator;
    HRESULT hr = CoCreateInstance(
        __uuidof(MMDeviceEnumerator),
        nullptr,
        CLSCTX_ALL,
        __uuidof(IMMDeviceEnumerator),
        reinterpret_cast<void**>(enumerator.GetAddressOf())
    );
    if (FAILED(hr)) {
        out_hr = hr;
        return false;
    }

    ComPtr<IMMDevice> device;
    hr = enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &device);
    if (FAILED(hr) || !device) {
        out_hr = FAILED(hr) ? hr : E_FAIL;
        return false;
    }

    hr = device->Activate(
        __uuidof(IAudioClient),
        CLSCTX_ALL,
        nullptr,
        reinterpret_cast<void**>(out_client.GetAddressOf())
    );
    out_hr = hr;
    return SUCCEEDED(hr) && out_client;
}

void capture_thread_main(WasapiCaptureHandle* h, uint32_t allow_fallback) {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const bool com_init = SUCCEEDED(hr);

    ComPtr<IAudioClient> client;
    bool proc_mode = false;
    HRESULT hr_act = S_OK;

    if (h->target_pid > 0) {
        if (try_activate_process_loopback(h->target_pid, client, hr_act)) {
            proc_mode = true;
            h->is_process_loopback.store(1);
        } else if (allow_fallback) {
            try_activate_default_loopback(client, hr_act);
        }
    } else {
        try_activate_default_loopback(client, hr_act);
    }

    if (!client) {
        h->last_hr.store(static_cast<int32_t>(hr_act));
        h->ready.store(true);
        if (com_init) CoUninitialize();
        return;
    }

    WAVEFORMATEX req_wfx = {};
    req_wfx.wFormatTag = WAVE_FORMAT_PCM;
    req_wfx.nChannels = static_cast<WORD>(h->target_ch);
    req_wfx.nSamplesPerSec = h->target_rate;
    req_wfx.wBitsPerSample = 16;
    req_wfx.nBlockAlign = req_wfx.nChannels * (req_wfx.wBitsPerSample / 8);
    req_wfx.nAvgBytesPerSec = req_wfx.nSamplesPerSec * req_wfx.nBlockAlign;

    uint32_t src_rate = h->target_rate;
    uint16_t src_ch = static_cast<uint16_t>(h->target_ch);
    bool src_is_float = false;
    uint16_t src_bits = 16;

    DWORD stream_flags = AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
    hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, stream_flags, 200000, 0, &req_wfx, nullptr);

    if (FAILED(hr) && !proc_mode) {
        WAVEFORMATEX* mix_wfx = nullptr;
        if (SUCCEEDED(client->GetMixFormat(&mix_wfx)) && mix_wfx) {
            hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 200000, 0, mix_wfx, nullptr);
            if (SUCCEEDED(hr)) {
                src_rate = mix_wfx->nSamplesPerSec;
                src_ch = mix_wfx->nChannels;
                src_bits = mix_wfx->wBitsPerSample;
                if (mix_wfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) {
                    src_is_float = true;
                } else if (mix_wfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE && mix_wfx->cbSize >= 22) {
                    const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(mix_wfx);
                    src_is_float = (IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) != 0);
                }
            }
            CoTaskMemFree(mix_wfx);
        }
    } else if (FAILED(hr) && proc_mode) {
        // Retry process loopback with IEEE_FLOAT if PCM16 wasn't accepted
        WAVEFORMATEX flt_wfx = {};
        flt_wfx.wFormatTag = WAVE_FORMAT_IEEE_FLOAT;
        flt_wfx.nChannels = 2;
        flt_wfx.nSamplesPerSec = h->target_rate;
        flt_wfx.wBitsPerSample = 32;
        flt_wfx.nBlockAlign = 8;
        flt_wfx.nAvgBytesPerSec = h->target_rate * 8;
        hr = client->Initialize(
            AUDCLNT_SHAREMODE_SHARED,
            AUDCLNT_STREAMFLAGS_LOOPBACK,
            200000,
            0,
            &flt_wfx,
            nullptr
        );
        if (SUCCEEDED(hr)) {
            src_rate = h->target_rate;
            src_ch = 2;
            src_is_float = true;
            src_bits = 32;
        }
    }

    if (FAILED(hr)) {
        h->last_hr.store(static_cast<int32_t>(hr));
        h->ready.store(true);
        if (com_init) CoUninitialize();
        return;
    }

    ComPtr<IAudioCaptureClient> cap;
    hr = client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(cap.GetAddressOf()));
    if (FAILED(hr) || !cap) {
        h->last_hr.store(static_cast<int32_t>(hr));
        h->ready.store(true);
        if (com_init) CoUninitialize();
        return;
    }

    hr = client->Start();
    if (FAILED(hr)) {
        h->last_hr.store(static_cast<int32_t>(hr));
        h->ready.store(true);
        if (com_init) CoUninitialize();
        return;
    }

    h->last_hr.store(0);
    h->ready.store(true);

    std::vector<int16_t> scratch;
    while (!h->stop_flag.load(std::memory_order_relaxed)) {
        UINT32 pkt_frames = 0;
        hr = cap->GetNextPacketSize(&pkt_frames);
        if (FAILED(hr)) break;
        if (pkt_frames == 0) {
            Sleep(5);
            continue;
        }
        while (pkt_frames > 0 && !h->stop_flag.load(std::memory_order_relaxed)) {
            BYTE* data = nullptr;
            UINT32 num_frames = 0;
            DWORD buf_flags = 0;
            hr = cap->GetBuffer(&data, &num_frames, &buf_flags, nullptr, nullptr);
            if (FAILED(hr)) break;
            if (num_frames > 0) {
                convert_and_push(h, data, num_frames, buf_flags, src_rate, src_ch, src_is_float, src_bits, scratch);
            }
            cap->ReleaseBuffer(num_frames);
            if (FAILED(cap->GetNextPacketSize(&pkt_frames))) {
                pkt_frames = 0;
            }
        }
    }

    client->Stop();
    if (com_init) CoUninitialize();
}

// Standard IMA-ADPCM tables (shared with Android Kotlin decoder)
constexpr int kImaIndexTable[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8
};

constexpr int kImaStepTable[89] = {
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767
};

inline uint8_t ima_encode_sample(int32_t sample, int32_t& predictor, int32_t& index) {
    int32_t step = kImaStepTable[index];
    int32_t diff = sample - predictor;
    uint8_t nibble = 0;
    if (diff < 0) {
        nibble = 8;
        diff = -diff;
    }
    int32_t delta = step >> 3;
    if (diff >= step) { nibble |= 4; diff -= step; delta += step; }
    if (diff >= (step >> 1)) { nibble |= 2; diff -= (step >> 1); delta += (step >> 1); }
    if (diff >= (step >> 2)) { nibble |= 1; delta += (step >> 2); }
    if (nibble & 8) predictor -= delta;
    else predictor += delta;
    if (predictor > 32767) predictor = 32767;
    else if (predictor < -32768) predictor = -32768;
    index += kImaIndexTable[nibble & 0xF];
    if (index < 0) index = 0;
    else if (index > 88) index = 88;
    return nibble & 0xF;
}

} // namespace

extern "C" {

__declspec(dllexport) void* __cdecl t8_audio_create(
    uint32_t target_pid,
    uint32_t target_rate,
    uint32_t target_ch,
    uint32_t allow_fallback
) {
    auto* h = new WasapiCaptureHandle();
    h->target_pid = target_pid;
    h->target_rate = target_rate ? target_rate : 48000;
    h->target_ch = target_ch ? target_ch : 2;
    h->ring.assign(kRingFrames * 2, 0);
    h->worker = std::thread(capture_thread_main, h, allow_fallback);

    // Wait briefly until WASAPI initialization finishes
    for (int i = 0; i < 300 && !h->ready.load(std::memory_order_acquire); ++i) {
        Sleep(10);
    }
    if (h->last_hr.load() != 0) {
        h->stop_flag.store(true);
        if (h->worker.joinable()) h->worker.join();
        delete h;
        return nullptr;
    }
    return h;
}

__declspec(dllexport) int32_t __cdecl t8_audio_is_process_loopback(void* handle) {
    if (!handle) return 0;
    return static_cast<WasapiCaptureHandle*>(handle)->is_process_loopback.load();
}

__declspec(dllexport) int32_t __cdecl t8_audio_read(
    void* handle,
    int16_t* out_pcm,
    uint32_t max_frames,
    uint32_t* out_frames
) {
    if (!handle || !out_pcm || !out_frames) return -1;
    auto* h = static_cast<WasapiCaptureHandle*>(handle);
    std::lock_guard<std::mutex> lk(h->ring_mtx);
    size_t avail = h->ring_count_frames;
    size_t to_read = std::min<size_t>(avail, max_frames);
    if (to_read == 0) {
        *out_frames = 0;
        return 0;
    }
    size_t start = (h->ring_write_frame + kRingFrames - avail) % kRingFrames;
    size_t first = std::min(to_read, kRingFrames - start);
    std::memcpy(out_pcm, h->ring.data() + start * 2, first * 2 * sizeof(int16_t));
    if (to_read > first) {
        std::memcpy(
            out_pcm + first * 2,
            h->ring.data(),
            (to_read - first) * 2 * sizeof(int16_t)
        );
    }
    h->ring_count_frames -= to_read;
    *out_frames = static_cast<uint32_t>(to_read);
    return 0;
}

__declspec(dllexport) void __cdecl t8_audio_destroy(void* handle) {
    if (!handle) return;
    auto* h = static_cast<WasapiCaptureHandle*>(handle);
    h->stop_flag.store(true);
    if (h->worker.joinable()) {
        h->worker.join();
    }
    delete h;
}

// Encodes interleaved stereo S16 (num_frames * 2 samples) into packed stereo IMA-ADPCM:
// [L_pred:i16][L_idx:u8][0][R_pred:i16][R_idx:u8][0] followed by paired nibbles:
// each byte holds (L_nibble | (R_nibble << 4)) for frame i.
// Returns total encoded byte count = 8 + num_frames.
__declspec(dllexport) int32_t __cdecl t8_adpcm_encode_stereo(
    const int16_t* pcm,
    int32_t num_frames,
    uint8_t* out_buf
) {
    if (!pcm || !out_buf || num_frames <= 0) return 0;
    int32_t lp = pcm[0];
    int32_t li = 0;
    int32_t rp = pcm[1];
    int32_t ri = 0;

    // Choose initial index close to first step delta for frame 0->1
    if (num_frames > 1) {
        int32_t dl = std::abs(static_cast<int32_t>(pcm[2]) - lp);
        int32_t dr = std::abs(static_cast<int32_t>(pcm[3]) - rp);
        while (li < 88 && kImaStepTable[li] < dl) ++li;
        while (ri < 88 && kImaStepTable[ri] < dr) ++ri;
    }

    int16_t lp16 = static_cast<int16_t>(lp);
    int16_t rp16 = static_cast<int16_t>(rp);
    std::memcpy(out_buf + 0, &lp16, 2);
    out_buf[2] = static_cast<uint8_t>(li);
    out_buf[3] = 0;
    std::memcpy(out_buf + 4, &rp16, 2);
    out_buf[6] = static_cast<uint8_t>(ri);
    out_buf[7] = 0;

    // Frame 0 uses predictor directly so decoder outputs frame 0 followed by frames 1..N-1.
    // Wait: simpler & uniform for arbitrary frame counts: first frame = predictor, nibbles encode frames 1..N-1?
    // Or simpler: encode ALL frames 0..N-1 into N bytes (byte i = L_nib | (R_nib << 4)) starting from frame 0 predictor=pcm[0]!
    // Let's keep all N bytes so even N=960 produces 8 + 960 = 968 bytes!
    for (int32_t i = 0; i < num_frames; ++i) {
        uint8_t ln = ima_encode_sample(pcm[i * 2 + 0], lp, li);
        uint8_t rn = ima_encode_sample(pcm[i * 2 + 1], rp, ri);
        out_buf[8 + i] = static_cast<uint8_t>((ln & 0xF) | ((rn & 0xF) << 4));
    }
    return 8 + num_frames;
}

} // extern "C"
