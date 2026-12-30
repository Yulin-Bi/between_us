#pragma once

#include <cstddef>
#include <cstdint>

enum class MangoTimeMode : uint8_t {
    Auto = 0,
    Day,
    Dusk,
    Night,
};

enum class MangoWeather : uint8_t {
    Sunny = 0,
    Cloudy,
    Rain,
    Snow,
};

enum class MangoActivity : uint8_t {
    Auto = 0,
    Study,
    Play,
    Sleep,
};

enum class MangoChatState : uint8_t {
    Idle = 0,
    Listening,
    Thinking,
    Speaking,
    Happy,
    Care,
};

struct MangoBubbleAnchor {
    int head_x;
    int head_mid_y;
    int head_top_y;
    bool is_study;
    bool is_sleep;
};

class MangoRoomEngine {
public:
    static constexpr int kBufW = 160;
    static constexpr int kBufH = 120;
    static constexpr int kOutW = 320;
    static constexpr int kOutH = 240;

    MangoRoomEngine();
    ~MangoRoomEngine();

    bool Init();
    void Tick(float dt_sec);
    void Render();

    const uint16_t* Frame320x240() const { return out_buf_; }

    // Modes & live state hooks
    void SetTimeModeOverride(MangoTimeMode mode);
    MangoTimeMode GetTimeModeOverride() const { return time_override_; }
    MangoTimeMode GetEffectiveTimeMode() const;

    void SetWeather(MangoWeather weather, int temp_c, bool manual_override);
    void ClearWeatherOverride();
    MangoWeather GetEffectiveWeather() const { return weather_override_active_ ? weather_override_ : live_weather_; }
    bool IsWeatherManual() const { return weather_override_active_; }
    int GetTemperatureC() const { return live_temp_c_; }
    bool HasLiveWeather() const { return has_live_weather_; }

    void SetActivityOverride(MangoActivity act);
    MangoActivity GetActivityOverride() const { return activity_override_; }
    MangoActivity GetEffectiveActivity() const;

    void SetChatState(MangoChatState state);
    MangoChatState GetChatState() const { return chat_state_; }

    void SetMouthSpeaking(bool streaming_text);

    // UI helpers
    MangoBubbleAnchor GetBubbleAnchor() const;
    bool IsNightUi() const { return GetEffectiveTimeMode() == MangoTimeMode::Night; }
    void FormatClockWeather(char* out, size_t out_size) const;

private:
    struct IsoPt {
        float gx;
        float gy;
        float gz;
    };

    enum class MangoActorState : uint8_t {
        Walking = 0,
        Studying,
        ArmchairTv,
        RugCuddle,
        RugTalk,
        Sleeping,
        BedWake,
        BedSitEdge,
        BedSitEdgeEnter,
    };

    enum class CatActorState : uint8_t {
        Walking = 0,
        Napping,
        Eating,
        RugCuddle,
    };

    enum class CatSpotKey : uint8_t {
        None = 0,
        DeskCorner,
        RugSunny,
        Armchair,
        CatTree,
        BedFoot,
        CatBowls,
    };

    struct Actor {
        float gx = 0.0f;
        float gy = 0.0f;
        float gz = 0.0f;
        int facing = 1;
        float speed = 2.15f;
        float stride_dist = 0.0f;
        IsoPt path[6];
        int path_len = 0;
    };

    uint16_t* buf_ = nullptr;      // 160x120 native pixel buffer (38.4 KB in PSRAM)
    uint16_t* out_buf_ = nullptr;  // 320x240 upscaled RGB565 buffer (153.6 KB in PSRAM)

    float elapsed_sec_ = 0.0f;
    uint32_t rng_state_ = 0x2468ACE1u;

    MangoTimeMode time_override_ = MangoTimeMode::Auto;
    MangoActivity activity_override_ = MangoActivity::Auto;
    MangoActivity last_effective_activity_ = MangoActivity::Study;

    MangoWeather live_weather_ = MangoWeather::Sunny;
    int live_temp_c_ = 22;
    bool has_live_weather_ = false;
    bool weather_override_active_ = false;
    MangoWeather weather_override_ = MangoWeather::Sunny;

    MangoChatState chat_state_ = MangoChatState::Idle;
    bool mouth_streaming_ = false;

    Actor mango_;
    MangoActorState mango_state_ = MangoActorState::Studying;
    float mango_bed_timer_ = 0.0f;
    bool mango_has_pending_dest_ = false;
    IsoPt mango_pending_dest_ = {0, 0, 0};
    bool mango_pending_bed_enter_ = false;
    bool mango_return_to_armchair_ = false;

    Actor cat_;
    CatActorState cat_state_ = CatActorState::Napping;
    CatSpotKey cat_spot_ = CatSpotKey::CatTree;
    float cat_spot_timer_ = 55.0f;

    bool play_is_tv_ = true;
    float play_phase_timer_ = 14.0f;

    // Helpers
    uint32_t RandU32();
    float Rand01();
    static void IsoToBuf(float gx, float gy, float gz, float& out_x, float& out_y);
    static void IsoToScreen320(float gx, float gy, float gz, float& out_x, float& out_y);

    void PushPath(Actor& a, const IsoPt& pt);
    void BuildFloorPath(Actor& a, float from_gx, float from_gy, const IsoPt& dest);
    void RouteMango(const IsoPt& dest);
    void RouteCatToSpot(CatSpotKey key);
    void PickRandomCatSpot(const CatSpotKey* pool, int count);
    void RouteCatOffPerchTo(const IsoPt& dest);
    void EnterPlayPhase(bool tv_phase);
    void SendActorsToActivity(MangoActivity act);
    bool AdvancePath(Actor& a, float dt);

    MangoActorState EffectiveMangoPose() const;
    void GetMangoSprite(const void*& spr_out, bool& flip_out) const;
    void GetCatSprite(const void*& spr_out, bool& flip_out) const;

    // Software 160x120 rasterizer
    void DrawWindowSky();
    void BlendRoomLayers(bool is_night, bool is_dusk, MangoWeather wx);
    void BlitLayer(const void* layer_ptr, int y_off, uint8_t global_alpha);
    void BlitLayerBlend(const void* day_ptr, const void* night_ptr, bool is_night, bool is_dusk, int y_off);
    void DrawSpriteAnchored(const void* spr_ptr, int foot_x, int foot_y, bool flip_x, uint8_t tint_mode);
    void FillEllipseAlpha(float cx, float cy, float rx, float ry, uint8_t r, uint8_t g, uint8_t b, uint8_t a);
    void FillQuadAlpha(const float xs[4], const float ys[4], uint8_t r, uint8_t g, uint8_t b, uint8_t a);
    void AddRadialGlow(float cx, float cy, float radius, uint8_t r, uint8_t g, uint8_t b, uint8_t peak_a);
    void PutPx(int x, int y, uint16_t rgb565);
    void BlendPx(int x, int y, uint8_t r, uint8_t g, uint8_t b, uint8_t a);
    void FillRect(int x, int y, int w, int h, uint16_t rgb565);
    void DrawPixelZ(int x, int y, uint16_t col);
    void DrawPixelHeart(int x, int y);
    void DrawPixelSparkle(int x, int y, uint16_t col);
    void DrawMusicNote(int x, int y, uint16_t col);
    void Upscale2xToOut();
};
