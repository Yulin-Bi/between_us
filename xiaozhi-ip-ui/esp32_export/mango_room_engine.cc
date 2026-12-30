#include "mango_room_engine.h"
#include "mango_room_assets.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>

#define TAG "MangoRoom"

namespace {

constexpr float kOx2x = 80.0f;
constexpr float kOy2x = 38.0f;
constexpr float kSx2x = 12.0f;
constexpr float kSy2x = 6.0f;

constexpr float kPi = 3.14159265f;

// Exact RGB565 helper (little-endian native RGB565 matching LVGL 9 + esp_lvgl_port swap_bytes=1)
inline uint16_t Rgb565(uint8_t r, uint8_t g, uint8_t b) {
    return static_cast<uint16_t>(((r & 0xF8u) << 8) | ((g & 0xFCu) << 3) | (b >> 3));
}

inline void Unpack565(uint16_t c, uint8_t& r, uint8_t& g, uint8_t& b) {
    r = static_cast<uint8_t>((c >> 8) & 0xF8u);
    g = static_cast<uint8_t>((c >> 3) & 0xFCu);
    b = static_cast<uint8_t>((c << 3) & 0xF8u);
    r |= r >> 5;
    g |= g >> 6;
    b |= b >> 5;
}

inline uint16_t Blend565Rgb(uint16_t dst, uint8_t sr, uint8_t sg, uint8_t sb, uint8_t a) {
    if (a == 0) return dst;
    if (a >= 250) return Rgb565(sr, sg, sb);
    uint8_t dr, dg, db;
    Unpack565(dst, dr, dg, db);
    const uint16_t inv = static_cast<uint16_t>(255 - a);
    const uint8_t r = static_cast<uint8_t>((sr * a + dr * inv) >> 8);
    const uint8_t g = static_cast<uint8_t>((sg * a + dg * inv) >> 8);
    const uint8_t b = static_cast<uint8_t>((sb * a + db * inv) >> 8);
    return Rgb565(r, g, b);
}

inline uint16_t Blend565(uint16_t dst, uint16_t src, uint8_t a) {
    if (a == 0) return dst;
    if (a >= 250) return src;
    uint8_t sr, sg, sb;
    Unpack565(src, sr, sg, sb);
    return Blend565Rgb(dst, sr, sg, sb, a);
}

// Tint modes matching HTML prototype: 0=day, 1=night-dim, 2=night-lamp, 3=dusk, 4=rain
inline uint16_t ApplyTint565(uint16_t c, uint8_t tint_mode) {
    if (tint_mode == 0) return c;
    uint8_t r, g, b;
    Unpack565(c, r, g, b);
    int nr = r, ng = g, nb = b;
    if (tint_mode == 1) {         // night-dim (cozy warm night)
        nr = (r * 224) >> 8;
        ng = (g * 212) >> 8;
        nb = (b * 194) >> 8;
    } else if (tint_mode == 2) {  // night-lamp (warm golden desk lamp)
        nr = (r * 252) >> 8;
        ng = (g * 238) >> 8;
        nb = (b * 208) >> 8;
    } else if (tint_mode == 3) {  // dusk
        nr = (r * 250) >> 8;
        ng = (g * 234) >> 8;
        nb = (b * 210) >> 8;
    } else if (tint_mode == 4) {  // rain
        nr = (r * 234) >> 8;
        ng = (g * 238) >> 8;
        nb = (b * 244) >> 8;
    }
    return Rgb565(static_cast<uint8_t>(std::min(255, nr)),
                  static_cast<uint8_t>(std::min(255, ng)),
                  static_cast<uint8_t>(std::min(255, nb)));
}

inline float Hypot2(float dx, float dy) {
    return std::sqrt(dx * dx + dy * dy);
}

struct SpotDef {
    float gx, gy, gz;
};

constexpr SpotDef kSpotChairSeat     = {1.12f, 2.74f, 8.0f};
constexpr SpotDef kSpotDeskEntry     = {1.42f, 4.72f, 0.0f};
constexpr SpotDef kSpotArmchairEntry = {5.35f, 5.20f, 0.0f};
constexpr SpotDef kSpotArmchairStand = {4.84f, 5.18f, 0.0f};
constexpr SpotDef kSpotArmchairSeat  = {6.18f, 5.38f, 13.0f};
constexpr SpotDef kSpotRugWest       = {3.10f, 4.80f, 0.0f};
constexpr SpotDef kSpotRugCuddleM    = {3.35f, 5.05f, 0.0f};
constexpr SpotDef kSpotRugCuddleC    = {4.10f, 5.00f, 0.0f};
constexpr SpotDef kSpotBedSit        = {4.30f, 1.32f, 19.0f};
constexpr SpotDef kSpotBedEdge       = {4.30f, 2.15f, 10.0f};
constexpr SpotDef kSpotBedSide       = {4.35f, 2.68f, 0.0f};
constexpr SpotDef kSpotBedPillow     = {4.02f, 1.24f, 19.0f};

struct CatSpotInfo {
    float gx, gy, gz;
    bool has_entry;
    float ex, ey, ez;
    bool eating;
    bool has_fixed_depth;
    float fixed_depth;
    int facing;
};

const CatSpotInfo kCatSpotTable[] = {
    {0, 0, 0, false, 0, 0, 0, false, false, 0.0f, 1},                                    // None
    {2.64f, 2.08f, 23.0f, true, 3.22f, 2.35f, 0.0f, false, true, 5.45f, -1},             // DeskCorner
    {3.65f, 5.15f, 0.0f, false, 0, 0, 0, false, false, 0.0f, 1},                         // RugSunny
    {6.18f, 5.36f, 15.0f, true, 5.35f, 5.20f, 0.0f, false, true, 12.2f, -1},             // Armchair
    {6.91f, 3.30f, 28.0f, true, 6.15f, 3.45f, 0.0f, false, true, 13.5f, -1},             // CatTree
    {5.48f, 1.28f, 19.0f, true, 4.35f, 2.68f, 0.0f, false, true, 6.60f, -1},             // BedFoot
    {5.42f, 3.22f, 0.0f, false, 0, 0, 0, true, false, 0.0f, 1},                          // CatBowls
};

struct StarDef {
    float u, v, phase;
};

constexpr StarDef kStars[7] = {
    {0.14f, 0.18f, 0.3f}, {0.30f, 0.26f, 1.4f}, {0.46f, 0.14f, 2.2f},
    {0.62f, 0.22f, 0.8f}, {0.80f, 0.30f, 2.9f}, {0.22f, 0.40f, 1.9f},
    {0.54f, 0.38f, 1.1f},
};

}  // namespace

MangoRoomEngine::MangoRoomEngine() = default;

MangoRoomEngine::~MangoRoomEngine() {
    if (buf_) {
        heap_caps_free(buf_);
        buf_ = nullptr;
    }
    if (out_buf_) {
        heap_caps_free(out_buf_);
        out_buf_ = nullptr;
    }
}

uint32_t MangoRoomEngine::RandU32() {
    rng_state_ ^= rng_state_ << 13;
    rng_state_ ^= rng_state_ >> 17;
    rng_state_ ^= rng_state_ << 5;
    return rng_state_;
}

float MangoRoomEngine::Rand01() {
    return static_cast<float>(RandU32() & 0xFFFFu) / 65536.0f;
}

void MangoRoomEngine::IsoToBuf(float gx, float gy, float gz, float& out_x, float& out_y) {
    out_x = kOx2x + (gx - gy) * kSx2x;
    out_y = kOy2x + (gx + gy) * kSy2x - gz * 0.5f;
}

void MangoRoomEngine::IsoToScreen320(float gx, float gy, float gz, float& out_x, float& out_y) {
    out_x = 160.0f + (gx - gy) * 24.0f;
    out_y = 76.0f + (gx + gy) * 12.0f - gz;
}

