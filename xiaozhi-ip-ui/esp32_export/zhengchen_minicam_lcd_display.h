#ifndef ZHENGCHEN_MINICAM_LCD_DISPLAY_H
#define ZHENGCHEN_MINICAM_LCD_DISPLAY_H

#include "display/lcd_display.h"
#include "mango_room_engine.h"

#include <array>
#include <atomic>
#include <cstdint>
#include <functional>
#include <string>

enum class ScreenSleepMode : uint8_t {
    Awake = 0,
    MonochromeClock,  // Scheme B: monochrome Pixel Mango bedside clock (dim backlight)
    Blackout,         // 0% backlight full pitch-black screen off
};

class ZhengchenMinicamLcdDisplay : public SpiLcdDisplay {
public:
    using SpiLcdDisplay::SpiLcdDisplay;
    ~ZhengchenMinicamLcdDisplay() override;

    void SetupUI() override;
    void SetTheme(Theme* theme) override;
    void UpdateStatusBar(bool update_all = false) override;
    void SetStatus(const char* status) override;
    void SetEmotion(const char* emotion) override;
    void SetChatMessage(const char* role, const char* content) override;
    void ClearChatMessages() override;
    using LvglDisplay::ShowNotification;
    void ShowNotification(const char* notification, int duration_ms = 3000) override;
    void SetPreviewImage(std::unique_ptr<LvglImage> image) override;

    void ShowSettingsMenu();
    void HideSettingsMenu();
    void ToggleSettingsMenu();
    bool IsSettingsMenuVisible() const;

    bool IsPreviewVisible() const;
    void DismissPreview();

    void SelectPreviousMenuItem();
    void SelectNextMenuItem();
    void ActivateSelectedMenuItem();

    void SetAecHandlers(std::function<bool()> getter, std::function<void()> toggle_callback);
    void SetOrientationHandlers(std::function<bool()> getter, std::function<void()> toggle_callback);
    void SetReprovisionCallback(std::function<void()> callback);
    void SetWeatherRefreshCallback(std::function<void()> callback);

    void OnLiveWeatherUpdated(MangoWeather weather, int temp_c);
    void SetRoomActivity(MangoActivity act);
    void SetRoomWeatherManual(MangoWeather wx);
    void ClearRoomWeatherManual();
    void SetRoomTimeMode(MangoTimeMode tm);
    std::string GetRoomTimeModeString();

    void SetScreenSleep(bool sleep);
    void SetScreenSleepMode(ScreenSleepMode mode);
    ScreenSleepMode GetScreenSleepMode() const { return sleep_mode_.load(std::memory_order_relaxed); }
    bool IsScreenAsleep() const { return sleep_mode_.load(std::memory_order_relaxed) != ScreenSleepMode::Awake; }
    bool IsBubbleVisible() const { return bubble_visible_; }

    bool IsLandscape() const;
    void ToggleOrientation();

private:
    enum class MenuItem : uint8_t {
        Aec = 0,
        Activity,
        Weather,
        TimeMode,
        Orientation,
        Reprovision,
        Count,
    };

    static constexpr const char* kSettingsNamespace = "zc_minicam";
    static constexpr const char* kOrientationKey = "lcd_landscape";

    // Mango Room 160x120 -> 320x240 engine
    MangoRoomEngine engine_;
    lv_obj_t* room_root_ = nullptr;
    lv_obj_t* room_img_ = nullptr;
    lv_image_dsc_t room_img_dsc_ = {};
    lv_timer_t* anim_timer_ = nullptr;
    int64_t last_frame_us_ = 0;
    uint32_t current_anim_period_ms_ = 80;
    std::atomic<ScreenSleepMode> sleep_mode_{ScreenSleepMode::Awake};
    uint8_t saved_brightness_before_sleep_ = 75;
    uint8_t sleep_target_brightness_ = 0;

    // Scheme B: Monochrome Pixel Mango Standby Clock overlay
    lv_obj_t* aod_root_ = nullptr;
    lv_obj_t* aod_img_ = nullptr;
    lv_obj_t* aod_date_label_ = nullptr;
    lv_obj_t* aod_bat_label_ = nullptr;
    lv_obj_t* aod_weather_label_ = nullptr;
    lv_obj_t* aod_hint_label_ = nullptr;
    uint16_t* aod_buf_ = nullptr;
    lv_image_dsc_t aod_img_dsc_ = {};
    uint32_t aod_tick_ = 0;

