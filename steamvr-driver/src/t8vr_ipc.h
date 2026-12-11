#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

static const char* T8VR_POSE_SHM_NAME = "Local\\T8VR_SteamVR_Pose";
static const char* T8VR_FRAME_SHM_NAME = "Local\\T8VR_SteamVR_Frame";
static const char* T8VR_FRAME_EVENT_NAME = "Local\\T8VR_SteamVR_Ready";

static const uint32_t T8VR_SV_POSE_MAGIC = 0x31505653u;   // "SVP1"
static const uint32_t T8VR_SV_FRAME_MAGIC = 0x31465653u;  // "SVF1"

static const uint32_t T8VR_SV_BTN_TRIGGER = (1u << 0);
static const uint32_t T8VR_SV_BTN_GRIP    = (1u << 1);
static const uint32_t T8VR_SV_BTN_SYSTEM  = (1u << 2);
static const uint32_t T8VR_SV_BTN_A       = (1u << 3);
static const uint32_t T8VR_SV_BTN_RECENTER = (1u << 4);

static const uint32_t T8VR_MAX_SBS_W = 2560u;
static const uint32_t T8VR_MAX_SBS_H = 1280u;
static const uint32_t T8VR_SLOT_BYTES = T8VR_MAX_SBS_W * T8VR_MAX_SBS_H * 4u;
static const uint32_t T8VR_FRAME_HEADER_BYTES = 64u;

#pragma pack(push, 1)
typedef struct T8VRSteamVRPoseShm {
    uint32_t magic;
    uint32_t seq;
    float qw;
    float qx;
    float qy;
    float qz;
    uint32_t buttons;
    uint32_t recenter_seq;
    float ipd_m;
    float px;
    float py;
    float pz;
    uint32_t pos_flags;
    uint8_t reserved[12];
} T8VRSteamVRPoseShm;

typedef struct T8VRSteamVRFrameHeader {
    uint32_t magic;
    uint32_t seq;
    uint32_t active_slot;
    uint32_t width;
    uint32_t height;
    uint32_t format;   // 0 = BGRA8, 1 = RGBA8
    uint32_t flags;    // bit 0 = flip_y
    uint64_t timestamp_us;
    uint8_t reserved[28];
} T8VRSteamVRFrameHeader;
#pragma pack(pop)

#ifdef __cplusplus
}
#endif