bool MangoRoomEngine::Init() {
    if (!buf_) {
        buf_ = static_cast<uint16_t*>(heap_caps_malloc(kBufW * kBufH * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    }
    if (!out_buf_) {
        out_buf_ = static_cast<uint16_t*>(heap_caps_malloc(kOutW * kOutH * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    }
    if (!buf_ || !out_buf_) {
        ESP_LOGE(TAG, "Failed to allocate PSRAM framebuffers");
        return false;
    }
    std::memset(buf_, 0, kBufW * kBufH * sizeof(uint16_t));
    std::memset(out_buf_, 0, kOutW * kOutH * sizeof(uint16_t));

    // Initial actors
    last_effective_activity_ = GetEffectiveActivity();
    if (last_effective_activity_ == MangoActivity::Sleep) {
        mango_.gx = kSpotBedPillow.gx; mango_.gy = kSpotBedPillow.gy; mango_.gz = kSpotBedPillow.gz;
        mango_state_ = MangoActorState::Sleeping;
    } else if (last_effective_activity_ == MangoActivity::Play) {
        mango_.gx = kSpotArmchairSeat.gx; mango_.gy = kSpotArmchairSeat.gy; mango_.gz = kSpotArmchairSeat.gz;
        mango_state_ = MangoActorState::ArmchairTv;
        mango_.facing = -1;
    } else {
        mango_.gx = kSpotChairSeat.gx; mango_.gy = kSpotChairSeat.gy; mango_.gz = kSpotChairSeat.gz;
        mango_state_ = MangoActorState::Studying;
        mango_.facing = 1;
    }
    mango_.speed = 2.15f;
    mango_.path_len = 0;

    static const CatSpotKey kInitSpots[] = {
        CatSpotKey::DeskCorner, CatSpotKey::RugSunny, CatSpotKey::CatTree, CatSpotKey::BedFoot
    };
    cat_spot_ = kInitSpots[RandU32() % 4];
    const auto& cs = kCatSpotTable[static_cast<int>(cat_spot_)];
    cat_.gx = cs.gx; cat_.gy = cs.gy; cat_.gz = cs.gz;
    cat_.facing = cs.facing;
    cat_.speed = 2.35f;
    cat_.path_len = 0;
    cat_state_ = cs.eating ? CatActorState::Eating : CatActorState::Napping;
    cat_spot_timer_ = 45.0f + Rand01() * 35.0f;

    Render();
    return true;
}

MangoTimeMode MangoRoomEngine::GetEffectiveTimeMode() const {
    if (time_override_ != MangoTimeMode::Auto) {
        return time_override_;
    }
    time_t now = std::time(nullptr);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    if (tm_now.tm_year < 2025 - 1900) {
        return MangoTimeMode::Day;  // Graceful daytime before OTA server_time arrives
    }
    const int mins = tm_now.tm_hour * 60 + tm_now.tm_min;
    if (mins >= 19 * 60 + 30 || mins < 6 * 60) {
        return MangoTimeMode::Night;
    }
    if (mins >= 17 * 60) {
        return MangoTimeMode::Dusk;
    }
    return MangoTimeMode::Day;
}

MangoActivity MangoRoomEngine::GetEffectiveActivity() const {
    if (activity_override_ != MangoActivity::Auto) {
        return activity_override_;
    }
    time_t now = std::time(nullptr);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    if (tm_now.tm_year < 2025 - 1900) {
        return MangoActivity::Study;
    }
    const int mins = tm_now.tm_hour * 60 + tm_now.tm_min;
    if (mins >= 23 * 60 || mins < 7 * 60 + 30) {
        return MangoActivity::Sleep;
    }
    if ((mins >= 12 * 60 && mins < 14 * 60) || mins >= 18 * 60) {
        return MangoActivity::Play;
    }
    return MangoActivity::Study;
}

void MangoRoomEngine::SetTimeModeOverride(MangoTimeMode mode) {
    time_override_ = mode;
}

void MangoRoomEngine::SetWeather(MangoWeather weather, int temp_c, bool manual_override) {
    if (manual_override) {
        weather_override_active_ = true;
        weather_override_ = weather;
    } else {
        live_weather_ = weather;
        live_temp_c_ = temp_c;
        has_live_weather_ = true;
    }
}

void MangoRoomEngine::ClearWeatherOverride() {
    weather_override_active_ = false;
}

void MangoRoomEngine::SetActivityOverride(MangoActivity act) {
    activity_override_ = act;
    mango_return_to_armchair_ = false;
    const MangoActivity eff = GetEffectiveActivity();
    last_effective_activity_ = eff;
    SendActorsToActivity(eff);
}

void MangoRoomEngine::SetMouthSpeaking(bool streaming_text) {
    mouth_streaming_ = streaming_text;
}

void MangoRoomEngine::SetChatState(MangoChatState state) {
    const bool entering = (state != MangoChatState::Idle);
    const bool in_armchair = (mango_state_ == MangoActorState::ArmchairTv) ||
                             (Hypot2(mango_.gx - kSpotArmchairSeat.gx, mango_.gy - kSpotArmchairSeat.gy) < 0.48f);
    if (entering && in_armchair) {
        // Step smoothly off the TV armchair onto the rug to face the user and answer!
        mango_return_to_armchair_ = true;
        mango_.speed = 3.8f;
        mango_.path_len = 0;
        PushPath(mango_, {kSpotArmchairEntry.gx, kSpotArmchairEntry.gy, kSpotArmchairEntry.gz});
        PushPath(mango_, {kSpotArmchairStand.gx, kSpotArmchairStand.gy, kSpotArmchairStand.gz});
        mango_state_ = MangoActorState::Walking;
    } else if (!entering && mango_return_to_armchair_) {
        mango_return_to_armchair_ = false;
        mango_.speed = 2.15f;
        if (GetEffectiveActivity() == MangoActivity::Play && play_is_tv_) {
            RouteMango({kSpotArmchairSeat.gx, kSpotArmchairSeat.gy, kSpotArmchairSeat.gz});
        }
    }
    chat_state_ = state;
    if (state == MangoChatState::Idle) {
        mouth_streaming_ = false;
    }
}

void MangoRoomEngine::PushPath(Actor& a, const IsoPt& pt) {
    if (a.path_len < 6) {
        a.path[a.path_len++] = pt;
    }
}

void MangoRoomEngine::BuildFloorPath(Actor& a, float from_gx, float from_gy, const IsoPt& dest) {
    a.path_len = 0;
    const bool in_chair = (from_gx < 1.6f && from_gy < 4.2f);
    const bool in_arm = (from_gx > 5.7f && from_gy > 4.8f);
    const bool to_chair = (dest.gx < 1.6f && dest.gy < 4.2f);
    const bool to_arm = (dest.gx > 5.7f && dest.gy > 4.8f);
    if (in_chair && !to_chair) {
        PushPath(a, {kSpotDeskEntry.gx, kSpotDeskEntry.gy, kSpotDeskEntry.gz});
        PushPath(a, {kSpotRugWest.gx, kSpotRugWest.gy, kSpotRugWest.gz});
    }
    if (in_arm && !to_arm) {
        PushPath(a, {kSpotArmchairEntry.gx, kSpotArmchairEntry.gy, kSpotArmchairEntry.gz});
    }
    if (to_chair && !in_chair) {
        PushPath(a, {kSpotRugWest.gx, kSpotRugWest.gy, kSpotRugWest.gz});
        PushPath(a, {kSpotDeskEntry.gx, kSpotDeskEntry.gy, kSpotDeskEntry.gz});
    }
    if (to_arm && !in_arm) {
        PushPath(a, {kSpotArmchairEntry.gx, kSpotArmchairEntry.gy, kSpotArmchairEntry.gz});
    }
    PushPath(a, dest);
}

void MangoRoomEngine::RouteMango(const IsoPt& dest) {
    const bool to_bed = (dest.gx > 3.1f && dest.gy < 2.2f);
    const bool on_bed = (mango_state_ == MangoActorState::Sleeping ||
                         mango_state_ == MangoActorState::BedWake ||
                         mango_state_ == MangoActorState::BedSitEdge ||
                         mango_state_ == MangoActorState::BedSitEdgeEnter ||
                         (mango_.gx > 3.1f && mango_.gy < 2.2f));

    if (on_bed && to_bed) {
        mango_has_pending_dest_ = false;
        mango_pending_bed_enter_ = false;
        if (mango_state_ != MangoActorState::Sleeping) {
            mango_.gx = kSpotBedPillow.gx; mango_.gy = kSpotBedPillow.gy; mango_.gz = kSpotBedPillow.gz;
            mango_.path_len = 0;
            mango_state_ = MangoActorState::Sleeping;
        }
        return;
    }
    if (on_bed && !to_bed) {
        mango_pending_bed_enter_ = false;
        mango_has_pending_dest_ = true;
        mango_pending_dest_ = dest;
        mango_.path_len = 0;
        if (mango_state_ == MangoActorState::BedSitEdge) {
            mango_bed_timer_ = std::min(mango_bed_timer_, 0.35f);
        } else {
            mango_.gx = kSpotBedPillow.gx; mango_.gy = kSpotBedPillow.gy; mango_.gz = kSpotBedPillow.gz;
            mango_state_ = MangoActorState::BedWake;
            mango_bed_timer_ = 0.45f;
        }
        return;
    }
    if (!on_bed && to_bed) {
        mango_has_pending_dest_ = false;
        mango_pending_bed_enter_ = true;
        if (Hypot2(kSpotBedSide.gx - mango_.gx, kSpotBedSide.gy - mango_.gy) < 0.22f) {
            mango_.gx = kSpotBedEdge.gx; mango_.gy = kSpotBedEdge.gy; mango_.gz = kSpotBedEdge.gz;
            mango_.path_len = 0;
            mango_state_ = MangoActorState::BedSitEdgeEnter;
            mango_bed_timer_ = 0.42f;
            mango_pending_bed_enter_ = false;
        } else {
            BuildFloorPath(mango_, mango_.gx, mango_.gy, {kSpotBedSide.gx, kSpotBedSide.gy, kSpotBedSide.gz});
            mango_state_ = MangoActorState::Walking;
        }
        return;
    }
    mango_has_pending_dest_ = false;
    mango_pending_bed_enter_ = false;

    if (Hypot2(dest.gx - mango_.gx, dest.gy - mango_.gy) < 0.15f) {
        mango_.gx = dest.gx; mango_.gy = dest.gy; mango_.gz = dest.gz;
        mango_.path_len = 0;
        return;
    }
    BuildFloorPath(mango_, mango_.gx, mango_.gy, dest);
    mango_state_ = MangoActorState::Walking;
}

void MangoRoomEngine::RouteCatToSpot(CatSpotKey key) {
    if (key == CatSpotKey::None) return;
    const auto& dest = kCatSpotTable[static_cast<int>(key)];
    const auto& prev = kCatSpotTable[static_cast<int>(cat_spot_)];
    cat_.path_len = 0;
    if (cat_.gz > 2.0f && prev.has_entry && cat_spot_ != key) {
        PushPath(cat_, {prev.ex, prev.ey, prev.ez});
    }
    if (dest.has_entry && (cat_spot_ != key || Hypot2(dest.gx - cat_.gx, dest.gy - cat_.gy) > 0.35f)) {
        PushPath(cat_, {dest.ex, dest.ey, dest.ez});
    }
    PushPath(cat_, {dest.gx, dest.gy, dest.gz});
    cat_spot_ = key;
    cat_spot_timer_ = (key == CatSpotKey::CatBowls) ? (6.0f + Rand01() * 3.0f) : (45.0f + Rand01() * 35.0f);
    if (Hypot2(dest.gx - cat_.gx, dest.gy - cat_.gy) < 0.18f && std::fabs(dest.gz - cat_.gz) < 3.0f) {
        cat_.gx = dest.gx; cat_.gy = dest.gy; cat_.gz = dest.gz;
        cat_.path_len = 0;
        cat_state_ = dest.eating ? CatActorState::Eating : CatActorState::Napping;
        cat_.facing = dest.facing;
    } else {
        cat_state_ = CatActorState::Walking;
    }
}

void MangoRoomEngine::PickRandomCatSpot(const CatSpotKey* pool, int count) {
    CatSpotKey choices[8];
    int n = 0;
    for (int i = 0; i < count && n < 8; ++i) {
        if (pool[i] != cat_spot_) {
            choices[n++] = pool[i];
        }
    }
    CatSpotKey picked = (n > 0) ? choices[RandU32() % n] : pool[0];
    RouteCatToSpot(picked);
}

void MangoRoomEngine::RouteCatOffPerchTo(const IsoPt& dest) {
    const auto& prev = kCatSpotTable[static_cast<int>(cat_spot_)];
    cat_.path_len = 0;
    if (cat_.gz > 2.0f && prev.has_entry) {
        PushPath(cat_, {prev.ex, prev.ey, prev.ez});
    }
    PushPath(cat_, dest);
    cat_spot_ = CatSpotKey::None;
    cat_state_ = CatActorState::Walking;
}

void MangoRoomEngine::EnterPlayPhase(bool tv_phase) {
    play_is_tv_ = tv_phase;
    play_phase_timer_ = 14.0f;
    mango_.speed = 2.15f;
    if (tv_phase) {
        RouteMango({kSpotArmchairSeat.gx, kSpotArmchairSeat.gy, kSpotArmchairSeat.gz});
        if (cat_spot_ == CatSpotKey::None || cat_spot_ == CatSpotKey::Armchair) {
            static const CatSpotKey kTvPool[] = {
                CatSpotKey::RugSunny, CatSpotKey::DeskCorner, CatSpotKey::CatTree, CatSpotKey::BedFoot
            };
            PickRandomCatSpot(kTvPool, 4);
        }
    } else {
        RouteMango({kSpotRugCuddleM.gx, kSpotRugCuddleM.gy, kSpotRugCuddleM.gz});
        RouteCatOffPerchTo({kSpotRugCuddleC.gx, kSpotRugCuddleC.gy, kSpotRugCuddleC.gz});
    }
}

void MangoRoomEngine::SendActorsToActivity(MangoActivity act) {
    mango_.speed = 2.15f;
    if (act == MangoActivity::Study) {
        RouteMango({kSpotChairSeat.gx, kSpotChairSeat.gy, kSpotChairSeat.gz});
        static const CatSpotKey kStudyPool[] = {
            CatSpotKey::DeskCorner, CatSpotKey::RugSunny, CatSpotKey::Armchair,
            CatSpotKey::CatTree, CatSpotKey::BedFoot, CatSpotKey::CatBowls
        };
        PickRandomCatSpot(kStudyPool, 6);
    } else if (act == MangoActivity::Play) {
        const bool next_tv = !(play_is_tv_ && mango_state_ == MangoActorState::ArmchairTv);
        EnterPlayPhase(next_tv);
    } else {
        RouteMango({kSpotBedPillow.gx, kSpotBedPillow.gy, kSpotBedPillow.gz});
        static const CatSpotKey kSleepPool[] = {
            CatSpotKey::BedFoot, CatSpotKey::BedFoot, CatSpotKey::Armchair,
            CatSpotKey::CatTree, CatSpotKey::DeskCorner
        };
        PickRandomCatSpot(kSleepPool, 5);
    }
}

bool MangoRoomEngine::AdvancePath(Actor& a, float dt) {
    if (a.path_len <= 0) return false;
    const IsoPt& tgt = a.path[0];
    const float dx = tgt.gx - a.gx;
    const float dy = tgt.gy - a.gy;
    const float dz = tgt.gz - a.gz;
    const float dist = Hypot2(dx, dy);
    if (dist < 0.08f) {
        a.gx = tgt.gx; a.gy = tgt.gy; a.gz = tgt.gz;
        for (int i = 1; i < a.path_len; ++i) {
            a.path[i - 1] = a.path[i];
        }
        a.path_len--;
        return a.path_len > 0;
    }
    const float step = std::min(dist, a.speed * dt);
    const float frac = step / dist;
    a.gx += dx * frac;
    a.gy += dy * frac;
    a.gz += dz * std::min(1.0f, frac * 1.4f);
    const float screen_dx = dx - dy;
    if (std::fabs(screen_dx) > 0.05f) {
        a.facing = screen_dx > 0.0f ? 1 : -1;
    }
    a.stride_dist += step * 22.0f;
    return true;
}

void MangoRoomEngine::Tick(float dt) {
    if (dt < 0.001f) dt = 0.001f;
    if (dt > 0.12f) dt = 0.12f;
    elapsed_sec_ += dt;

    const bool active_chat = (chat_state_ != MangoChatState::Idle);
    const MangoActivity act = GetEffectiveActivity();
    if (!active_chat && act != last_effective_activity_) {
        last_effective_activity_ = act;
        SendActorsToActivity(act);
    }

    if (active_chat) {
        if (mango_.path_len > 0) {
            if (AdvancePath(mango_, dt)) {
                mango_state_ = MangoActorState::Walking;
            } else {
                mango_state_ = MangoActorState::RugTalk;
                mango_.speed = 2.15f;
            }
        }
        float mx, my, cx, cy;
        IsoToBuf(mango_.gx, mango_.gy, mango_.gz, mx, my);
        IsoToBuf(cat_.gx, cat_.gy, cat_.gz, cx, cy);
        cat_.facing = (mx >= cx) ? 1 : -1;
        return;
    }

    if (act == MangoActivity::Play) {
        play_phase_timer_ -= dt;
        if (play_phase_timer_ <= 0.0f) {
            EnterPlayPhase(!play_is_tv_);
        }
    }

    // Mango state machine (with bed wake -> sit edge -> step down choreography)
    if (mango_state_ == MangoActorState::BedWake) {
        mango_bed_timer_ -= dt;
        if (mango_bed_timer_ <= 0.0f) {
            mango_.gx = kSpotBedEdge.gx; mango_.gy = kSpotBedEdge.gy; mango_.gz = kSpotBedEdge.gz;
            mango_state_ = MangoActorState::BedSitEdge;
            mango_bed_timer_ = 0.45f;
        }
    } else if (mango_state_ == MangoActorState::BedSitEdge) {
        mango_bed_timer_ -= dt;
        if (mango_bed_timer_ <= 0.0f) {
            mango_.gx = kSpotBedSide.gx; mango_.gy = kSpotBedSide.gy; mango_.gz = 0.0f;
            IsoPt dest = mango_has_pending_dest_ ? mango_pending_dest_ : IsoPt{kSpotRugWest.gx, kSpotRugWest.gy, 0.0f};
            mango_has_pending_dest_ = false;
            BuildFloorPath(mango_, mango_.gx, mango_.gy, dest);
            mango_state_ = MangoActorState::Walking;
        }
    } else if (mango_state_ == MangoActorState::BedSitEdgeEnter) {
        mango_bed_timer_ -= dt;
        if (mango_bed_timer_ <= 0.0f) {
            mango_.gx = kSpotBedPillow.gx; mango_.gy = kSpotBedPillow.gy; mango_.gz = kSpotBedPillow.gz;
            mango_state_ = MangoActorState::Sleeping;
        }
    } else {
        if (AdvancePath(mango_, dt)) {
            mango_state_ = MangoActorState::Walking;
        } else if (mango_pending_bed_enter_ && mango_state_ == MangoActorState::Walking) {
            mango_pending_bed_enter_ = false;
            mango_.gx = kSpotBedEdge.gx; mango_.gy = kSpotBedEdge.gy; mango_.gz = kSpotBedEdge.gz;
            mango_state_ = MangoActorState::BedSitEdgeEnter;
            mango_bed_timer_ = 0.42f;
        } else if (act == MangoActivity::Study && Hypot2(mango_.gx - kSpotChairSeat.gx, mango_.gy - kSpotChairSeat.gy) < 0.25f) {
            mango_state_ = MangoActorState::Studying;
            mango_.facing = 1;
        } else if (act == MangoActivity::Sleep && Hypot2(mango_.gx - kSpotBedPillow.gx, mango_.gy - kSpotBedPillow.gy) < 0.35f) {
            mango_state_ = MangoActorState::Sleeping;
        } else if (act == MangoActivity::Play) {
            if (play_is_tv_ && Hypot2(mango_.gx - kSpotArmchairSeat.gx, mango_.gy - kSpotArmchairSeat.gy) < 0.35f) {
                mango_state_ = MangoActorState::ArmchairTv;
                mango_.facing = -1;
            } else {
                mango_state_ = MangoActorState::RugCuddle;
                mango_.facing = 1;
            }
        }
    }

    // Kitten autonomous routine
    if (AdvancePath(cat_, dt)) {
        cat_state_ = CatActorState::Walking;
    } else if (act == MangoActivity::Play && !play_is_tv_) {
        cat_state_ = CatActorState::RugCuddle;
    } else {
        static const CatSpotKey kStudyPool[] = {
            CatSpotKey::DeskCorner, CatSpotKey::RugSunny, CatSpotKey::Armchair,
            CatSpotKey::CatTree, CatSpotKey::BedFoot, CatSpotKey::CatBowls
        };
        static const CatSpotKey kTvPool[] = {
            CatSpotKey::RugSunny, CatSpotKey::DeskCorner, CatSpotKey::CatTree, CatSpotKey::BedFoot
        };
        static const CatSpotKey kSleepPool[] = {
            CatSpotKey::BedFoot, CatSpotKey::BedFoot, CatSpotKey::Armchair,
            CatSpotKey::CatTree, CatSpotKey::DeskCorner
        };
        if (cat_spot_ != CatSpotKey::None && !(act == MangoActivity::Play && cat_spot_ == CatSpotKey::Armchair)) {
            const auto& cs = kCatSpotTable[static_cast<int>(cat_spot_)];
            cat_state_ = cs.eating ? CatActorState::Eating : CatActorState::Napping;
            cat_.facing = cs.facing;
            cat_spot_timer_ -= dt;
            if (cat_spot_timer_ <= 0.0f) {
                if (act == MangoActivity::Sleep) PickRandomCatSpot(kSleepPool, 5);
                else if (act == MangoActivity::Play) PickRandomCatSpot(kTvPool, 4);
                else PickRandomCatSpot(kStudyPool, 6);
            }
        } else {
            if (act == MangoActivity::Sleep) PickRandomCatSpot(kSleepPool, 5);
            else if (act == MangoActivity::Play) PickRandomCatSpot(kTvPool, 4);
            else PickRandomCatSpot(kStudyPool, 6);
        }
    }
}

MangoRoomEngine::MangoActorState MangoRoomEngine::EffectiveMangoPose() const {
    const bool active_chat = (chat_state_ != MangoChatState::Idle);
    if (mango_state_ == MangoActorState::BedWake) return MangoActorState::BedWake;
    if (mango_state_ == MangoActorState::BedSitEdge || mango_state_ == MangoActorState::BedSitEdgeEnter) {
        return MangoActorState::BedSitEdge;
    }
    if (mango_state_ == MangoActorState::Studying ||
        (active_chat && Hypot2(mango_.gx - kSpotChairSeat.gx, mango_.gy - kSpotChairSeat.gy) < 0.35f)) {
        return MangoActorState::Studying;
    }
    if (mango_state_ == MangoActorState::ArmchairTv ||
        (active_chat && mango_.path_len == 0 && Hypot2(mango_.gx - kSpotArmchairSeat.gx, mango_.gy - kSpotArmchairSeat.gy) < 0.45f)) {
        return MangoActorState::ArmchairTv;
    }
    if (mango_state_ == MangoActorState::Sleeping ||
        (active_chat && Hypot2(mango_.gx - kSpotBedPillow.gx, mango_.gy - kSpotBedPillow.gy) < 0.45f)) {
        return MangoActorState::Sleeping;
    }
    return mango_state_;
}

void MangoRoomEngine::GetMangoSprite(const void*& spr_out, bool& flip_out) const {
    const bool active_chat = (chat_state_ != MangoChatState::Idle);
    const auto pose = EffectiveMangoPose();
    flip_out = false;

    static const mango_layer_t* kWalks[4] = {&kSprMangoWalk0, &kSprMangoWalk1, &kSprMangoWalk2, &kSprMangoWalk3};
    if (active_chat && mango_.path_len > 0) {
        const int idx = static_cast<int>(mango_.stride_dist / 7.0f) & 3;
        spr_out = kWalks[idx];
        flip_out = (mango_.facing < 0);
        return;
    }

    const bool seated = (pose == MangoActorState::Studying || pose == MangoActorState::RugCuddle ||
                         pose == MangoActorState::BedSitEdge || pose == MangoActorState::Sleeping ||
                         pose == MangoActorState::BedWake);
    if (active_chat) {
        if (chat_state_ == MangoChatState::Listening) {
            spr_out = seated ? &kSprMangoSitListen : &kSprMangoListen;
            return;
        }
        if (chat_state_ == MangoChatState::Thinking) {
            spr_out = seated ? &kSprMangoSitIdle : &kSprMangoWalk1;
            return;
        }
        if (chat_state_ == MangoChatState::Happy) {
            const bool happy = (static_cast<int>(elapsed_sec_ * 3.5f) % 2) == 0;
            spr_out = seated ? (happy ? &kSprMangoSitHappy : &kSprMangoSitTalk)
                             : (happy ? &kSprMangoHappy : &kSprMangoTalkOpen);
            return;
        }
        // Speaking or Care: natural mouth flap while speaking
        const bool mouth_open = mouth_streaming_
            ? ((static_cast<int>(elapsed_sec_ * 7.5f) % 2) == 0)
            : ((static_cast<int>(elapsed_sec_ * 2.0f) % 4) == 0);
        spr_out = seated ? (mouth_open ? &kSprMangoSitTalk : &kSprMangoSitIdle)
                         : (mouth_open ? &kSprMangoTalkOpen : &kSprMangoWalk1);
        return;
    }

    if (pose == MangoActorState::BedWake || pose == MangoActorState::BedSitEdge) {
        spr_out = &kSprMangoSitIdle;
        return;
    }
    if (mango_state_ == MangoActorState::Walking) {
        const int idx = static_cast<int>(mango_.stride_dist / 7.0f) & 3;
        spr_out = kWalks[idx];
        flip_out = (mango_.facing < 0);
        return;
    }
    if (mango_state_ == MangoActorState::Studying) {
        spr_out = ((static_cast<int>(elapsed_sec_ * 2.4f) % 2) == 0) ? &kSprMangoSitStudy0 : &kSprMangoSitStudy1;
        return;
    }
    if (mango_state_ == MangoActorState::ArmchairTv) {
        // 3/4 Back-Left view sitting snugly inside the -gx armchair facing straight at the CRT TV!
        spr_out = &kSprMangoSitTv;
        return;
    }
    if (mango_state_ == MangoActorState::RugCuddle) {
        const bool smile = (static_cast<int>(elapsed_sec_ * 0.65f) % 3) == 0;
        spr_out = smile ? &kSprMangoSitSmile : &kSprMangoSitIdle;
        return;
    }
    if (mango_state_ == MangoActorState::Sleeping) {
        spr_out = &kSprMangoSleepBed;
        return;
    }
    spr_out = &kSprMangoWalk1;
    flip_out = (mango_.facing < 0);
}

void MangoRoomEngine::GetCatSprite(const void*& spr_out, bool& flip_out) const {
    const bool active_chat = (chat_state_ != MangoChatState::Idle);
    if (active_chat) {
        spr_out = &kSprCatAlert;
        flip_out = (cat_.facing > 0);
        return;
    }
    static const mango_layer_t* kCatWalks[4] = {&kSprCatWalk0, &kSprCatWalk1, &kSprCatWalk2, &kSprCatWalk3};
    if (cat_state_ == CatActorState::Walking) {
        const int idx = static_cast<int>(cat_.stride_dist / 6.0f) & 3;
        spr_out = kCatWalks[idx];
        flip_out = (cat_.facing < 0);
        return;
    }
    if (cat_state_ == CatActorState::Napping || cat_state_ == CatActorState::RugCuddle) {
        spr_out = &kSprCatNap;
        flip_out = false;
        return;
    }
    spr_out = &kSprCatAlert;
    flip_out = (cat_.facing > 0);
}

// =========================================================================
// SOFTWARE 160x120 PIXEL RASTERIZER
// =========================================================================
inline void MangoRoomEngine::PutPx(int x, int y, uint16_t rgb565) {
    if (static_cast<unsigned>(x) < kBufW && static_cast<unsigned>(y) < kBufH) {
        buf_[y * kBufW + x] = rgb565;
    }
}

inline void MangoRoomEngine::BlendPx(int x, int y, uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    if (static_cast<unsigned>(x) < kBufW && static_cast<unsigned>(y) < kBufH) {
        uint16_t& dst = buf_[y * kBufW + x];
        dst = Blend565Rgb(dst, r, g, b, a);
    }
}

void MangoRoomEngine::FillRect(int x, int y, int w, int h, uint16_t rgb565) {
    int x0 = std::max(0, x);
    int y0 = std::max(0, y);
    int x1 = std::min(kBufW, x + w);
    int y1 = std::min(kBufH, y + h);
    for (int py = y0; py < y1; ++py) {
        uint16_t* row = buf_ + py * kBufW;
        for (int px = x0; px < x1; ++px) {
            row[px] = rgb565;
        }
    }
}

void MangoRoomEngine::FillEllipseAlpha(float cx, float cy, float rx, float ry, uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    int x0 = std::max(0, static_cast<int>(std::floor(cx - rx)));
    int x1 = std::min(kBufW - 1, static_cast<int>(std::ceil(cx + rx)));
    int y0 = std::max(0, static_cast<int>(std::floor(cy - ry)));
    int y1 = std::min(kBufH - 1, static_cast<int>(std::ceil(cy + ry)));
    const float inv_rx2 = 1.0f / (rx * rx + 0.01f);
    const float inv_ry2 = 1.0f / (ry * ry + 0.01f);
    for (int y = y0; y <= y1; ++y) {
        float dy = (y + 0.5f) - cy;
        float dy2 = dy * dy * inv_ry2;
        uint16_t* row = buf_ + y * kBufW;
        for (int x = x0; x <= x1; ++x) {
            float dx = (x + 0.5f) - cx;
            if (dx * dx * inv_rx2 + dy2 <= 1.0f) {
                row[x] = Blend565Rgb(row[x], r, g, b, a);
            }
        }
    }
}

void MangoRoomEngine::FillQuadAlpha(const float xs[4], const float ys[4], uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    float min_y = ys[0], max_y = ys[0];
    for (int i = 1; i < 4; ++i) {
        if (ys[i] < min_y) min_y = ys[i];
        if (ys[i] > max_y) max_y = ys[i];
    }
    int y0 = std::max(0, static_cast<int>(std::floor(min_y)));
    int y1 = std::min(kBufH - 1, static_cast<int>(std::ceil(max_y)));
    for (int y = y0; y <= y1; ++y) {
        float py = y + 0.5f;
        float hits[4];
        int nh = 0;
        for (int i = 0; i < 4; ++i) {
            int j = (i + 1) & 3;
            float ay = ys[i], by = ys[j];
            if ((ay <= py && by > py) || (by <= py && ay > py)) {
                hits[nh++] = xs[i] + (py - ay) * (xs[j] - xs[i]) / (by - ay);
            }
        }
        if (nh >= 2) {
            for (int i = 1; i < nh; ++i) {
                float key = hits[i];
                int j = i - 1;
                while (j >= 0 && hits[j] > key) {
                    hits[j + 1] = hits[j];
                    --j;
                }
                hits[j + 1] = key;
            }
            int x0 = std::max(0, static_cast<int>(std::ceil(hits[0] - 0.5f)));
            int x1 = std::min(kBufW - 1, static_cast<int>(std::floor(hits[nh - 1] - 0.5f)));
            uint16_t* row = buf_ + y * kBufW;
            for (int x = x0; x <= x1; ++x) {
                row[x] = Blend565Rgb(row[x], r, g, b, a);
            }
        }
    }
}

void MangoRoomEngine::AddRadialGlow(float cx, float cy, float radius, uint8_t r, uint8_t g, uint8_t b, uint8_t peak_a) {
    int x0 = std::max(0, static_cast<int>(std::floor(cx - radius)));
    int x1 = std::min(kBufW - 1, static_cast<int>(std::ceil(cx + radius)));
    int y0 = std::max(0, static_cast<int>(std::floor(cy - radius)));
    int y1 = std::min(kBufH - 1, static_cast<int>(std::ceil(cy + radius)));
    const float r2 = radius * radius;
    const float inv_r2 = 1.0f / (r2 + 0.01f);
    for (int y = y0; y <= y1; ++y) {
        float dy = (y + 0.5f) - cy;
        float dy2 = dy * dy;
        uint16_t* row = buf_ + y * kBufW;
        for (int x = x0; x <= x1; ++x) {
            float dx = (x + 0.5f) - cx;
            float d2 = dx * dx + dy2;
            if (d2 < r2) {
                float fall = 1.0f - d2 * inv_r2;
                uint8_t a = static_cast<uint8_t>(peak_a * fall * fall);
                if (a > 2) {
                    row[x] = Blend565Rgb(row[x], r, g, b, a);
                }
            }
        }
    }
}

void MangoRoomEngine::DrawWindowSky() {
    // Window lives cleanly behind transparent cutout in kLayerRoomDay/Night: gy=[1.10..4.20], gz=[27..73]
    // Bounding box in 160x120 is x=[26..72], y=[6..52]
    const auto tm = GetEffectiveTimeMode();
    const auto wx = GetEffectiveWeather();
    const bool is_night = (tm == MangoTimeMode::Night);
    const bool is_dusk = (tm == MangoTimeMode::Dusk);

    uint8_t top_r, top_g, top_b, bot_r, bot_g, bot_b;
    if (is_night) {
        top_r = 16; top_g = 27; top_b = 50;
        bot_r = 45; bot_g = 73; bot_b = 112;
    } else if (is_dusk) {
        top_r = 78; top_g = 77; top_b = 124;
        bot_r = 252; bot_g = 224; bot_b = 164;
    } else if (wx == MangoWeather::Rain) {
        top_r = 102; top_g = 126; top_b = 146;
        bot_r = 178; bot_g = 194; bot_b = 206;
    } else if (wx == MangoWeather::Snow) {
        top_r = 139; top_g = 163; top_b = 183;
        bot_r = 226; bot_g = 236; bot_b = 242;
    } else if (wx == MangoWeather::Cloudy) {
        top_r = 140; top_g = 174; top_b = 196;
        bot_r = 224; bot_g = 235; bot_b = 239;
    } else {
        top_r = 106; top_g = 192; top_b = 234;
        bot_r = 229; bot_g = 246; bot_b = 250;
    }

    for (int y = 6; y <= 54; ++y) {
        float t = std::clamp((y - 6) / 48.0f, 0.0f, 1.0f);
        uint16_t col = Rgb565(
            static_cast<uint8_t>(top_r + (bot_r - top_r) * t),
            static_cast<uint8_t>(top_g + (bot_g - top_g) * t),
            static_cast<uint8_t>(top_b + (bot_b - top_b) * t));
        uint16_t* row = buf_ + y * kBufW;
        for (int x = 26; x <= 72; ++x) {
            row[x] = col;
        }
    }

    auto win_pt = [](float u, float v, float& px, float& py) {
        float gy = 4.20f + (1.10f - 4.20f) * u;
        float gz = 73.0f + (27.0f - 73.0f) * v;
        IsoToBuf(0.0f, gy, gz, px, py);
    };

    const float frame = elapsed_sec_ * 10.0f;

    if (is_night) {
        for (const auto& s : kStars) {
            float sx, sy;
            win_pt(s.u, s.v, sx, sy);
            bool br = std::sin(frame * 0.32f + s.phase) > 0.05f;
            PutPx(static_cast<int>(std::lround(sx)), static_cast<int>(std::lround(sy)),
                  br ? Rgb565(255, 245, 194) : Rgb565(109, 137, 176));
        }
        float mx, my;
        win_pt(0.70f, 0.24f, mx, my);
        int ix = static_cast<int>(std::lround(mx));
        int iy = static_cast<int>(std::lround(my));
        uint16_t mc = Rgb565(252, 232, 155);
        PutPx(ix + 1, iy, mc); PutPx(ix + 2, iy, mc);
        PutPx(ix, iy + 1, mc); PutPx(ix + 1, iy + 1, mc);
        PutPx(ix + 1, iy + 2, mc); PutPx(ix + 2, iy + 2, mc);
    } else if (is_dusk) {
        float sx, sy;
        win_pt(0.52f, 0.62f, sx, sy);
        int ix = static_cast<int>(std::lround(sx));
        int iy = static_cast<int>(std::lround(sy));
        FillRect(ix - 3, iy - 2, 6, 5, Rgb565(255, 231, 166));
        FillRect(ix - 2, iy - 3, 4, 6, Rgb565(255, 244, 204));
    } else if (wx == MangoWeather::Sunny) {
        float sx, sy;
        win_pt(0.24f, 0.22f, sx, sy);
        int ix = static_cast<int>(std::lround(sx));
        int iy = static_cast<int>(std::lround(sy));
        FillRect(ix - 2, iy - 2, 5, 5, Rgb565(255, 240, 166));
        FillRect(ix - 1, iy - 1, 3, 3, Rgb565(255, 253, 240));
    }

    if (!is_night) {
        float drift = std::fmod(frame * 0.012f, 1.3f);
        uint16_t ccol = (wx == MangoWeather::Rain) ? Rgb565(114, 134, 151)
                      : (wx == MangoWeather::Cloudy) ? Rgb565(240, 245, 247)
                      : is_dusk ? Rgb565(249, 202, 174)
                                : Rgb565(255, 255, 255);
        auto draw_cloud = [&](float u0, float v0, int w) {
            float u = std::fmod(u0 + drift, 1.3f) - 0.15f;
            float cx, cy;
            win_pt(u, v0, cx, cy);
            int ix = static_cast<int>(std::lround(cx));
            int iy = static_cast<int>(std::lround(cy));
            FillRect(ix - w / 2 + 1, iy - 2, w - 2, 2, ccol);
            FillRect(ix - w / 2, iy - 1, w, 2, ccol);
        };
        draw_cloud(0.20f, 0.30f, 8);
        draw_cloud(0.65f, 0.42f, 7);
        if (wx != MangoWeather::Sunny) draw_cloud(0.42f, 0.22f, 9);
    }

    // Distant rolling hills
    uint8_t hr, hg, hb;
    if (is_night) { hr = 28; hg = 46; hb = 63; }
    else if (is_dusk) { hr = 107; hg = 87; hb = 106; }
    else if (wx == MangoWeather::Snow) { hr = 202; hg = 217; hb = 227; }
    else { hr = 139; hg = 180; hb = 147; }
    float qx[4], qy[4];
    win_pt(0.0f, 0.70f, qx[0], qy[0]);
    win_pt(1.0f, 0.64f, qx[1], qy[1]);
    win_pt(1.0f, 1.0f, qx[2], qy[2]);
    win_pt(0.0f, 1.0f, qx[3], qy[3]);
    FillQuadAlpha(qx, qy, hr, hg, hb, 255);

    if (is_night || is_dusk) {
        static const float kTownU[5] = {0.18f, 0.30f, 0.46f, 0.62f, 0.76f};
        for (int i = 0; i < 5; ++i) {
            float tx, ty;
            win_pt(kTownU[i], 0.76f + (i % 2) * 0.05f, tx, ty);
            bool tw = ((static_cast<int>(frame) + i * 3) % 14) == 0;
            PutPx(static_cast<int>(std::lround(tx)), static_cast<int>(std::lround(ty)),
                  tw ? Rgb565(255, 244, 194) : Rgb565(245, 190, 98));
        }
    }

    if (wx == MangoWeather::Rain) {
        uint16_t rc = is_night ? Rgb565(155, 198, 235) : Rgb565(228, 244, 252);
        for (int i = 0; i < 18; ++i) {
            float u0 = std::fmod(i * 0.19f, 1.0f);
            float v0 = std::fmod(i * 0.27f, 1.0f);
            float spd = 0.95f + (i % 3) * 0.28f;
            float u = std::fmod(u0 - elapsed_sec_ * spd * 0.18f, 1.0f);
            if (u < 0.0f) u += 1.0f;
            float v = std::fmod(v0 + elapsed_sec_ * spd * 0.85f, 1.0f);
            float rx, ry;
            win_pt(u, v, rx, ry);
            int ix = static_cast<int>(std::lround(rx));
            int iy = static_cast<int>(std::lround(ry));
            PutPx(ix, iy, rc);
            PutPx(ix, iy + 1, rc);
            PutPx(ix - 1, iy + 2, rc);
        }
    } else if (wx == MangoWeather::Snow) {
        uint16_t sc = Rgb565(255, 255, 255);
        for (int i = 0; i < 18; ++i) {
            float u0 = std::fmod(i * 0.23f, 1.0f);
            float v0 = std::fmod(i * 0.31f, 1.0f);
            float spd = 0.22f + (i % 3) * 0.08f;
            float u = std::fmod(u0 + std::sin(elapsed_sec_ * 1.4f + i * 0.7f) * 0.04f, 1.0f);
            if (u < 0.0f) u += 1.0f;
            float v = std::fmod(v0 + elapsed_sec_ * spd, 1.0f);
            float sx, sy;
            win_pt(u, v, sx, sy);
            PutPx(static_cast<int>(std::lround(sx)), static_cast<int>(std::lround(sy)), sc);
        }
    }
}

void MangoRoomEngine::BlitLayer(const void* layer_ptr, int y_off, uint8_t global_alpha) {
    const auto* layer = static_cast<const mango_layer_t*>(layer_ptr);
    const int ox = layer->ox;
    const int oy = layer->oy + y_off;
    const int w = layer->w;
    const int h = layer->h;
    const uint16_t* rgb = layer->rgb565;
    const uint8_t* alpha = layer->alpha;

    for (int y = 0; y < h; ++y) {
        int dy = oy + y;
        if (static_cast<unsigned>(dy) >= kBufH) continue;
        uint16_t* dst_row = buf_ + dy * kBufW;
        const uint16_t* src_row = rgb + y * w;
        if (alpha == nullptr) {
            if (global_alpha >= 250) {
                for (int x = 0; x < w; ++x) {
                    int dx = ox + x;
                    if (static_cast<unsigned>(dx) >= kBufW) continue;
                    uint16_t px = src_row[x];
                    if (px != MANGO_COLOR_KEY) {
                        dst_row[dx] = px;
                    }
                }
            } else {
                for (int x = 0; x < w; ++x) {
                    int dx = ox + x;
                    if (static_cast<unsigned>(dx) >= kBufW) continue;
                    uint16_t px = src_row[x];
                    if (px != MANGO_COLOR_KEY) {
                        dst_row[dx] = Blend565(dst_row[dx], px, global_alpha);
                    }
                }
            }
        } else {
            const uint8_t* a_row = alpha + y * w;
            for (int x = 0; x < w; ++x) {
                uint8_t a = a_row[x];
                if (a == 0) continue;
                int dx = ox + x;
                if (static_cast<unsigned>(dx) >= kBufW) continue;
                if (global_alpha < 250) {
                    a = static_cast<uint8_t>((a * global_alpha) >> 8);
                }
                if (a >= 250) {
                    dst_row[dx] = src_row[x];
                } else if (a > 0) {
                    dst_row[dx] = Blend565(dst_row[dx], src_row[x], a);
                }
            }
        }
    }
}

void MangoRoomEngine::BlitLayerBlend(const void* day_ptr, const void* night_ptr, bool is_night, bool is_dusk, int y_off) {
    if (is_night) {
        BlitLayer(night_ptr, y_off, 255);
    } else {
        BlitLayer(day_ptr, y_off, 255);
        if (is_dusk) {
            BlitLayer(night_ptr, y_off, 108);  // 42% dusk blend
        }
    }
}

void MangoRoomEngine::BlendRoomLayers(bool is_night, bool is_dusk, MangoWeather wx) {
    BlitLayerBlend(&kLayerRoomDay, &kLayerRoomNight, is_night, is_dusk, 0);
    if (is_dusk) {
        for (int i = 0; i < kBufW * kBufH; ++i) {
            buf_[i] = Blend565Rgb(buf_[i], 240, 148, 92, 33);
        }
    } else if (!is_night && wx == MangoWeather::Rain) {
        for (int i = 0; i < kBufW * kBufH; ++i) {
            buf_[i] = Blend565Rgb(buf_[i], 62, 82, 102, 34);
        }
    } else if (!is_night && wx == MangoWeather::Snow) {
        for (int i = 0; i < kBufW * kBufH; ++i) {
            buf_[i] = Blend565Rgb(buf_[i], 130, 160, 188, 20);
        }
    }
}

void MangoRoomEngine::DrawSpriteAnchored(const void* spr_ptr, int foot_x, int foot_y, bool flip_x, uint8_t tint_mode) {
    if (!spr_ptr) return;
    const auto* spr = static_cast<const mango_layer_t*>(spr_ptr);
    const int draw_x = foot_x - spr->full_w / 2;
    const int draw_y = foot_y - spr->full_h;
    const int w = spr->w;
    const int h = spr->h;
    const uint16_t* rgb = spr->rgb565;

    for (int y = 0; y < h; ++y) {
        int dy = draw_y + spr->oy + y;
        if (static_cast<unsigned>(dy) >= kBufH) continue;
        uint16_t* dst_row = buf_ + dy * kBufW;
        const uint16_t* src_row = rgb + y * w;
        for (int x = 0; x < w; ++x) {
            uint16_t px = src_row[x];
            if (px == MANGO_COLOR_KEY) continue;
            int sx = spr->ox + x;
            int dx = flip_x ? (draw_x + (spr->full_w - 1 - sx)) : (draw_x + sx);
            if (static_cast<unsigned>(dx) < kBufW) {
                dst_row[dx] = ApplyTint565(px, tint_mode);
            }
        }
    }
}

void MangoRoomEngine::DrawPixelZ(int x, int y, uint16_t col) {
    PutPx(x, y, col); PutPx(x + 1, y, col); PutPx(x + 2, y, col);
    PutPx(x + 1, y + 1, col);
    PutPx(x, y + 2, col); PutPx(x + 1, y + 2, col); PutPx(x + 2, y + 2, col);
}

void MangoRoomEngine::DrawPixelHeart(int x, int y) {
    uint16_t r = Rgb565(240, 125, 107);
    PutPx(x, y, r); PutPx(x + 2, y, r);
    PutPx(x, y + 1, r); PutPx(x + 1, y + 1, r); PutPx(x + 2, y + 1, r);
    PutPx(x + 1, y + 2, r);
}

void MangoRoomEngine::DrawPixelSparkle(int x, int y, uint16_t col) {
    PutPx(x, y - 1, col); PutPx(x, y + 1, col);
    PutPx(x - 1, y, col); PutPx(x + 1, y, col);
    PutPx(x, y, Rgb565(255, 253, 240));
}

void MangoRoomEngine::DrawMusicNote(int x, int y, uint16_t col) {
    PutPx(x, y, col);
    PutPx(x + 1, y - 2, col); PutPx(x + 1, y - 1, col); PutPx(x + 1, y, col);
    PutPx(x + 2, y - 2, col); PutPx(x + 3, y - 2, col);
    PutPx(x + 3, y - 1, col); PutPx(x + 3, y, col);
}

void MangoRoomEngine::Render() {
    if (!buf_ || !out_buf_) return;

    const auto tm = GetEffectiveTimeMode();
    const auto wx = GetEffectiveWeather();
    const auto act = GetEffectiveActivity();
    const bool is_night = (tm == MangoTimeMode::Night);
    const bool is_dusk = (tm == MangoTimeMode::Dusk);
    const bool is_rain_snow = (!is_night && !is_dusk && (wx == MangoWeather::Rain || wx == MangoWeather::Snow));
    const bool lamp_on = is_night || is_dusk || is_rain_snow;
    const bool active_chat = (chat_state_ != MangoChatState::Idle);
    const uint8_t tint_desk = is_night ? 2 : is_dusk ? 3 : (is_rain_snow ? 4 : 0);
    const uint8_t tint_room = is_night ? 1 : is_dusk ? 3 : (is_rain_snow ? 4 : 0);

    // 1. Live Outdoor Weather Sky
    DrawWindowSky();

    // 2. Full-bleed pre-baked isometric room base
    BlendRoomLayers(is_night, is_dusk, wx);

    // 3. Warm diagonal sunbeam across oak floorboards (Sunny / Dusk)
    if (!is_night && (wx == MangoWeather::Sunny || is_dusk)) {
        float sx[4], sy[4];
        IsoToBuf(0.0f, 1.3f, 28.0f, sx[0], sy[0]);
        IsoToBuf(0.0f, 4.0f, 28.0f, sx[1], sy[1]);
        IsoToBuf(4.2f, 5.4f, 0.0f, sx[2], sy[2]);
        IsoToBuf(2.0f, 2.7f, 0.0f, sx[3], sy[3]);
        if (is_dusk) FillQuadAlpha(sx, sy, 255, 190, 118, 42);
        else FillQuadAlpha(sx, sy, 255, 248, 204, 44);
    }

    // 4. Warm multi-lamp ambient lighting (sconce + fairy lights + backlit bookcase)
    if (lamp_on) {
        float lx, ly;
        IsoToBuf(0.42f, 0.04f, 60.0f, lx, ly);
        AddRadialGlow(lx, ly + 2.0f, is_night ? 28.0f : 20.0f, 255, 224, 134, is_night ? 132 : 82);
    }
    if (is_night || is_dusk) {
        static const float kFairyX[5] = {1.8f, 2.55f, 3.3f, 4.05f, 4.75f};
        for (int i = 0; i < 5; ++i) {
            float fx, fy;
            IsoToBuf(kFairyX[i], 0.42f, 53.0f, fx, fy);
            float g = 0.24f + std::sin(elapsed_sec_ * 2.5f + i * 1.3f) * 0.07f;
            AddRadialGlow(fx, fy, 8.0f, 255, 226, 138, static_cast<uint8_t>((is_night ? g + 0.28f : g) * 255.0f));
            PutPx(static_cast<int>(std::lround(fx)), static_cast<int>(std::lround(fy)), Rgb565(255, 244, 184));
        }
        float bx, by;
        IsoToBuf(7.05f, 1.15f, 24.0f, bx, by);
        AddRadialGlow(bx - 4.0f, by + 4.0f, 34.0f, 255, 206, 116, is_night ? 72 : 36);
    }

    // Live Animated Retro CRT TV Screen when Mango watches TV!
    const bool tv_on = (mango_state_ == MangoActorState::ArmchairTv) || (act == MangoActivity::Play && play_is_tv_);
    if (tv_on) {
        const int scene_idx = static_cast<int>(elapsed_sec_ * 0.45f) % 3;
        static const uint8_t kSkyR[3] = {138, 247, 174};
        static const uint8_t kSkyG[3] = {218, 196, 230};
        static const uint8_t kSkyB[3] = {242, 150, 194};
        static const uint8_t kGndR[3] = {108, 139, 232};
        static const uint8_t kGndG[3] = {168, 110, 154};
        static const uint8_t kGndB[3] = {118, 140, 126};
        float tx[4], ty[4];
        IsoToBuf(0.84f, 5.01f, 32.5f, tx[0], ty[0]);
        IsoToBuf(0.84f, 5.65f, 32.5f, tx[1], ty[1]);
        IsoToBuf(0.84f, 5.65f, 21.5f, tx[2], ty[2]);
        IsoToBuf(0.84f, 5.01f, 21.5f, tx[3], ty[3]);
        FillQuadAlpha(tx, ty, kSkyR[scene_idx], kSkyG[scene_idx], kSkyB[scene_idx], 255);

        float gx[4], gy[4];
        IsoToBuf(0.84f, 5.01f, 25.5f, gx[0], gy[0]);
        IsoToBuf(0.84f, 5.65f, 25.5f, gx[1], gy[1]);
        gx[2] = tx[2]; gy[2] = ty[2];
        gx[3] = tx[3]; gy[3] = ty[3];
        FillQuadAlpha(gx, gy, kGndR[scene_idx], kGndG[scene_idx], kGndB[scene_idx], 255);

        float tv_u = 0.25f + std::fmod(elapsed_sec_ * 0.25f, 0.55f);
        float spx, spy;
        IsoToBuf(0.84f, 5.01f + tv_u * 0.64f, 27.0f + std::sin(elapsed_sec_ * 4.0f) * 1.4f, spx, spy);
        FillRect(static_cast<int>(std::lround(spx)) - 1, static_cast<int>(std::lround(spy)) - 1, 2, 2, Rgb565(255, 249, 230));

        // Seamless soft CRT TV ambient glow spilling across the floorboards!
        float tcx, tcy;
        IsoToBuf(0.95f, 5.35f, 26.0f, tcx, tcy);
        float pulse = 0.04f * std::sin(elapsed_sec_ * 7.5f);
        float base_a = (is_night ? 0.34f : is_dusk ? 0.22f : 0.14f) + pulse;
        AddRadialGlow(tcx + 9.0f, tcy + 4.0f, 32.0f, 176, 232, 242, static_cast<uint8_t>(std::clamp(base_a, 0.0f, 0.5f) * 255.0f));
    }

    // 5. True 3D Z-Sorted Queue (Desk=5.0, Quilt=6.1, Mango, Kitten, Fg=13.0)
    const auto m_pose = EffectiveMangoPose();
    const bool is_bed_chat_sit = active_chat && (m_pose == MangoActorState::Sleeping || m_pose == MangoActorState::BedWake);
    const bool is_bed_edge_sit = (m_pose == MangoActorState::BedSitEdge);
    const float m_depth = (is_bed_chat_sit || is_bed_edge_sit) ? 6.50f
                        : (m_pose == MangoActorState::Sleeping || m_pose == MangoActorState::BedWake) ? 5.25f
                        : (m_pose == MangoActorState::ArmchairTv) ? 12.2f
                        : (mango_.gx + mango_.gy);

    float c_depth = cat_.gx + cat_.gy;
    bool cat_on_spot = false;
    if (cat_spot_ != CatSpotKey::None) {
        const auto& cs = kCatSpotTable[static_cast<int>(cat_spot_)];
        if (Hypot2(cat_.gx - cs.gx, cat_.gy - cs.gy) < 0.35f && std::fabs(cat_.gz - cs.gz) < 6.0f) {
            cat_on_spot = true;
            if (cs.has_fixed_depth) c_depth = cs.fixed_depth;
        }
    }
    if (!cat_on_spot) {
        if (cat_.gx > 3.4f && cat_.gy < 2.2f && cat_.gz > 10.0f) c_depth = 6.6f;
        else if (cat_.gx > 1.5f && cat_.gx < 3.0f && cat_.gy > 1.5f && cat_.gy < 4.2f && cat_.gz > 14.0f) c_depth = 5.45f;
        else if (cat_.gx > 5.7f && cat_.gy > 4.7f && cat_.gz > 8.0f) c_depth = 12.2f;
        else if (cat_.gx > 6.4f && cat_.gy > 2.8f && cat_.gz > 16.0f) c_depth = 13.5f;
    }

    struct DrawItem {
        float depth;
        int kind;  // 0=desk, 1=quilt, 2=mango, 3=cat, 4=fg
    };
    DrawItem items[5] = {
        {5.0f, 0},
        {6.1f, 1},
        {m_depth, 2},
        {c_depth, 3},
        {13.0f, 4},
    };
    for (int i = 1; i < 5; ++i) {
        DrawItem key = items[i];
        int j = i - 1;
        while (j >= 0 && items[j].depth > key.depth) {
            items[j + 1] = items[j];
            --j;
        }
        items[j + 1] = key;
    }

    const void* m_spr = nullptr;
    bool m_flip = false;
    GetMangoSprite(m_spr, m_flip);

    const void* c_spr = nullptr;
    bool c_flip = false;
    GetCatSprite(c_spr, c_flip);

    for (const auto& it : items) {
        if (it.kind == 0) {
            BlitLayerBlend(&kLayerDeskDay, &kLayerDeskNight, is_night, is_dusk, 0);
            // Tiny rising matcha mug steam pixel
            float mx, my;
            IsoToBuf(2.32f, 3.70f, 31.0f, mx, my);
            float st = std::fmod(elapsed_sec_ * 7.0f, 12.0f);
            if (st < 9.0f) {
                BlendPx(static_cast<int>(std::lround(mx + std::sin(st) * 0.6f)),
                        static_cast<int>(std::lround(my - st * 0.5f)),
                        255, is_night ? 236 : 255, is_night ? 196 : 255, is_night ? 148 : 204);
            }
        } else if (it.kind == 1) {
            BlitLayerBlend(&kLayerQuiltDay, &kLayerQuiltNight, is_night, is_dusk, 0);
        } else if (it.kind == 2) {
            float px, py;
            if (is_bed_chat_sit) IsoToBuf(kSpotBedSit.gx, kSpotBedSit.gy, kSpotBedSit.gz, px, py);
            else if (is_bed_edge_sit) IsoToBuf(kSpotBedEdge.gx, kSpotBedEdge.gy, kSpotBedEdge.gz, px, py);
            else IsoToBuf(mango_.gx, mango_.gy, mango_.gz, px, py);

            int ix = static_cast<int>(std::lround(px));
            int iy = static_cast<int>(std::lround(py));

            if (is_bed_chat_sit) {
                FillEllipseAlpha(px, py + 0.5f, 5.5f, 2.2f, 38, 26, 18, is_night ? 72 : 42);
                DrawSpriteAnchored(m_spr, ix, iy + 2, false, tint_room);
            } else if (is_bed_edge_sit) {
                FillEllipseAlpha(px, py + 1.5f, 5.5f, 2.2f, 38, 26, 18, is_night ? 76 : 46);
                DrawSpriteAnchored(m_spr, ix, iy + 3, false, tint_room);
            } else if (m_pose == MangoActorState::Sleeping || m_pose == MangoActorState::BedWake) {
                DrawSpriteAnchored(m_spr, ix + 3, iy + 7, false, tint_room);
            } else if (m_pose == MangoActorState::Studying) {
                DrawSpriteAnchored(m_spr, ix + 1, iy + 3, false, tint_desk);
            } else if (m_pose == MangoActorState::ArmchairTv) {
                DrawSpriteAnchored(m_spr, ix, iy + 2, m_flip, tint_room);
            } else if (m_pose == MangoActorState::RugCuddle) {
                FillEllipseAlpha(px, py + 0.5f, 6.5f, 2.8f, 38, 26, 18, is_night ? 82 : 50);
                DrawSpriteAnchored(m_spr, ix, iy + 1, false, tint_room);
                if (!active_chat && (static_cast<int>(elapsed_sec_ * 1.5f) % 2) == 0) {
                    DrawPixelHeart(ix + 6, iy - 18 - (static_cast<int>(elapsed_sec_ * 4.0f) % 3));
                }
            } else {
                FillEllipseAlpha(px, py, 6.0f, 2.8f, 38, 26, 18, is_night ? 86 : 50);
                DrawSpriteAnchored(m_spr, ix, iy, m_flip, tint_room);
            }
        } else if (it.kind == 3) {
            float px, py;
            IsoToBuf(cat_.gx, cat_.gy, cat_.gz, px, py);
            int ix = static_cast<int>(std::lround(px));
            int iy = static_cast<int>(std::lround(py));
            bool nap = (cat_state_ == CatActorState::Napping || cat_state_ == CatActorState::RugCuddle);
            FillEllipseAlpha(px, py, nap ? 6.0f : 4.8f, 2.1f, 38, 26, 18, is_night ? 76 : 46);
            DrawSpriteAnchored(c_spr, ix, iy, c_flip, tint_room);
            if ((cat_state_ == CatActorState::RugCuddle || (cat_state_ == CatActorState::Napping && cat_on_spot && cat_spot_ != CatSpotKey::BedFoot)) &&
                !active_chat && (static_cast<int>(elapsed_sec_ * 1.4f) % 4) == 0) {
                DrawMusicNote(ix + 6, iy - 10 - (static_cast<int>(elapsed_sec_ * 5.0f) % 4),
                              is_night ? Rgb565(252, 232, 166) : Rgb565(91, 131, 102));
            }
        } else {
            BlitLayerBlend(&kLayerFgDay, &kLayerFgNight, is_night, is_dusk, 0);
        }
    }

    // 6. Warm Olive Desk Lamp Bulb + Glow Pool (Night / Dusk / Rain / Snow)
    if (lamp_on) {
        float bx, by;
        IsoToBuf(2.24f, 2.16f, 39.0f, bx, by);
        FillRect(static_cast<int>(std::lround(bx)) - 1, static_cast<int>(std::lround(by)), 3, 2, Rgb565(255, 245, 184));
        float lx, ly;
        IsoToBuf(2.24f, 2.16f, 36.0f, lx, ly);
        float pulse = std::sin(elapsed_sec_ * 2.2f) * 6.0f;
        AddRadialGlow(lx + 4.0f, ly + 7.0f, 44.0f, 255, 226, 138,
                      static_cast<uint8_t>(is_night ? (108 + pulse) : 86));
    }

    // 7. Floating Sleep Zzz / Chat Sparkles / Care Heart
    float msx, msy;
    if (is_bed_chat_sit) IsoToBuf(kSpotBedSit.gx, kSpotBedSit.gy, kSpotBedSit.gz, msx, msy);
    else if (is_bed_edge_sit) IsoToBuf(kSpotBedEdge.gx, kSpotBedEdge.gy, kSpotBedEdge.gz, msx, msy);
    else IsoToBuf(mango_.gx, mango_.gy, mango_.gz, msx, msy);
    int mix = static_cast<int>(std::lround(msx));
    int miy = static_cast<int>(std::lround(msy));

    if (mango_state_ == MangoActorState::Sleeping && !active_chat) {
        float lift = std::fmod(elapsed_sec_ * 9.0f, 18.0f);
        DrawPixelZ(mix + static_cast<int>(std::lround(5.0f + std::sin(elapsed_sec_ * 2.0f))),
                   miy - static_cast<int>(std::lround((24.0f + lift) * 0.5f)),
                   is_night ? Rgb565(252, 232, 166) : Rgb565(93, 130, 104));
        if (lift > 5.0f) {
            float lift2 = std::fmod(lift + 6.0f, 18.0f);
            DrawPixelZ(mix + 10, miy - static_cast<int>(std::lround((32.0f + lift2) * 0.5f)),
                       is_night ? Rgb565(211, 227, 215) : Rgb565(137, 170, 145));
        }
    }
    if (active_chat && chat_state_ == MangoChatState::Happy) {
        bool sp = (static_cast<int>(elapsed_sec_ * 4.0f) % 2) == 0;
        uint16_t c1 = sp ? Rgb565(255, 216, 77) : Rgb565(255, 243, 176);
        uint16_t c2 = sp ? Rgb565(255, 243, 176) : Rgb565(255, 216, 77);
        DrawPixelSparkle(mix - 10, miy - 22, c1);
        DrawPixelSparkle(mix + 10, miy - 24, c2);
    }
    if (active_chat && chat_state_ == MangoChatState::Care) {
        DrawPixelHeart(mix + 8, miy - 22 - (static_cast<int>(elapsed_sec_ * 3.0f) % 2));
    }

    // 8. Blazing-fast exact 2x integer nearest-neighbor upscale (160x120 -> 320x240)
    Upscale2xToOut();
}

void MangoRoomEngine::Upscale2xToOut() {
    for (int y = 0; y < kBufH; ++y) {
        const uint16_t* src = buf_ + y * kBufW;
        uint32_t* dst0 = reinterpret_cast<uint32_t*>(out_buf_ + (y * 2) * kOutW);
        uint16_t* dst1 = out_buf_ + (y * 2 + 1) * kOutW;
        for (int x = 0; x < kBufW; ++x) {
            uint32_t p = src[x];
            dst0[x] = p | (p << 16);
        }
        std::memcpy(dst1, dst0, kOutW * sizeof(uint16_t));
    }
}

MangoBubbleAnchor MangoRoomEngine::GetBubbleAnchor() const {
    const auto pose = EffectiveMangoPose();
    const bool is_sleep = (pose == MangoActorState::Sleeping || pose == MangoActorState::BedWake || pose == MangoActorState::BedSitEdge);
    const bool is_study = (pose == MangoActorState::Studying);
    float sx, sy;
    if (pose == MangoActorState::BedSitEdge) {
        IsoToScreen320(kSpotBedEdge.gx, kSpotBedEdge.gy, kSpotBedEdge.gz, sx, sy);
    } else if (is_sleep) {
        IsoToScreen320(kSpotBedSit.gx, kSpotBedSit.gy, kSpotBedSit.gz, sx, sy);
    } else {
        IsoToScreen320(mango_.gx, mango_.gy, mango_.gz, sx, sy);
    }
    MangoBubbleAnchor a;
    a.head_x = static_cast<int>(std::lround(sx));
    a.head_mid_y = static_cast<int>(std::lround(sy)) - 24;
    a.head_top_y = static_cast<int>(std::lround(sy)) - 44;
    a.is_study = is_study;
    a.is_sleep = is_sleep;
    return a;
}

void MangoRoomEngine::FormatClockWeather(char* out, size_t out_size) const {
    time_t now = std::time(nullptr);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    char clk[8];
    if (tm_now.tm_year >= 2025 - 1900) {
        std::snprintf(clk, sizeof(clk), "%02d:%02d", tm_now.tm_hour, tm_now.tm_min);
    } else {
        std::snprintf(clk, sizeof(clk), "--:--");
    }

    const bool is_night = IsNightUi();
    const auto wx = GetEffectiveWeather();
    const char* wx_str = "晴";
    if (wx == MangoWeather::Sunny) wx_str = is_night ? "晴夜" : "晴";
    else if (wx == MangoWeather::Cloudy) wx_str = "多云";
    else if (wx == MangoWeather::Rain) wx_str = is_night ? "夜雨" : "小雨";
    else if (wx == MangoWeather::Snow) wx_str = is_night ? "夜雪" : "小雪";

    if (has_live_weather_ && !weather_override_active_) {
        std::snprintf(out, out_size, "%s · %s %d°", clk, wx_str, live_temp_c_);
    } else {
        std::snprintf(out, out_size, "%s · %s", clk, wx_str);
    }
}