    // Clean logo-free HUD pills
    lv_obj_t* hud_left_pill_ = nullptr;
    lv_obj_t* hud_status_dot_ = nullptr;
    lv_obj_t* hud_left_label_ = nullptr;
    lv_obj_t* hud_right_pill_ = nullptr;
    lv_obj_t* hud_wifi_label_ = nullptr;
    lv_obj_t* hud_mute_label_ = nullptr;
    lv_obj_t* hud_bat_label_ = nullptr;
    lv_obj_t* toast_pill_ = nullptr;
    lv_obj_t* toast_label_ = nullptr;
    esp_timer_handle_t toast_timer_ = nullptr;

    // Unified title-free speech bubble (with smooth auto-scroll for long replies)
    lv_obj_t* bubble_box_ = nullptr;
    lv_obj_t* bubble_label_ = nullptr;
    lv_obj_t* bubble_tail_ = nullptr;
    std::string bubble_text_;
    bool bubble_visible_ = false;
    bool bubble_is_night_style_ = false;
    int64_t bubble_scroll_start_us_ = 0;
    int bubble_scroll_max_y_ = 0;
    std::string last_status_str_;

    // Bottom floating user speech-recognition (STT) subtitle bar
    lv_obj_t* user_sub_pill_ = nullptr;
    lv_obj_t* user_sub_label_ = nullptr;
    bool user_sub_visible_ = false;

    // Optimized Polaroid camera capture preview
    lv_obj_t* preview_backdrop_ = nullptr;
    lv_obj_t* preview_card_ = nullptr;
    lv_obj_t* preview_photo_wrap_ = nullptr;
    lv_obj_t* preview_photo_img_ = nullptr;
    lv_obj_t* preview_badge_label_ = nullptr;
    lv_obj_t* preview_caption_label_ = nullptr;
    lv_obj_t* preview_progress_bar_ = nullptr;
    uint16_t* preview_scaled_buf_ = nullptr;
    size_t preview_scaled_cap_ = 0;
    lv_image_dsc_t preview_scaled_dsc_ = {};
    int64_t preview_start_us_ = 0;
    bool preview_visible_ = false;

    // 3-Button Settings Menu
    lv_obj_t* settings_menu_ = nullptr;
    lv_obj_t* settings_title_label_ = nullptr;
    std::array<lv_obj_t*, static_cast<size_t>(MenuItem::Count)> menu_item_rows_ = {};
    std::array<lv_obj_t*, static_cast<size_t>(MenuItem::Count)> menu_item_labels_ = {};
    int selected_index_ = 0;

    std::function<bool()> aec_getter_;
    std::function<void()> aec_toggle_callback_;
    std::function<bool()> orientation_getter_;
    std::function<void()> orientation_toggle_callback_;
    std::function<void()> reprovision_callback_;
    std::function<void()> weather_refresh_callback_;
    bool is_landscape_ = true;  // Landscape 320x240 by default!

    static void AnimTimerCb(lv_timer_t* timer);
    void OnAnimTickLocked();
    void WakeFromSleepLocked();
    void UpdateAnimTimerPeriodLocked(uint32_t period_ms);

    void CreateMangoRoomUiLocked();
    void CreateAodClockOverlayLocked();
    void LayoutAodClockLocked();
    void RenderAodClockFrameLocked();
    uint8_t ComputeAodDimBrightnessLocked() const;
    void ApplyHudAndBubbleThemeLocked(bool force = false);
    void UpdateHudTextLocked();
    void ShowBubbleLocked(const std::string& text);
    void HideBubbleLocked();
    void PositionBubbleLocked();
    void ShowUserSubtitleLocked(const std::string& text);
    void HideUserSubtitleLocked();
    void LayoutUserSubtitleLocked();

    void CreatePreviewOverlayLocked();
    bool BuildDownscaledPreviewRgb565(const lv_image_dsc_t* src, bool rotate_90_cw, int max_w, int max_h);

    void CreateSettingsMenuLocked();
    void ApplyMenuThemeLocked();
    void RefreshSettingsMenuLocked();
    void SetSelectedIndex(int index);

    const char* GetAecLabel() const;
    const char* GetOrientationLabel() const;
    const char* GetMenuLabel(MenuItem item) const;
};

#endif // ZHENGCHEN_MINICAM_LCD_DISPLAY_H
