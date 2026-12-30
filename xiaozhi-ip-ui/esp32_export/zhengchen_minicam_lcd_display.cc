#include "zhengchen_minicam_lcd_display.h"

#include "application.h"
#include "board.h"
#include "config.h"
#include "display/display.h"
#include "lvgl_theme.h"
#include "settings.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <font_awesome.h>

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <string>

#define TAG "MinicamDisplay"

namespace {

constexpr int64_t kPreviewDurationUs = PREVIEW_IMAGE_DURATION_MS * 1000LL;
constexpr uint32_t kActiveAnimPeriodMs = 80;   // 12.5 FPS while chatting / menu / preview
constexpr uint32_t kIdleAnimPeriodMs = 250;    // 4 FPS peaceful desk standby (~68% less CPU & SPI traffic)
constexpr uint32_t kAodClockPeriodMs = 1000;   // 1 Hz monochrome Pixel Mango clock (colon + slow breath)
constexpr uint32_t kSleepPollPeriodMs = 250;   // 0 FPS render (wake-state check only) while full blackout
constexpr uint8_t kAodDayBrightness = 15;      // Gentle readable daytime dim backlight
constexpr uint8_t kAodNightBrightness = 8;     // Soft nightstand dim backlight

// 5x7 crisp pixel digits (0-9 plus '-' for pre-sync "--:--")
const char* const kPixelDigits[11][7] = {
    {"01110","10001","10011","10101","11001","10001","01110"}, // 0
    {"00100","01100","00100","00100","00100","00100","01110"}, // 1
    {"01110","10001","00001","00110","01000","10000","11111"}, // 2
    {"01110","10001","00001","00110","00001","10001","01110"}, // 3
    {"00010","00110","01010","10010","11111","00010","00010"}, // 4
    {"11111","10000","11110","00001","00001","10001","01110"}, // 5
    {"00110","01000","10000","11110","10001","10001","01110"}, // 6
    {"11111","00001","00010","00100","01000","01000","01000"}, // 7
    {"01110","10001","10001","01110","10001","10001","01110"}, // 8
    {"01110","10001","10001","01111","00001","00010","01100"}, // 9
    {"00000","00000","00000","11111","00000","00000","00000"}, // -
};

// 24x11 cute monochrome sleeping Mango puppy (2-frame gentle breath: floppy ear, closed eye, curled tail)
// '.' = transparent, '1' = bright white, '2' = soft gray, '3' = dark eye/nose accent
const char* const kSleepingMango[2][11] = {
    {
        "....11111...............",
        "...1111111..............",
        "..112211111.............",
        "..1222133111111111......",
        ".3122211111111111111..1.",
        "..1111111111111111111.1.",
        "..111111111111111111111.",
        "...1111111111111111111..",
        "..1111122222222211111...",
        "..222222222222222222....",
        "........................",
    },
    {
        "........................",
        "....11111...............",
        "...1111111..............",
        "..112211111111111.......",
        ".3122213311111111111.1..",
        "..12221111111111111111..",
        "..11111111111111111111..",
        "...1111111111111111111..",
        "..1111122222222211111...",
        "..222222222222222222....",
        "........................",
    },
};

// Crisp tiny pixel 'z' (4x5) and 'Z' (5x7)
const char* const kPixelSmallZ[5] = {
    "1111",
    "0010",
    "0100",
    "1000",
    "1111",
};
const char* const kPixelBigZ[7] = {
    "11111",
    "00001",
    "00010",
    "00100",
    "01000",
    "10000",
    "11111",
};

inline void FillRect565(uint16_t* buf, int bw, int bh, int x, int y, int w, int h, uint16_t col) {
    const int x0 = std::max(0, x);
    const int y0 = std::max(0, y);
    const int x1 = std::min(bw, x + w);
    const int y1 = std::min(bh, y + h);
    for (int py = y0; py < y1; ++py) {
        uint16_t* row = buf + py * bw;
        for (int px = x0; px < x1; ++px) {
            row[px] = col;
        }
    }
}

inline void DrawPixelDigit565(uint16_t* buf, int bw, int bh, int idx, int x, int y, int px, uint16_t col) {
    if (idx < 0 || idx > 10) return;
    const int cell = std::max(1, px - 1);
    for (int r = 0; r < 7; ++r) {
        for (int c = 0; c < 5; ++c) {
            if (kPixelDigits[idx][r][c] == '1') {
                FillRect565(buf, bw, bh, x + c * px, y + r * px, cell, cell, col);
            }
        }
    }
}

// Detect raw MCP / cloud tool-call banners (e.g. "% self.chat.end", "% zhijian_recall_memories", "正在调用 ...")
bool IsToolCallBanner(const std::string& raw) {
    size_t start = 0;
    while (start < raw.size() && std::isspace(static_cast<unsigned char>(raw[start]))) {
        ++start;
    }
    if (start >= raw.size()) return false;
    std::string s = raw.substr(start);
    // xiaozhi.me convention: "% <tool_name>"
    if (s[0] == '%') {
        return true;
    }
    std::string lower;
    lower.reserve(s.size());
    for (unsigned char ch : s) {
        lower.push_back(static_cast<char>(std::tolower(ch)));
    }
    if (lower.find("self.") != std::string::npos ||
        lower.find("zhijian_") != std::string::npos ||
        lower.find("mcp_") != std::string::npos ||
        lower.find("tools/call") != std::string::npos ||
        lower.find("tool_call") != std::string::npos ||
        lower.find("function_call") != std::string::npos) {
        return true;
    }
    if (s.find("正在调用") != std::string::npos ||
        s.find("正在使用") != std::string::npos ||
        s.find("调用工具") != std::string::npos ||
        s.find("执行工具") != std::string::npos ||
        s.find("使用工具") != std::string::npos ||
        s.find("🔧") != std::string::npos) {
        return true;
    }
    return false;
}

inline void Unpack565(uint16_t c, uint32_t& r, uint32_t& g, uint32_t& b) {
    r = (c >> 8) & 0xF8u;
    g = (c >> 3) & 0xFCu;
    b = (c << 3) & 0xF8u;
}

inline uint16_t Pack565(uint32_t r, uint32_t g, uint32_t b) {
    return static_cast<uint16_t>(((r & 0xF8u) << 8) | ((g & 0xFCu) << 3) | (b >> 3));
}

}  // namespace

ZhengchenMinicamLcdDisplay::~ZhengchenMinicamLcdDisplay() {
    if (anim_timer_ != nullptr) {
        lv_timer_delete(anim_timer_);
        anim_timer_ = nullptr;
    }
    if (toast_timer_ != nullptr) {
        esp_timer_stop(toast_timer_);
        esp_timer_delete(toast_timer_);
        toast_timer_ = nullptr;
    }
    if (preview_scaled_buf_ != nullptr) {
        heap_caps_free(preview_scaled_buf_);
        preview_scaled_buf_ = nullptr;
    }
    if (aod_buf_ != nullptr) {
        heap_caps_free(aod_buf_);
        aod_buf_ = nullptr;
    }
}

void ZhengchenMinicamLcdDisplay::SetupUI() {
    if (IsSetupUICalled()) {
        return;
    }

    // Landscape 320x240 by default!
    Settings settings(kSettingsNamespace);
    is_landscape_ = settings.GetBool(kOrientationKey, true);

    Display::SetupUI();
    DisplayLockGuard lock(this);

    lv_display_set_rotation(display_, is_landscape_ ? LV_DISPLAY_ROTATION_0 : LV_DISPLAY_ROTATION_270);
    esp_lcd_panel_swap_xy(panel_, is_landscape_ ? DISPLAY_SWAP_XY_1 : DISPLAY_SWAP_XY);
    esp_lcd_panel_mirror(panel_,
        is_landscape_ ? DISPLAY_MIRROR_X_1 : DISPLAY_MIRROR_X,
        is_landscape_ ? DISPLAY_MIRROR_Y_1 : DISPLAY_MIRROR_Y);

    // Toast dismiss timer
    esp_timer_create_args_t toast_args = {
        .callback = [](void* arg) {
            auto* self = static_cast<ZhengchenMinicamLcdDisplay*>(arg);
            DisplayLockGuard l(self);
            if (self->toast_pill_ != nullptr) {
                lv_obj_add_flag(self->toast_pill_, LV_OBJ_FLAG_HIDDEN);
            }
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "mango_toast",
        .skip_unhandled_events = true,
    };
    esp_timer_create(&toast_args, &toast_timer_);

    engine_.Init();
    CreateMangoRoomUiLocked();
    CreateAodClockOverlayLocked();
    CreatePreviewOverlayLocked();
    CreateSettingsMenuLocked();
    ApplyMenuThemeLocked();
    RefreshSettingsMenuLocked();
    ApplyHudAndBubbleThemeLocked(true);
    UpdateHudTextLocked();

    last_frame_us_ = esp_timer_get_time();
    current_anim_period_ms_ = kActiveAnimPeriodMs;
    anim_timer_ = lv_timer_create(AnimTimerCb, kActiveAnimPeriodMs, this);
    ESP_LOGI(TAG, "Mango Room UI initialized (%dx%d, landscape=%d)",
             static_cast<int>(LV_HOR_RES), static_cast<int>(LV_VER_RES), is_landscape_ ? 1 : 0);
}

void ZhengchenMinicamLcdDisplay::CreateMangoRoomUiLocked() {
    auto* screen = lv_screen_active();
    auto* lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    auto* text_font = lvgl_theme->text_font()->font();
    auto* icon_font = lvgl_theme->icon_font()->font();

    lv_obj_set_style_bg_color(screen, lv_color_hex(0x161E24), 0);
    lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(screen, 0, 0);
    lv_obj_set_scrollbar_mode(screen, LV_SCROLLBAR_MODE_OFF);

    // Full-screen container centered for both 320x240 landscape & optional 240x320 portrait
    room_root_ = lv_obj_create(screen);
    lv_obj_set_size(room_root_, LV_HOR_RES, LV_VER_RES);
    lv_obj_align(room_root_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(room_root_, lv_color_hex(0x1B262C), 0);
    lv_obj_set_style_bg_opa(room_root_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(room_root_, 0, 0);
    lv_obj_set_style_radius(room_root_, 0, 0);
    lv_obj_set_style_pad_all(room_root_, 0, 0);
    lv_obj_set_scrollbar_mode(room_root_, LV_SCROLLBAR_MODE_OFF);

    // Pixel room 320x240 RGB565 image backed directly by engine_.Frame320x240()
    std::memset(&room_img_dsc_, 0, sizeof(room_img_dsc_));
    room_img_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
    room_img_dsc_.header.cf = LV_COLOR_FORMAT_RGB565;
    room_img_dsc_.header.w = MangoRoomEngine::kOutW;
    room_img_dsc_.header.h = MangoRoomEngine::kOutH;
    room_img_dsc_.header.stride = MangoRoomEngine::kOutW * 2;
    room_img_dsc_.data_size = MangoRoomEngine::kOutW * MangoRoomEngine::kOutH * 2;
    room_img_dsc_.data = reinterpret_cast<const uint8_t*>(engine_.Frame320x240());

    room_img_ = lv_image_create(room_root_);
    lv_image_set_src(room_img_, &room_img_dsc_);
    lv_obj_align(room_img_, LV_ALIGN_CENTER, 0, 0);

    // Top-Left HUD pill (clean, NO logo! Optional tiny colored status dot only during listening/thinking)
    hud_left_pill_ = lv_obj_create(room_root_);
    lv_obj_set_size(hud_left_pill_, LV_SIZE_CONTENT, 22);
    lv_obj_align(hud_left_pill_, LV_ALIGN_TOP_LEFT, 6, 5);
    lv_obj_set_style_radius(hud_left_pill_, 11, 0);
    lv_obj_set_style_border_width(hud_left_pill_, 1, 0);
    lv_obj_set_style_pad_left(hud_left_pill_, 8, 0);
    lv_obj_set_style_pad_right(hud_left_pill_, 8, 0);
    lv_obj_set_style_pad_top(hud_left_pill_, 1, 0);
    lv_obj_set_style_pad_bottom(hud_left_pill_, 1, 0);
    lv_obj_set_flex_flow(hud_left_pill_, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(hud_left_pill_, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(hud_left_pill_, 5, 0);
    lv_obj_set_scrollbar_mode(hud_left_pill_, LV_SCROLLBAR_MODE_OFF);

    hud_status_dot_ = lv_obj_create(hud_left_pill_);
    lv_obj_set_size(hud_status_dot_, 6, 6);
    lv_obj_set_style_radius(hud_status_dot_, 3, 0);
    lv_obj_set_style_border_width(hud_status_dot_, 0, 0);
    lv_obj_set_style_bg_opa(hud_status_dot_, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(hud_status_dot_, lv_color_hex(0xD87A56), 0);
    lv_obj_add_flag(hud_status_dot_, LV_OBJ_FLAG_HIDDEN);

    hud_left_label_ = lv_label_create(hud_left_pill_);
    lv_obj_set_style_text_font(hud_left_label_, text_font, 0);
    lv_label_set_text(hud_left_label_, "--:-- · 晴");

    // Top-Right HUD pill (WiFi + Mute + Battery icons)
    hud_right_pill_ = lv_obj_create(room_root_);
    lv_obj_set_size(hud_right_pill_, LV_SIZE_CONTENT, 22);
    lv_obj_align(hud_right_pill_, LV_ALIGN_TOP_RIGHT, -6, 5);
    lv_obj_set_style_radius(hud_right_pill_, 11, 0);
    lv_obj_set_style_border_width(hud_right_pill_, 1, 0);
    lv_obj_set_style_pad_left(hud_right_pill_, 7, 0);
    lv_obj_set_style_pad_right(hud_right_pill_, 7, 0);
    lv_obj_set_style_pad_top(hud_right_pill_, 1, 0);
    lv_obj_set_style_pad_bottom(hud_right_pill_, 1, 0);
    lv_obj_set_flex_flow(hud_right_pill_, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(hud_right_pill_, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(hud_right_pill_, 5, 0);
    lv_obj_set_scrollbar_mode(hud_right_pill_, LV_SCROLLBAR_MODE_OFF);

    hud_mute_label_ = lv_label_create(hud_right_pill_);
    lv_obj_set_style_text_font(hud_mute_label_, icon_font, 0);
    lv_label_set_text(hud_mute_label_, "");
    lv_obj_add_flag(hud_mute_label_, LV_OBJ_FLAG_HIDDEN);

    hud_wifi_label_ = lv_label_create(hud_right_pill_);
    lv_obj_set_style_text_font(hud_wifi_label_, icon_font, 0);
    lv_label_set_text(hud_wifi_label_, FONT_AWESOME_WIFI);

    hud_bat_label_ = lv_label_create(hud_right_pill_);
    lv_obj_set_style_text_font(hud_bat_label_, icon_font, 0);
    lv_label_set_text(hud_bat_label_, FONT_AWESOME_BATTERY_FULL);

    // Unified title-free rounded comic speech bubble
    bubble_tail_ = lv_obj_create(room_root_);
    lv_obj_set_size(bubble_tail_, 10, 10);
    lv_obj_set_style_radius(bubble_tail_, 2, 0);
    lv_obj_set_style_border_width(bubble_tail_, 2, 0);
    lv_obj_set_style_transform_pivot_x(bubble_tail_, 5, 0);
    lv_obj_set_style_transform_pivot_y(bubble_tail_, 5, 0);
    lv_obj_set_style_transform_rotation(bubble_tail_, 450, 0);
    lv_obj_set_scrollbar_mode(bubble_tail_, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_flag(bubble_tail_, LV_OBJ_FLAG_HIDDEN);

    bubble_box_ = lv_obj_create(room_root_);
    lv_obj_set_width(bubble_box_, 196);
    lv_obj_set_height(bubble_box_, LV_SIZE_CONTENT);
    lv_obj_set_style_max_height(bubble_box_, 118, 0);
    lv_obj_set_style_radius(bubble_box_, 10, 0);
    lv_obj_set_style_border_width(bubble_box_, 2, 0);
    lv_obj_set_style_pad_left(bubble_box_, 9, 0);
    lv_obj_set_style_pad_right(bubble_box_, 9, 0);
    lv_obj_set_style_pad_top(bubble_box_, 6, 0);
    lv_obj_set_style_pad_bottom(bubble_box_, 6, 0);
    lv_obj_set_scroll_dir(bubble_box_, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(bubble_box_, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_flag(bubble_box_, LV_OBJ_FLAG_HIDDEN);

    bubble_label_ = lv_label_create(bubble_box_);
    lv_obj_set_width(bubble_label_, LV_PCT(100));
    lv_obj_set_style_text_font(bubble_label_, text_font, 0);
    lv_obj_set_style_text_line_space(bubble_label_, 2, 0);
    lv_label_set_long_mode(bubble_label_, LV_LABEL_LONG_WRAP);
    lv_label_set_text(bubble_label_, "");

    // Bottom floating user speech-recognition (STT) subtitle bar (2 full lines of 16px Chinese text)
    user_sub_pill_ = lv_obj_create(room_root_);
    lv_obj_set_width(user_sub_pill_, LV_HOR_RES - 14);
    lv_obj_set_height(user_sub_pill_, LV_SIZE_CONTENT);
    lv_obj_set_style_max_height(user_sub_pill_, 58, 0);
    lv_obj_align(user_sub_pill_, LV_ALIGN_BOTTOM_MID, 0, -4);
    lv_obj_set_style_radius(user_sub_pill_, 10, 0);
    lv_obj_set_style_border_width(user_sub_pill_, 1, 0);
    lv_obj_set_style_pad_left(user_sub_pill_, 9, 0);
    lv_obj_set_style_pad_right(user_sub_pill_, 9, 0);
    lv_obj_set_style_pad_top(user_sub_pill_, 4, 0);
    lv_obj_set_style_pad_bottom(user_sub_pill_, 5, 0);
    lv_obj_set_scroll_dir(user_sub_pill_, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(user_sub_pill_, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_flag(user_sub_pill_, LV_OBJ_FLAG_HIDDEN);

    user_sub_label_ = lv_label_create(user_sub_pill_);
    lv_obj_set_width(user_sub_label_, LV_PCT(100));
    lv_obj_set_style_text_font(user_sub_label_, text_font, 0);
    lv_obj_set_style_text_line_space(user_sub_label_, 2, 0);
    lv_label_set_long_mode(user_sub_label_, LV_LABEL_LONG_WRAP);
    lv_label_set_text(user_sub_label_, "");

    // Subtle floating bottom toast pill (volume / mode notifications)
    toast_pill_ = lv_obj_create(room_root_);
    lv_obj_set_size(toast_pill_, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_align(toast_pill_, LV_ALIGN_BOTTOM_MID, 0, -10);
    lv_obj_set_style_bg_color(toast_pill_, lv_color_hex(0x2A2018), 0);
    lv_obj_set_style_bg_opa(toast_pill_, LV_OPA_80, 0);
    lv_obj_set_style_border_color(toast_pill_, lv_color_hex(0xD8C29D), 0);
    lv_obj_set_style_border_width(toast_pill_, 1, 0);
    lv_obj_set_style_radius(toast_pill_, 12, 0);
    lv_obj_set_style_pad_left(toast_pill_, 12, 0);
    lv_obj_set_style_pad_right(toast_pill_, 12, 0);
    lv_obj_set_style_pad_top(toast_pill_, 4, 0);
    lv_obj_set_style_pad_bottom(toast_pill_, 4, 0);
    lv_obj_set_scrollbar_mode(toast_pill_, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_flag(toast_pill_, LV_OBJ_FLAG_HIDDEN);

    toast_label_ = lv_label_create(toast_pill_);
    lv_obj_set_style_text_font(toast_label_, text_font, 0);
    lv_obj_set_style_text_color(toast_label_, lv_color_hex(0xFFF9EC), 0);
    lv_label_set_text(toast_label_, "");
}

void ZhengchenMinicamLcdDisplay::CreateAodClockOverlayLocked() {
    auto* screen = lv_screen_active();
    auto* lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    auto* text_font = lvgl_theme->text_font()->font();

    aod_root_ = lv_obj_create(screen);
    lv_obj_set_size(aod_root_, LV_HOR_RES, LV_VER_RES);
    lv_obj_align(aod_root_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(aod_root_, lv_color_hex(0x000000), 0);
    lv_obj_set_style_bg_opa(aod_root_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(aod_root_, 0, 0);
    lv_obj_set_style_radius(aod_root_, 0, 0);
    lv_obj_set_style_pad_all(aod_root_, 0, 0);
    lv_obj_set_scrollbar_mode(aod_root_, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_flag(aod_root_, LV_OBJ_FLAG_HIDDEN);

    aod_img_ = lv_image_create(aod_root_);
    lv_obj_align(aod_img_, LV_ALIGN_TOP_LEFT, 0, 0);

    aod_date_label_ = lv_label_create(aod_root_);
    lv_obj_set_style_text_font(aod_date_label_, text_font, 0);
    lv_obj_set_style_text_color(aod_date_label_, lv_color_hex(0x9A9A9A), 0);
    lv_label_set_text(aod_date_label_, "");

    aod_bat_label_ = lv_label_create(aod_root_);
    lv_obj_set_style_text_font(aod_bat_label_, text_font, 0);
    lv_obj_set_style_text_color(aod_bat_label_, lv_color_hex(0x9A9A9A), 0);
    lv_label_set_text(aod_bat_label_, "");

    aod_weather_label_ = lv_label_create(aod_root_);
    lv_obj_set_style_text_font(aod_weather_label_, text_font, 0);
    lv_obj_set_style_text_color(aod_weather_label_, lv_color_hex(0x9C9C9C), 0);
    lv_label_set_text(aod_weather_label_, "");

    aod_hint_label_ = lv_label_create(aod_root_);
    lv_obj_set_style_text_font(aod_hint_label_, text_font, 0);
    lv_obj_set_style_text_color(aod_hint_label_, lv_color_hex(0x646464), 0);
    lv_label_set_text(aod_hint_label_, "");

    LayoutAodClockLocked();
}

void ZhengchenMinicamLcdDisplay::LayoutAodClockLocked() {
    if (!aod_root_) return;
    const int w = static_cast<int>(LV_HOR_RES);
    const int h = static_cast<int>(LV_VER_RES);
    const bool land = (w > h);

    lv_obj_set_size(aod_root_, w, h);
    lv_obj_align(aod_root_, LV_ALIGN_CENTER, 0, 0);
    if (aod_img_) {
        lv_obj_align(aod_img_, LV_ALIGN_TOP_LEFT, 0, 0);
    }
    if (aod_date_label_) {
        lv_obj_align(aod_date_label_, LV_ALIGN_TOP_LEFT, 12, 8);
    }
    if (aod_bat_label_) {
        lv_obj_align(aod_bat_label_, LV_ALIGN_TOP_RIGHT, -42, 8);
    }
    if (aod_weather_label_) {
        if (land) {
            lv_obj_align(aod_weather_label_, LV_ALIGN_TOP_RIGHT, -16, 170);
        } else {
            lv_obj_align(aod_weather_label_, LV_ALIGN_TOP_MID, 0, 152);
        }
    }
    if (aod_hint_label_) {
        if (land) {
            lv_obj_align(aod_hint_label_, LV_ALIGN_BOTTOM_RIGHT, -16, -12);
        } else {
            lv_obj_align(aod_hint_label_, LV_ALIGN_BOTTOM_MID, 0, -24);
        }
    }
}

uint8_t ZhengchenMinicamLcdDisplay::ComputeAodDimBrightnessLocked() const {
    const uint8_t target = engine_.IsNightUi() ? kAodNightBrightness : kAodDayBrightness;
    if (saved_brightness_before_sleep_ > 0 && saved_brightness_before_sleep_ < target) {
        return std::max<uint8_t>(4, saved_brightness_before_sleep_);
    }
    return target;
}

void ZhengchenMinicamLcdDisplay::RenderAodClockFrameLocked() {
    if (!aod_root_ || !aod_img_) return;

    const int w = static_cast<int>(LV_HOR_RES);
    const int h = static_cast<int>(LV_VER_RES);
    const bool land = (w > h);
    const size_t total_px = static_cast<size_t>(w) * static_cast<size_t>(h);

    if (aod_buf_ == nullptr) {
        aod_buf_ = static_cast<uint16_t*>(
            heap_caps_malloc(320u * 240u * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (aod_buf_ == nullptr) {
            ESP_LOGE(TAG, "Failed to allocate PSRAM buffer for AOD monochrome clock");
            return;
        }
    }

    // Pure black background
    std::memset(aod_buf_, 0, total_px * sizeof(uint16_t));

    // Local time
    time_t now = std::time(nullptr);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    const bool has_time = (tm_now.tm_year >= 2025 - 1900);

    int d0 = 10, d1 = 10, d2 = 10, d3 = 10;
    if (has_time) {
        d0 = tm_now.tm_hour / 10;
        d1 = tm_now.tm_hour % 10;
        d2 = tm_now.tm_min / 10;
        d3 = tm_now.tm_min % 10;
    }

    // Battery status
    int bat_pct = 100;
    bool bat_charging = false;
    bool bat_discharging = false;
    Board::GetInstance().GetBatteryLevel(bat_pct, bat_charging, bat_discharging);
    const bool bat_low = (!bat_charging && bat_pct <= 15);

    const uint16_t col_white = Pack565(255, 255, 255);
    const uint16_t col_min = Pack565(216, 216, 216);
    const uint16_t col_colon_dim = Pack565(64, 64, 64);
    const uint16_t col_floor = Pack565(46, 46, 46);
    const uint16_t col_dog_hi = Pack565(226, 226, 226);
    const uint16_t col_dog_mid = Pack565(122, 122, 122);
    const uint16_t col_dog_dark = Pack565(18, 18, 18);
    const uint16_t col_bat = bat_low ? col_white : Pack565(166, 166, 166);

    // 1. Giant crisp 5x7 pixel digits HH:MM
    const int px = land ? 10 : 8;
    const int dw = 5 * px;
    const int gap = land ? 8 : 6;
    const int colon_w = px * 2;
    const int total_w = dw * 4 + gap * 2 + colon_w + px;
    const int start_x = (w - total_w) / 2;
    const int start_y = land ? 56 : 74;

    DrawPixelDigit565(aod_buf_, w, h, d0, start_x, start_y, px, col_white);
    DrawPixelDigit565(aod_buf_, w, h, d1, start_x + dw + gap, start_y, px, col_white);

    // Blinking pixel colon
    const int colon_x = start_x + dw * 2 + gap + (px * 9) / 10;
    const uint16_t colon_col = ((aod_tick_ & 1u) == 0u) ? col_white : col_colon_dim;
    const int cell = std::max(1, px - 1);
    FillRect565(aod_buf_, w, h, colon_x, start_y + px * 2, cell, cell, colon_col);
    FillRect565(aod_buf_, w, h, colon_x, start_y + px * 4, cell, cell, colon_col);

    const int min_x = colon_x + colon_w;
    DrawPixelDigit565(aod_buf_, w, h, d2, min_x, start_y, px, col_min);
    DrawPixelDigit565(aod_buf_, w, h, d3, min_x + dw + gap, start_y, px, col_min);

    // 2. Subtle dotted pixel floor line
    const int floor_y = land ? 196 : 254;
    for (int x = 18; x < w - 18; x += 4) {
        FillRect565(aod_buf_, w, h, x, floor_y, 2, 1, col_floor);
    }

    // 3. Cute monochrome sleeping Mango puppy resting on dotted line (gentle 2s breath)
    const int breath = static_cast<int>((aod_tick_ / 2u) & 1u);
    const int spx = 3;
    const int sx = land ? 22 : ((w - 24 * spx) / 2 - 8);
    const int sy = floor_y - 10 * spx + 1;
    for (int r = 0; r < 11; ++r) {
        for (int c = 0; c < 24; ++c) {
            const char v = kSleepingMango[breath][r][c];
            if (v == '1') {
                FillRect565(aod_buf_, w, h, sx + c * spx, sy + r * spx, spx, spx, col_dog_hi);
            } else if (v == '2') {
                FillRect565(aod_buf_, w, h, sx + c * spx, sy + r * spx, spx, spx, col_dog_mid);
            } else if (v == '3') {
                FillRect565(aod_buf_, w, h, sx + c * spx, sy + r * spx, spx, spx, col_dog_dark);
            }
        }
    }

    // 4. Floating monochrome pixel "z Z"
    const uint16_t z_small_col = (breath == 0) ? Pack565(136, 136, 136) : Pack565(204, 204, 204);
    const uint16_t z_big_col = (breath == 0) ? Pack565(184, 184, 184) : Pack565(112, 112, 112);
    const int zx1 = sx + 38;
    const int zy1 = sy - (breath == 0 ? 4 : 6);
    for (int r = 0; r < 5; ++r) {
        for (int c = 0; c < 4; ++c) {
            if (kPixelSmallZ[r][c] == '1') {
                FillRect565(aod_buf_, w, h, zx1 + c * 2, zy1 + r * 2, 2, 2, z_small_col);
            }
        }
    }
    const int zx2 = sx + 50;
    const int zy2 = sy - (breath == 0 ? 14 : 17);
    for (int r = 0; r < 7; ++r) {
        for (int c = 0; c < 5; ++c) {
            if (kPixelBigZ[r][c] == '1') {
                FillRect565(aod_buf_, w, h, zx2 + c * 2, zy2 + r * 2, 2, 2, z_big_col);
            }
        }
    }

    // 5. Crisp monochrome battery icon at top-right (+ pixel lightning when charging)
    const int bx = w - 34;
    const int by = 11;
    // Outline 20x10
    FillRect565(aod_buf_, w, h, bx, by, 20, 1, col_bat);
    FillRect565(aod_buf_, w, h, bx, by + 9, 20, 1, col_bat);
    FillRect565(aod_buf_, w, h, bx, by, 1, 10, col_bat);
    FillRect565(aod_buf_, w, h, bx + 19, by, 1, 10, col_bat);
    // Battery terminal nub
    FillRect565(aod_buf_, w, h, bx + 20, by + 3, 2, 4, col_bat);
    // Fill bar
    const int fill_w = std::clamp((bat_pct * 16 + 50) / 100, 1, 16);
    FillRect565(aod_buf_, w, h, bx + 2, by + 2, fill_w, 6, bat_low ? col_white : col_bat);
    if (bat_charging) {
        // Tiny monochrome bolt left of battery
        const int lx = bx - 8;
        FillRect565(aod_buf_, w, h, lx + 3, by, 2, 2, col_white);
        FillRect565(aod_buf_, w, h, lx + 2, by + 2, 2, 2, col_white);
        FillRect565(aod_buf_, w, h, lx + 1, by + 4, 5, 2, col_white);
        FillRect565(aod_buf_, w, h, lx + 3, by + 6, 2, 2, col_white);
        FillRect565(aod_buf_, w, h, lx + 2, by + 8, 2, 2, col_white);
    }

    // Attach descriptor & invalidate image
    std::memset(&aod_img_dsc_, 0, sizeof(aod_img_dsc_));
    aod_img_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
    aod_img_dsc_.header.cf = LV_COLOR_FORMAT_RGB565;
    aod_img_dsc_.header.w = w;
    aod_img_dsc_.header.h = h;
    aod_img_dsc_.header.stride = w * 2;
    aod_img_dsc_.data_size = total_px * 2;
    aod_img_dsc_.data = reinterpret_cast<const uint8_t*>(aod_buf_);
    lv_image_set_src(aod_img_, &aod_img_dsc_);
    lv_obj_invalidate(aod_img_);

    // Update native Chinese LVGL labels
    if (aod_date_label_) {
        if (has_time) {
            static const char* const kWeekZh[7] = {"周日", "周一", "周二", "周三", "周四", "周五", "周六"};
            char dbuf[32];
            const int wd = (tm_now.tm_wday >= 0 && tm_now.tm_wday <= 6) ? tm_now.tm_wday : 0;
            std::snprintf(dbuf, sizeof(dbuf), "%d月%d日 %s", tm_now.tm_mon + 1, tm_now.tm_mday, kWeekZh[wd]);
            lv_label_set_text(aod_date_label_, dbuf);
        } else {
            lv_label_set_text(aod_date_label_, "待机时钟");
        }
    }
    if (aod_bat_label_) {
        char bbuf[16];
        std::snprintf(bbuf, sizeof(bbuf), "%d%%", bat_pct);
        lv_label_set_text(aod_bat_label_, bbuf);
        lv_obj_set_style_text_color(aod_bat_label_, lv_color_hex(bat_low ? 0xFFFFFF : 0x9A9A9A), 0);
        lv_obj_align(aod_bat_label_, LV_ALIGN_TOP_RIGHT, bat_charging ? -47 : -40, 8);
    }
    if (aod_weather_label_) {
        const auto wx = engine_.GetEffectiveWeather();
        const char* wx_str = "晴";
        if (wx == MangoWeather::Sunny) wx_str = engine_.IsNightUi() ? "晴夜" : "晴";
        else if (wx == MangoWeather::Cloudy) wx_str = "多云";
        else if (wx == MangoWeather::Rain) wx_str = engine_.IsNightUi() ? "夜雨" : "小雨";
        else if (wx == MangoWeather::Snow) wx_str = engine_.IsNightUi() ? "夜雪" : "小雪";
        char wbuf[32];
        if (engine_.HasLiveWeather() && !engine_.IsWeatherManual()) {
            std::snprintf(wbuf, sizeof(wbuf), "%s %d°", wx_str, engine_.GetTemperatureC());
        } else {
            std::snprintf(wbuf, sizeof(wbuf), "%s", wx_str);
        }
        lv_label_set_text(aod_weather_label_, wbuf);
    }
    if (aod_hint_label_) {
        if (bat_low) {
            lv_label_set_text(aod_hint_label_, "电量偏低 · 记得充电");
            lv_obj_set_style_text_color(aod_hint_label_, lv_color_hex(0xD8D8D8), 0);
        } else {
            lv_label_set_text(aod_hint_label_, land ? "喊「你好Mango」随时唤醒" : "喊「你好Mango」唤醒");
            lv_obj_set_style_text_color(aod_hint_label_, lv_color_hex(0x646464), 0);
        }
    }
}

void ZhengchenMinicamLcdDisplay::ApplyHudAndBubbleThemeLocked(bool force) {
    const bool night = engine_.IsNightUi();
    if (!force && night == bubble_is_night_style_) {
        return;
    }
    bubble_is_night_style_ = night;

    const lv_color_t pill_bg = night ? lv_color_hex(0x1E2A2A) : lv_color_hex(0xFFFBF0);
    const lv_color_t pill_bd = night ? lv_color_hex(0x706350) : lv_color_hex(0x9E876C);
    const lv_color_t pill_fg = night ? lv_color_hex(0xF6EED9) : lv_color_hex(0x3B2B1E);

    const lv_color_t bub_bg = night ? lv_color_hex(0x1B2A29) : lv_color_hex(0xFFFBF2);
    const lv_color_t bub_bd = night ? lv_color_hex(0xD4BE98) : lv_color_hex(0x4A2E1A);
    const lv_color_t bub_fg = night ? lv_color_hex(0xF6EED9) : lv_color_hex(0x2F241D);

    if (hud_left_pill_) {
        lv_obj_set_style_bg_color(hud_left_pill_, pill_bg, 0);
        lv_obj_set_style_bg_opa(hud_left_pill_, LV_OPA_80, 0);
        lv_obj_set_style_border_color(hud_left_pill_, pill_bd, 0);
        lv_obj_set_style_text_color(hud_left_label_, pill_fg, 0);
    }
    if (hud_right_pill_) {
        lv_obj_set_style_bg_color(hud_right_pill_, pill_bg, 0);
        lv_obj_set_style_bg_opa(hud_right_pill_, LV_OPA_80, 0);
        lv_obj_set_style_border_color(hud_right_pill_, pill_bd, 0);
        lv_obj_set_style_text_color(hud_wifi_label_, pill_fg, 0);
        lv_obj_set_style_text_color(hud_mute_label_, pill_fg, 0);
        lv_obj_set_style_text_color(hud_bat_label_, pill_fg, 0);
    }
    if (bubble_box_) {
        lv_obj_set_style_bg_color(bubble_box_, bub_bg, 0);
        lv_obj_set_style_bg_opa(bubble_box_, LV_OPA_90, 0);
        lv_obj_set_style_border_color(bubble_box_, bub_bd, 0);
        lv_obj_set_style_text_color(bubble_label_, bub_fg, 0);
    }
    if (bubble_tail_) {
        lv_obj_set_style_bg_color(bubble_tail_, bub_bg, 0);
        lv_obj_set_style_bg_opa(bubble_tail_, LV_OPA_90, 0);
        lv_obj_set_style_border_color(bubble_tail_, bub_bd, 0);
    }
    if (user_sub_pill_) {
        const lv_color_t sub_bg = night ? lv_color_hex(0x131D1D) : lv_color_hex(0x2A2018);
        const lv_color_t sub_bd = night ? lv_color_hex(0x7A6B55) : lv_color_hex(0xD8C29D);
        const lv_color_t sub_fg = night ? lv_color_hex(0xF6EED9) : lv_color_hex(0xFFF9EC);
        lv_obj_set_style_bg_color(user_sub_pill_, sub_bg, 0);
        lv_obj_set_style_bg_opa(user_sub_pill_, LV_OPA_80, 0);
        lv_obj_set_style_border_color(user_sub_pill_, sub_bd, 0);
        if (user_sub_label_) {
            lv_obj_set_style_text_color(user_sub_label_, sub_fg, 0);
        }
    }
}

void ZhengchenMinicamLcdDisplay::UpdateHudTextLocked() {
    if (!hud_left_label_) return;

    const auto state = Application::GetInstance().GetDeviceState();
    auto set_dot = [&](bool show, uint32_t hex) {
        if (!hud_status_dot_) return;
        if (show) {
            lv_obj_set_style_bg_color(hud_status_dot_, lv_color_hex(hex), 0);
            lv_obj_remove_flag(hud_status_dot_, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(hud_status_dot_, LV_OBJ_FLAG_HIDDEN);
        }
    };

    if (state == kDeviceStateListening) {
        set_dot(true, 0xD87A56);
        lv_label_set_text(hud_left_label_, "聆听中...");
    } else if (state == kDeviceStateConnecting) {
        set_dot(true, 0xE0A448);
        lv_label_set_text(hud_left_label_, "连接中...");
    } else if (state == kDeviceStateStarting) {
        set_dot(true, 0x5B92B4);
        lv_label_set_text(hud_left_label_, "联网中...");
    } else if (state == kDeviceStateActivating) {
        set_dot(true, 0xE0A448);
        lv_label_set_text(hud_left_label_, "上线中...");
    } else if (state == kDeviceStateWifiConfiguring) {
        set_dot(true, 0x5B92B4);
        lv_label_set_text(hud_left_label_, "WiFi 配网中...");
    } else if (state == kDeviceStateUpgrading) {
        set_dot(true, 0x5B92B4);
        lv_label_set_text(hud_left_label_, "固件升级中...");
    } else if (engine_.GetChatState() == MangoChatState::Thinking) {
        set_dot(true, 0xE0A448);
        lv_label_set_text(hud_left_label_, "思考中...");
    } else {
        set_dot(false, 0xD87A56);
        char buf[48];
        engine_.FormatClockWeather(buf, sizeof(buf));
        lv_label_set_text(hud_left_label_, buf);
    }
}

void ZhengchenMinicamLcdDisplay::ShowBubbleLocked(const std::string& text) {
    if (!bubble_box_ || !bubble_label_) return;
    bubble_text_ = text;
    if (bubble_text_.empty()) {
        HideBubbleLocked();
        return;
    }
    bubble_visible_ = true;
    lv_label_set_text(bubble_label_, bubble_text_.c_str());
    lv_obj_scroll_to_y(bubble_box_, 0, LV_ANIM_OFF);
    lv_obj_remove_flag(bubble_tail_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(bubble_box_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(bubble_tail_);
    lv_obj_move_foreground(bubble_box_);
    if (user_sub_visible_ && user_sub_pill_) {
        lv_obj_move_foreground(user_sub_pill_);
    }
    if (preview_visible_ && preview_backdrop_) {
        lv_obj_move_foreground(preview_backdrop_);
    }
    if (IsSettingsMenuVisible()) {
        lv_obj_move_foreground(settings_menu_);
    }
    PositionBubbleLocked();
    // Compute vertical overflow for smooth auto-scroll on long replies
    lv_obj_update_layout(bubble_box_);
    lv_obj_update_layout(bubble_label_);
    const int label_h = static_cast<int>(lv_obj_get_height(bubble_label_));
    const int box_h = static_cast<int>(lv_obj_get_height(bubble_box_));
    const int pad_v = static_cast<int>(lv_obj_get_style_pad_top(bubble_box_, LV_PART_MAIN) +
                                       lv_obj_get_style_pad_bottom(bubble_box_, LV_PART_MAIN) +
                                       lv_obj_get_style_border_width(bubble_box_, LV_PART_MAIN) * 2);
    const int visible_h = std::max(16, box_h - pad_v);
    bubble_scroll_max_y_ = std::max(0, label_h - visible_h);
    bubble_scroll_start_us_ = esp_timer_get_time();
}

void ZhengchenMinicamLcdDisplay::HideBubbleLocked() {
    bubble_visible_ = false;
    bubble_text_.clear();
    bubble_scroll_max_y_ = 0;
    bubble_scroll_start_us_ = 0;
    if (bubble_box_) {
        lv_obj_scroll_to_y(bubble_box_, 0, LV_ANIM_OFF);
        lv_obj_add_flag(bubble_box_, LV_OBJ_FLAG_HIDDEN);
    }
    if (bubble_tail_) lv_obj_add_flag(bubble_tail_, LV_OBJ_FLAG_HIDDEN);
}

void ZhengchenMinicamLcdDisplay::LayoutUserSubtitleLocked() {
    if (!user_sub_pill_) return;
    lv_obj_set_width(user_sub_pill_, LV_HOR_RES - 14);
    lv_obj_align(user_sub_pill_, LV_ALIGN_BOTTOM_MID, 0, -4);
    if (toast_pill_) {
        lv_obj_align(toast_pill_, LV_ALIGN_BOTTOM_MID, 0, user_sub_visible_ ? -66 : -10);
    }
}

void ZhengchenMinicamLcdDisplay::ShowUserSubtitleLocked(const std::string& text) {
    if (!user_sub_pill_ || !user_sub_label_) return;
    size_t s = 0;
    while (s < text.size() && std::isspace(static_cast<unsigned char>(text[s]))) ++s;
    size_t e = text.size();
    while (e > s && std::isspace(static_cast<unsigned char>(text[e - 1]))) --e;
    if (s >= e) {
        HideUserSubtitleLocked();
        return;
    }
    std::string formatted = "我：" + text.substr(s, e - s);
    user_sub_visible_ = true;
    LayoutUserSubtitleLocked();
    lv_label_set_text(user_sub_label_, formatted.c_str());
    lv_obj_remove_flag(user_sub_pill_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_update_layout(user_sub_pill_);
    lv_obj_scroll_to_y(user_sub_pill_, LV_COORD_MAX, LV_ANIM_OFF);
    lv_obj_move_foreground(user_sub_pill_);
    if (preview_visible_ && preview_backdrop_) {
        lv_obj_move_foreground(preview_backdrop_);
    }
    if (IsSettingsMenuVisible()) {
        lv_obj_move_foreground(settings_menu_);
    }
    if (bubble_visible_) {
        PositionBubbleLocked();
    }
}

void ZhengchenMinicamLcdDisplay::HideUserSubtitleLocked() {
    user_sub_visible_ = false;
    if (user_sub_pill_) {
        lv_obj_add_flag(user_sub_pill_, LV_OBJ_FLAG_HIDDEN);
    }
    if (toast_pill_) {
        lv_obj_align(toast_pill_, LV_ALIGN_BOTTOM_MID, 0, -10);
    }
}

void ZhengchenMinicamLcdDisplay::PositionBubbleLocked() {
    if (!bubble_visible_ || !bubble_box_ || !bubble_tail_) return;

    const int screen_w = static_cast<int>(LV_HOR_RES);
    const int screen_h = static_cast<int>(LV_VER_RES);
    const int room_ox = (screen_w - MangoRoomEngine::kOutW) / 2;
    const int room_oy = (screen_h - MangoRoomEngine::kOutH) / 2;
    const int bottom_margin = user_sub_visible_ ? 66 : 12;

    const auto a = engine_.GetBubbleAnchor();
    const int head_x = room_ox + a.head_x;
    const int head_mid_y = room_oy + a.head_mid_y;
    const int head_top_y = room_oy + a.head_top_y;

    const int base_w = (screen_w >= 300) ? 196 : (screen_w - 20);
    const int max_bub_h = std::max(72, std::min(screen_w >= 300 ? 118 : 132, screen_h - 32 - bottom_margin));
    lv_obj_set_width(bubble_box_, base_w);
    lv_obj_set_style_max_height(bubble_box_, max_bub_h, 0);
    lv_obj_update_layout(bubble_box_);
    int bub_h = static_cast<int>(lv_obj_get_height(bubble_box_));
    if (bub_h < 32) bub_h = 36;

    const bool can_fit_above = !a.is_study && !a.is_sleep && (head_top_y - bub_h - 10 >= 28);
    int bx = 8, by = 28;
    int tx = 0, ty = 0;

    if (screen_w >= 300 && (a.is_study || (!can_fit_above && head_x < screen_w / 2))) {
        // Cleanly to the RIGHT of seated Mango at desk
        bx = std::min(screen_w - base_w - 6, std::max(head_x + 18, 118));
        by = 30;
        tx = bx - 5;
        ty = by + std::clamp(head_mid_y - by - 5, 10, std::max(12, bub_h - 16));
    } else if (screen_w >= 300 && (a.is_sleep || !can_fit_above)) {
        // Cleanly to the LEFT of Mango sitting up on bed
        bx = std::max(6, head_x - base_w - 18);
        by = 30;
        tx = bx + base_w - 5;
        ty = by + std::clamp(head_mid_y - by - 5, 10, std::max(12, bub_h - 16));
    } else {
        // Cleanly ABOVE Mango's ears on the spacious rug
        bx = std::clamp(head_x - base_w / 2, 6, screen_w - base_w - 6);
        by = std::clamp(head_top_y - bub_h - 9, 28, std::max(28, screen_h - bub_h - bottom_margin));
        tx = std::clamp(head_x - 5, bx + 12, bx + base_w - 18);
        ty = by + bub_h - 5;
    }

    // Clamp bottom so bubble never collides with bottom user subtitle bar
    if (by + bub_h > screen_h - bottom_margin) {
        by = std::max(28, screen_h - bottom_margin - bub_h);
    }

    lv_obj_set_pos(bubble_box_, bx, by);
    lv_obj_set_pos(bubble_tail_, tx, ty);
}

void ZhengchenMinicamLcdDisplay::AnimTimerCb(lv_timer_t* timer) {
    auto* self = static_cast<ZhengchenMinicamLcdDisplay*>(lv_timer_get_user_data(timer));
    if (self != nullptr) {
        self->OnAnimTickLocked();
    }
}

void ZhengchenMinicamLcdDisplay::UpdateAnimTimerPeriodLocked(uint32_t period_ms) {
    if (anim_timer_ != nullptr && current_anim_period_ms_ != period_ms) {
        current_anim_period_ms_ = period_ms;
        lv_timer_set_period(anim_timer_, period_ms);
    }
}

void ZhengchenMinicamLcdDisplay::WakeFromSleepLocked() {
    const ScreenSleepMode prev = sleep_mode_.exchange(ScreenSleepMode::Awake, std::memory_order_relaxed);
    if (prev == ScreenSleepMode::Awake) {
        return;
    }
    sleep_target_brightness_ = 0;
    if (aod_root_ != nullptr) {
        lv_obj_add_flag(aod_root_, LV_OBJ_FLAG_HIDDEN);
    }
    last_frame_us_ = esp_timer_get_time();
    UpdateAnimTimerPeriodLocked(kActiveAnimPeriodMs);
    auto* backlight = Board::GetInstance().GetBacklight();
    if (backlight != nullptr) {
        if (saved_brightness_before_sleep_ > 0) {
            backlight->SetBrightness(saved_brightness_before_sleep_, false);
        } else {
            backlight->RestoreBrightness();
        }
    }
    ApplyHudAndBubbleThemeLocked(true);
    UpdateHudTextLocked();
    ESP_LOGI(TAG, "Screen woke from standby sleep (prev=%d)", static_cast<int>(prev));
}

void ZhengchenMinicamLcdDisplay::SetScreenSleepMode(ScreenSleepMode mode) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    const ScreenSleepMode cur = sleep_mode_.load(std::memory_order_relaxed);
    if (mode == cur) {
        return;
    }
    if (mode == ScreenSleepMode::Awake) {
        WakeFromSleepLocked();
        return;
    }

    auto* backlight = Board::GetInstance().GetBacklight();
    if (cur == ScreenSleepMode::Awake && backlight != nullptr) {
        const uint8_t cur_b = backlight->brightness();
        if (cur_b > 0) {
            saved_brightness_before_sleep_ = cur_b;
        }
    }

    sleep_mode_.store(mode, std::memory_order_relaxed);

    if (mode == ScreenSleepMode::MonochromeClock) {
        aod_tick_ = 0;
        LayoutAodClockLocked();
        RenderAodClockFrameLocked();
        if (aod_root_ != nullptr) {
            lv_obj_remove_flag(aod_root_, LV_OBJ_FLAG_HIDDEN);
            lv_obj_move_foreground(aod_root_);
        }
        const uint8_t dim = ComputeAodDimBrightnessLocked();
        sleep_target_brightness_ = dim;
        if (backlight != nullptr) {
            backlight->SetBrightness(dim, false);  // Non-permanent dim; NVS setting preserved
        }
        UpdateAnimTimerPeriodLocked(kAodClockPeriodMs);
        ESP_LOGI(TAG, "Screen entered Monochrome Pixel Mango Clock standby (1 Hz, backlight=%u%%)", dim);
    } else {
        // Full pitch-black 0% blackout
        if (aod_root_ != nullptr) {
            lv_obj_add_flag(aod_root_, LV_OBJ_FLAG_HIDDEN);
        }
        sleep_target_brightness_ = 0;
        if (backlight != nullptr) {
            backlight->SetBrightness(0, false);
        }
        UpdateAnimTimerPeriodLocked(kSleepPollPeriodMs);
        ESP_LOGI(TAG, "Screen entered full blackout sleep (0 FPS, backlight=0%%)");
    }
}

void ZhengchenMinicamLcdDisplay::SetScreenSleep(bool sleep) {
    SetScreenSleepMode(sleep ? ScreenSleepMode::MonochromeClock : ScreenSleepMode::Awake);
}

void ZhengchenMinicamLcdDisplay::OnAnimTickLocked() {
    // Runs inside LVGL task (already locked by esp_lvgl_port!)
    const auto dev_state = Application::GetInstance().GetDeviceState();
    const bool ui_active = (dev_state != kDeviceStateIdle) ||
                           bubble_visible_ ||
                           preview_visible_ ||
                           IsSettingsMenuVisible();

    const ScreenSleepMode smode = sleep_mode_.load(std::memory_order_relaxed);
    if (smode != ScreenSleepMode::Awake) {
        auto* backlight = Board::GetInstance().GetBacklight();
        const bool external_wake = (backlight != nullptr &&
                                    backlight->brightness() > static_cast<int>(sleep_target_brightness_) + 5);
        if (ui_active || external_wake) {
            WakeFromSleepLocked();
        } else if (smode == ScreenSleepMode::MonochromeClock) {
            ++aod_tick_;
            RenderAodClockFrameLocked();
            // Auto-adjust dim level across day/night boundary
            const uint8_t dim = ComputeAodDimBrightnessLocked();
            if (dim != sleep_target_brightness_ && backlight != nullptr) {
                sleep_target_brightness_ = dim;
                backlight->SetBrightness(dim, false);
            }
            UpdateAnimTimerPeriodLocked(kAodClockPeriodMs);
            return;  // Pause full pixel-room rendering while monochrome clock is shown!
        } else {
            UpdateAnimTimerPeriodLocked(kSleepPollPeriodMs);
            return;  // Full blackout: skip all rendering & SPI pushes!
        }
    }

    const int64_t now_us = esp_timer_get_time();
    float dt = static_cast<float>(now_us - last_frame_us_) / 1000000.0f;
    if (dt < 0.0f || dt > 0.35f) {
        dt = 0.08f;  // Clamp long pause delta so Mango never teleports on wake
    }
    last_frame_us_ = now_us;

    // Update Polaroid photo preview countdown progress bar if visible
    if (preview_visible_) {
        UpdateAnimTimerPeriodLocked(kActiveAnimPeriodMs);
        if (preview_progress_bar_) {
            int64_t elapsed = now_us - preview_start_us_;
            int pct = static_cast<int>(100 - (elapsed * 100) / kPreviewDurationUs);
            lv_bar_set_value(preview_progress_bar_, std::clamp(pct, 0, 100), LV_ANIM_OFF);
        }
        return;  // Pause room compositing while preview card is shown
    }

    // Sync device voice state -> MangoRoomEngine chat state
    const auto cur_chat = engine_.GetChatState();
    if (dev_state == kDeviceStateListening) {
        if (cur_chat != MangoChatState::Listening) {
            engine_.SetChatState(MangoChatState::Listening);
            ShowBubbleLocked("我在听，随时可以说话…");
            UpdateHudTextLocked();
        }
    } else if (dev_state == kDeviceStateSpeaking) {
        if (cur_chat == MangoChatState::Idle || cur_chat == MangoChatState::Listening || cur_chat == MangoChatState::Thinking) {
            engine_.SetChatState(MangoChatState::Speaking);
        }
        engine_.SetMouthSpeaking(true);
    } else if (dev_state == kDeviceStateConnecting) {
        if (cur_chat == MangoChatState::Idle) {
            engine_.SetChatState(MangoChatState::Thinking);
            UpdateHudTextLocked();
        }
    } else if (dev_state == kDeviceStateIdle) {
        engine_.SetMouthSpeaking(false);
        if (cur_chat != MangoChatState::Idle && !bubble_visible_) {
            engine_.SetChatState(MangoChatState::Idle);
            UpdateHudTextLocked();
        }
    }

    engine_.Tick(dt);
    engine_.Render();
    if (room_img_) {
        lv_obj_invalidate(room_img_);
    }

    ApplyHudAndBubbleThemeLocked(false);
    if (bubble_visible_) {
        PositionBubbleLocked();
        // Smooth auto-scroll long assistant replies after a 1.0s reading lead-in
        if (bubble_scroll_max_y_ > 0 && bubble_box_ != nullptr) {
            const int64_t elapsed_ms = (now_us - bubble_scroll_start_us_) / 1000LL;
            if (elapsed_ms > 1000) {
                const int target_y = std::min(bubble_scroll_max_y_, static_cast<int>(((elapsed_ms - 1000) * 18) / 1000));
                lv_obj_scroll_to_y(bubble_box_, target_y, LV_ANIM_OFF);
            }
        }
    }

    // Dynamically adjust refresh cadence: 12.5 FPS during active chat/UI, 4 FPS during standby & boot Wi-Fi scan
    const bool still_active =
        (dev_state != kDeviceStateIdle && dev_state != kDeviceStateStarting && dev_state != kDeviceStateActivating) ||
        bubble_visible_ ||
        preview_visible_ ||
        IsSettingsMenuVisible();
    UpdateAnimTimerPeriodLocked(still_active ? kActiveAnimPeriodMs : kIdleAnimPeriodMs);
}

void ZhengchenMinicamLcdDisplay::SetTheme(Theme* theme) {
    current_theme_ = theme;
    DisplayLockGuard lock(this);
    ApplyHudAndBubbleThemeLocked(true);
    if (settings_menu_ != nullptr) {
        ApplyMenuThemeLocked();
        RefreshSettingsMenuLocked();
    }
}

void ZhengchenMinicamLcdDisplay::SetStatus(const char* status) {
    if (!setup_ui_called_ || status == nullptr) return;
    DisplayLockGuard lock(this);
    last_status_str_ = status;
    const auto dev_state = Application::GetInstance().GetDeviceState();
    if (dev_state == kDeviceStateIdle) {
        // Returning to standby -> dismiss chat bubble & bottom STT subtitle so pure cozy room shines!
        engine_.SetChatState(MangoChatState::Idle);
        HideBubbleLocked();
        HideUserSubtitleLocked();
    } else {
        WakeFromSleepLocked();
    }
    if (!IsScreenAsleep()) {
        UpdateHudTextLocked();
    }
}

void ZhengchenMinicamLcdDisplay::SetEmotion(const char* emotion) {
    if (!setup_ui_called_ || emotion == nullptr) return;
    DisplayLockGuard lock(this);
    std::string e(emotion);
    if (e == "happy" || e == "laughing" || e == "funny" || e == "loving" || e == "winking" || e == "kissy" || e == "cool") {
        if (engine_.GetChatState() != MangoChatState::Idle) {
            engine_.SetChatState(MangoChatState::Happy);
        }
    } else if (e == "sad" || e == "crying" || e == "embarrassed") {
        if (engine_.GetChatState() != MangoChatState::Idle) {
            engine_.SetChatState(MangoChatState::Care);
        }
    }
}

void ZhengchenMinicamLcdDisplay::SetChatMessage(const char* role, const char* content) {
    if (!setup_ui_called_ || role == nullptr || content == nullptr) return;
    DisplayLockGuard lock(this);

    std::string msg(content);
    if (msg.empty()) {
        HideBubbleLocked();
        HideUserSubtitleLocked();
        if (Application::GetInstance().GetDeviceState() == kDeviceStateIdle) {
            engine_.SetChatState(MangoChatState::Idle);
        }
        UpdateHudTextLocked();
        return;
    }

    if (std::strcmp(role, "assistant") == 0) {
        WakeFromSleepLocked();
        if (IsToolCallBanner(msg)) {
            engine_.SetChatState(MangoChatState::Thinking);
            engine_.SetMouthSpeaking(false);
            ShowBubbleLocked("思考ing…");
        } else {
            if (engine_.GetChatState() != MangoChatState::Happy && engine_.GetChatState() != MangoChatState::Care) {
                engine_.SetChatState(MangoChatState::Speaking);
            }
            engine_.SetMouthSpeaking(true);
            ShowBubbleLocked(msg);
        }
    } else if (std::strcmp(role, "user") == 0) {
        // Show recognized STT text at bottom bar, and Mango enters "思考ing…"
        WakeFromSleepLocked();
        ShowUserSubtitleLocked(msg);
        engine_.SetChatState(MangoChatState::Thinking);
        engine_.SetMouthSpeaking(false);
        ShowBubbleLocked("思考ing…");
    } else {
        // System message (e.g., activation code, WiFi AP instructions, errors)
        // Skip noisy boot User-Agent banner on startup so clean pixel room appears immediately!
        if (msg.find("zhengchen-minicam") != std::string::npos && msg.find("/") != std::string::npos) {
            return;
        }
        WakeFromSleepLocked();
        if (IsToolCallBanner(msg)) {
            engine_.SetChatState(MangoChatState::Thinking);
            engine_.SetMouthSpeaking(false);
            ShowBubbleLocked("思考ing…");
        } else {
            ShowBubbleLocked(msg);
        }
    }
    UpdateHudTextLocked();
}

void ZhengchenMinicamLcdDisplay::ClearChatMessages() {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    HideBubbleLocked();
    HideUserSubtitleLocked();
    engine_.SetChatState(MangoChatState::Idle);
    UpdateHudTextLocked();
}

void ZhengchenMinicamLcdDisplay::ShowNotification(const char* notification, int duration_ms) {
    if (!setup_ui_called_ || notification == nullptr) return;
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    if (!toast_pill_ || !toast_label_) return;
    lv_label_set_text(toast_label_, notification);
    lv_obj_remove_flag(toast_pill_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(toast_pill_);
    if (toast_timer_) {
        esp_timer_stop(toast_timer_);
        esp_timer_start_once(toast_timer_, static_cast<uint64_t>(duration_ms) * 1000ULL);
    }
}

void ZhengchenMinicamLcdDisplay::UpdateStatusBar(bool update_all) {
    if (!setup_ui_called_ || IsScreenAsleep()) return;
    auto& board = Board::GetInstance();
    auto codec = board.GetAudioCodec();

    DisplayLockGuard lock(this);
    UpdateHudTextLocked();

    // Mute indicator
    if (codec && hud_mute_label_) {
        const bool is_muted = (codec->output_volume() == 0);
        if (is_muted) {
            lv_label_set_text(hud_mute_label_, FONT_AWESOME_VOLUME_XMARK);
            lv_obj_remove_flag(hud_mute_label_, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(hud_mute_label_, LV_OBJ_FLAG_HIDDEN);
        }
    }

    // Battery icon
    int battery_level = 100;
    bool charging = false, discharging = false;
    if (hud_bat_label_ && board.GetBatteryLevel(battery_level, charging, discharging)) {
        const char* icon = FONT_AWESOME_BATTERY_FULL;
        if (charging) {
            icon = FONT_AWESOME_BATTERY_BOLT;
        } else {
            static const char* kLevels[6] = {
                FONT_AWESOME_BATTERY_EMPTY,
                FONT_AWESOME_BATTERY_QUARTER,
                FONT_AWESOME_BATTERY_HALF,
                FONT_AWESOME_BATTERY_THREE_QUARTERS,
                FONT_AWESOME_BATTERY_FULL,
                FONT_AWESOME_BATTERY_FULL,
            };
            icon = kLevels[std::clamp(battery_level / 20, 0, 5)];
        }
        lv_label_set_text(hud_bat_label_, icon);
    }

    // Network icon
    static int net_tick = 0;
    if (hud_wifi_label_ && (update_all || (net_tick++ % 5) == 0)) {
        const char* net_icon = board.GetNetworkStateIcon();
        if (net_icon != nullptr) {
            lv_label_set_text(hud_wifi_label_, net_icon);
        }
    }
}

// =========================================================================
// OPTIMIZED POLAROID CAMERA CAPTURE PREVIEW (Box-filtered PSRAM Downscale!)
// =========================================================================
void ZhengchenMinicamLcdDisplay::CreatePreviewOverlayLocked() {
    auto* screen = lv_screen_active();
    auto* lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    auto* text_font = lvgl_theme->text_font()->font();

    preview_backdrop_ = lv_obj_create(screen);
    lv_obj_set_size(preview_backdrop_, LV_HOR_RES, LV_VER_RES);
    lv_obj_align(preview_backdrop_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(preview_backdrop_, lv_color_hex(0x14100C), 0);
    lv_obj_set_style_bg_opa(preview_backdrop_, LV_OPA_70, 0);
    lv_obj_set_style_border_width(preview_backdrop_, 0, 0);
    lv_obj_set_style_radius(preview_backdrop_, 0, 0);
    lv_obj_set_style_pad_all(preview_backdrop_, 0, 0);
    lv_obj_set_scrollbar_mode(preview_backdrop_, LV_SCROLLBAR_MODE_OFF);

    // Warm cream Polaroid photo card
    preview_card_ = lv_obj_create(preview_backdrop_);
    lv_obj_set_size(preview_card_, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_align(preview_card_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(preview_card_, lv_color_hex(0xFFFBF2), 0);
    lv_obj_set_style_bg_opa(preview_card_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(preview_card_, lv_color_hex(0x4A2E1A), 0);
    lv_obj_set_style_border_width(preview_card_, 2, 0);
    lv_obj_set_style_radius(preview_card_, 12, 0);
    lv_obj_set_style_pad_left(preview_card_, 8, 0);
    lv_obj_set_style_pad_right(preview_card_, 8, 0);
    lv_obj_set_style_pad_top(preview_card_, 7, 0);
    lv_obj_set_style_pad_bottom(preview_card_, 7, 0);
    lv_obj_set_style_pad_row(preview_card_, 5, 0);
    lv_obj_set_flex_flow(preview_card_, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(preview_card_, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_scrollbar_mode(preview_card_, LV_SCROLLBAR_MODE_OFF);

    // Clipped photo viewport
    preview_photo_wrap_ = lv_obj_create(preview_card_);
    lv_obj_set_style_radius(preview_photo_wrap_, 6, 0);
    lv_obj_set_style_border_color(preview_photo_wrap_, lv_color_hex(0xC8B496), 0);
    lv_obj_set_style_border_width(preview_photo_wrap_, 1, 0);
    lv_obj_set_style_pad_all(preview_photo_wrap_, 0, 0);
    lv_obj_set_style_clip_corner(preview_photo_wrap_, true, 0);
    lv_obj_set_scrollbar_mode(preview_photo_wrap_, LV_SCROLLBAR_MODE_OFF);

    preview_photo_img_ = lv_image_create(preview_photo_wrap_);
    lv_obj_center(preview_photo_img_);

    preview_badge_label_ = lv_label_create(preview_photo_wrap_);
    lv_obj_set_style_text_font(preview_badge_label_, text_font, 0);
    lv_obj_set_style_text_color(preview_badge_label_, lv_color_hex(0xFFFDF6), 0);
    lv_obj_set_style_bg_color(preview_badge_label_, lv_color_hex(0x2E2218), 0);
    lv_obj_set_style_bg_opa(preview_badge_label_, LV_OPA_70, 0);
    lv_obj_set_style_radius(preview_badge_label_, 6, 0);
    lv_obj_set_style_pad_left(preview_badge_label_, 6, 0);
    lv_obj_set_style_pad_right(preview_badge_label_, 6, 0);
    lv_obj_set_style_pad_top(preview_badge_label_, 1, 0);
    lv_obj_set_style_pad_bottom(preview_badge_label_, 1, 0);
    lv_label_set_text(preview_badge_label_, "拍照预览");
    lv_obj_align(preview_badge_label_, LV_ALIGN_TOP_LEFT, 5, 5);

    // Polaroid footer caption + smooth auto-dismiss progress bar
    preview_caption_label_ = lv_label_create(preview_card_);
    lv_obj_set_style_text_font(preview_caption_label_, text_font, 0);
    lv_obj_set_style_text_color(preview_caption_label_, lv_color_hex(0x4A3828), 0);
    lv_label_set_text(preview_caption_label_, "已拍摄 · 按主按键可立即关闭");

    preview_progress_bar_ = lv_bar_create(preview_card_);
    lv_obj_set_size(preview_progress_bar_, 140, 4);
    lv_bar_set_range(preview_progress_bar_, 0, 100);
    lv_bar_set_value(preview_progress_bar_, 100, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(preview_progress_bar_, lv_color_hex(0xE5D9C4), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(preview_progress_bar_, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_radius(preview_progress_bar_, 2, LV_PART_MAIN);
    lv_obj_set_style_bg_color(preview_progress_bar_, lv_color_hex(0x6D9676), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(preview_progress_bar_, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_radius(preview_progress_bar_, 2, LV_PART_INDICATOR);

    lv_obj_add_flag(preview_backdrop_, LV_OBJ_FLAG_HIDDEN);
}

bool ZhengchenMinicamLcdDisplay::BuildDownscaledPreviewRgb565(
    const lv_image_dsc_t* src, bool rotate_90_cw, int max_w, int max_h) {
    if (!src || !src->data || src->header.w == 0 || src->header.h == 0) {
        return false;
    }
    if (src->header.cf != LV_COLOR_FORMAT_RGB565) {
        return false;
    }

    const int sw = src->header.w;
    const int sh = src->header.h;
    const int eff_w = rotate_90_cw ? sh : sw;
    const int eff_h = rotate_90_cw ? sw : sh;

    // Fit cleanly inside max_w x max_h preserving exact aspect ratio
    float scale = std::min(static_cast<float>(max_w) / eff_w, static_cast<float>(max_h) / eff_h);
    if (scale > 1.0f) scale = 1.0f;
    const int dw = std::max(16, static_cast<int>(eff_w * scale));
    const int dh = std::max(16, static_cast<int>(eff_h * scale));

    const size_t needed = static_cast<size_t>(dw) * static_cast<size_t>(dh);
    if (preview_scaled_cap_ < needed) {
        if (preview_scaled_buf_) heap_caps_free(preview_scaled_buf_);
        preview_scaled_buf_ = static_cast<uint16_t*>(
            heap_caps_malloc(needed * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!preview_scaled_buf_) {
            preview_scaled_cap_ = 0;
            return false;
        }
        preview_scaled_cap_ = needed;
    }

    const uint16_t* sbuf = reinterpret_cast<const uint16_t*>(src->data);
    const int stride_px = (src->header.stride > 0) ? (src->header.stride / 2) : sw;

    // Crisp 2x2 area-averaged downscale + optional 90-degree clockwise rotation (one-shot in <10ms!)
    for (int y = 0; y < dh; ++y) {
        const int ey0 = (y * eff_h) / dh;
        const int ey1 = std::min(eff_h - 1, ((y + 1) * eff_h) / dh);
        const int eym = (ey0 + ey1) / 2;
        uint16_t* drow = preview_scaled_buf_ + y * dw;
        for (int x = 0; x < dw; ++x) {
            const int ex0 = (x * eff_w) / dw;
            const int ex1 = std::min(eff_w - 1, ((x + 1) * eff_w) / dw);
            const int exm = (ex0 + ex1) / 2;

            // Sample 4 taps in source box for smooth anti-aliased photo quality
            const int sx_pts[2] = {ex0, exm};
            const int sy_pts[2] = {ey0, eym};
            uint32_t sr = 0, sg = 0, sb = 0;
            for (int ky = 0; ky < 2; ++ky) {
                for (int kx = 0; kx < 2; ++kx) {
                    int sx, sy;
                    if (rotate_90_cw) {
                        // 90 deg CW: (ex, ey) -> src(ey, sh - 1 - ex)
                        sx = std::clamp(sy_pts[ky], 0, sw - 1);
                        sy = std::clamp(sh - 1 - sx_pts[kx], 0, sh - 1);
                    } else {
                        sx = std::clamp(sx_pts[kx], 0, sw - 1);
                        sy = std::clamp(sy_pts[ky], 0, sh - 1);
                    }
                    uint32_t r, g, b;
                    Unpack565(sbuf[sy * stride_px + sx], r, g, b);
                    sr += r; sg += g; sb += b;
                }
            }
            drow[x] = Pack565(sr >> 2, sg >> 2, sb >> 2);
        }
    }

    std::memset(&preview_scaled_dsc_, 0, sizeof(preview_scaled_dsc_));
    preview_scaled_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
    preview_scaled_dsc_.header.cf = LV_COLOR_FORMAT_RGB565;
    preview_scaled_dsc_.header.w = dw;
    preview_scaled_dsc_.header.h = dh;
    preview_scaled_dsc_.header.stride = dw * 2;
    preview_scaled_dsc_.data_size = needed * 2;
    preview_scaled_dsc_.data = reinterpret_cast<const uint8_t*>(preview_scaled_buf_);
    return true;
}

void ZhengchenMinicamLcdDisplay::SetPreviewImage(std::unique_ptr<LvglImage> image) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    if (!preview_backdrop_ || !preview_photo_img_) {
        return;
    }

    if (image == nullptr) {
        esp_timer_stop(preview_timer_);
        preview_visible_ = false;
        lv_obj_add_flag(preview_backdrop_, LV_OBJ_FLAG_HIDDEN);
        preview_image_cached_.reset();
        return;
    }

    WakeFromSleepLocked();

    const int max_w = static_cast<int>(LV_HOR_RES) - 44;
    const int max_h = static_cast<int>(LV_VER_RES) - 72;
    const auto* img_dsc = image->image_dsc();

    if (BuildDownscaledPreviewRgb565(img_dsc, is_landscape_, max_w, max_h)) {
        // Free the huge 614 KB raw VGA copy immediately — we already have our crisp downscaled buffer!
        preview_image_cached_.reset();
        lv_obj_set_size(preview_photo_wrap_, preview_scaled_dsc_.header.w + 2, preview_scaled_dsc_.header.h + 2);
        lv_image_set_src(preview_photo_img_, &preview_scaled_dsc_);
        lv_image_set_rotation(preview_photo_img_, 0);
        lv_image_set_scale(preview_photo_img_, 256);
        lv_obj_set_width(preview_progress_bar_, std::max(100, static_cast<int>(preview_scaled_dsc_.header.w)));
    } else {
        // Fallback for non-RGB565 preview images
        preview_image_cached_ = std::move(image);
        lv_obj_set_size(preview_photo_wrap_, max_w, max_h);
        lv_image_set_src(preview_photo_img_, preview_image_cached_->image_dsc());
        lv_image_set_rotation(preview_photo_img_, is_landscape_ ? 900 : 0);
    }

    lv_obj_set_size(preview_backdrop_, LV_HOR_RES, LV_VER_RES);
    lv_obj_align(preview_card_, LV_ALIGN_CENTER, 0, 0);
    lv_bar_set_value(preview_progress_bar_, 100, LV_ANIM_OFF);
    lv_obj_remove_flag(preview_backdrop_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(preview_backdrop_);

    preview_visible_ = true;
    preview_start_us_ = esp_timer_get_time();
    esp_timer_stop(preview_timer_);
    esp_timer_start_once(preview_timer_, kPreviewDurationUs);
}

bool ZhengchenMinicamLcdDisplay::IsPreviewVisible() const {
    return preview_visible_;
}

void ZhengchenMinicamLcdDisplay::DismissPreview() {
    SetPreviewImage(nullptr);
}

// =========================================================================
// WEATHER / ROOM OVERRIDES & ORIENTATION
// =========================================================================
void ZhengchenMinicamLcdDisplay::OnLiveWeatherUpdated(MangoWeather weather, int temp_c) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    engine_.SetWeather(weather, temp_c, false);
    UpdateHudTextLocked();
}

void ZhengchenMinicamLcdDisplay::SetRoomActivity(MangoActivity act) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    engine_.SetActivityOverride(act);
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::SetRoomWeatherManual(MangoWeather wx) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    engine_.SetWeather(wx, engine_.GetTemperatureC(), true);
    UpdateHudTextLocked();
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::ClearRoomWeatherManual() {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    engine_.ClearWeatherOverride();
    UpdateHudTextLocked();
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::SetRoomTimeMode(MangoTimeMode tm) {
    if (!setup_ui_called_) return;
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    engine_.SetTimeModeOverride(tm);
    ApplyHudAndBubbleThemeLocked(true);
    UpdateHudTextLocked();
    RefreshSettingsMenuLocked();
}

std::string ZhengchenMinicamLcdDisplay::GetRoomTimeModeString() {
    auto mode_name = [](MangoTimeMode tm) -> const char* {
        switch (tm) {
        case MangoTimeMode::Day:   return "day";
        case MangoTimeMode::Dusk:  return "dusk";
        case MangoTimeMode::Night: return "night";
        case MangoTimeMode::Auto:  return "auto";
        }
        return "auto";
    };
    if (!setup_ui_called_) {
        return "auto";
    }
    DisplayLockGuard lock(this);
    const MangoTimeMode ov = engine_.GetTimeModeOverride();
    if (ov == MangoTimeMode::Auto) {
        return std::string("auto (") + mode_name(engine_.GetEffectiveTimeMode()) + ")";
    }
    return mode_name(ov);
}

bool ZhengchenMinicamLcdDisplay::IsLandscape() const {
    return is_landscape_;
}

void ZhengchenMinicamLcdDisplay::ToggleOrientation() {
    is_landscape_ = !is_landscape_;
    Settings settings(kSettingsNamespace, true);
    settings.SetBool(kOrientationKey, is_landscape_);

    DisplayLockGuard lock(this);
    lv_display_set_rotation(display_, is_landscape_ ? LV_DISPLAY_ROTATION_0 : LV_DISPLAY_ROTATION_270);
    esp_lcd_panel_swap_xy(panel_, is_landscape_ ? DISPLAY_SWAP_XY_1 : DISPLAY_SWAP_XY);
    esp_lcd_panel_mirror(panel_,
        is_landscape_ ? DISPLAY_MIRROR_X_1 : DISPLAY_MIRROR_X,
        is_landscape_ ? DISPLAY_MIRROR_Y_1 : DISPLAY_MIRROR_Y);

    if (room_root_) {
        lv_obj_set_size(room_root_, LV_HOR_RES, LV_VER_RES);
        lv_obj_align(room_root_, LV_ALIGN_CENTER, 0, 0);
    }
    if (room_img_) {
        lv_obj_align(room_img_, LV_ALIGN_CENTER, 0, 0);
    }
    if (hud_left_pill_) lv_obj_align(hud_left_pill_, LV_ALIGN_TOP_LEFT, 6, 5);
    if (hud_right_pill_) lv_obj_align(hud_right_pill_, LV_ALIGN_TOP_RIGHT, -6, 5);
    LayoutUserSubtitleLocked();
    if (preview_backdrop_) lv_obj_set_size(preview_backdrop_, LV_HOR_RES, LV_VER_RES);
    if (aod_root_) {
        LayoutAodClockLocked();
        if (sleep_mode_.load(std::memory_order_relaxed) == ScreenSleepMode::MonochromeClock) {
            RenderAodClockFrameLocked();
        }
    }
    if (bubble_visible_) PositionBubbleLocked();

    if (settings_menu_) {
        ApplyMenuThemeLocked();
        RefreshSettingsMenuLocked();
    }
}

// =========================================================================
// 3-BUTTON SETTINGS MENU
// =========================================================================
void ZhengchenMinicamLcdDisplay::ShowSettingsMenu() {
    DisplayLockGuard lock(this);
    WakeFromSleepLocked();
    if (!settings_menu_) return;
    lv_obj_remove_flag(settings_menu_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(settings_menu_);
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::HideSettingsMenu() {
    DisplayLockGuard lock(this);
    if (!settings_menu_) return;
    lv_obj_add_flag(settings_menu_, LV_OBJ_FLAG_HIDDEN);
}

void ZhengchenMinicamLcdDisplay::ToggleSettingsMenu() {
    if (IsSettingsMenuVisible()) HideSettingsMenu();
    else ShowSettingsMenu();
}

bool ZhengchenMinicamLcdDisplay::IsSettingsMenuVisible() const {
    return settings_menu_ != nullptr && !lv_obj_has_flag(settings_menu_, LV_OBJ_FLAG_HIDDEN);
}

void ZhengchenMinicamLcdDisplay::SelectPreviousMenuItem() {
    DisplayLockGuard lock(this);
    if (!settings_menu_) return;
    SetSelectedIndex(selected_index_ - 1);
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::SelectNextMenuItem() {
    DisplayLockGuard lock(this);
    if (!settings_menu_) return;
    SetSelectedIndex(selected_index_ + 1);
    RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::ActivateSelectedMenuItem() {
    switch (static_cast<MenuItem>(selected_index_)) {
    case MenuItem::Aec:
        if (aec_toggle_callback_) aec_toggle_callback_();
        ShowNotification((std::string("语音打断: ") + GetAecLabel()).c_str());
        break;
    case MenuItem::Activity: {
        int next = (static_cast<int>(engine_.GetActivityOverride()) + 1) % 4;
        SetRoomActivity(static_cast<MangoActivity>(next));
        static const char* kActNames[4] = {"作息: 自动", "作息: 书桌学习", "作息: 休闲时光", "作息: 躺床睡觉"};
        ShowNotification(kActNames[next]);
        break;
    }
    case MenuItem::Weather: {
        // Cycle: Live Auto -> Sunny -> Cloudy -> Rain -> Snow -> Live Auto
        if (!engine_.IsWeatherManual()) {
            SetRoomWeatherManual(MangoWeather::Sunny);
            ShowNotification("天气演示: 晴天");
        } else {
            int cur = static_cast<int>(engine_.GetEffectiveWeather());
            if (cur >= 3) {
                ClearRoomWeatherManual();
                if (weather_refresh_callback_) weather_refresh_callback_();
                ShowNotification("天气: 实时联网");
            } else {
                auto next_wx = static_cast<MangoWeather>(cur + 1);
                SetRoomWeatherManual(next_wx);
                static const char* kWxNames[4] = {"晴天", "多云", "下雨", "下雪"};
                ShowNotification((std::string("天气演示: ") + kWxNames[cur + 1]).c_str());
            }
        }
        break;
    }
    case MenuItem::TimeMode: {
        int next = (static_cast<int>(engine_.GetTimeModeOverride()) + 1) % 4;
        SetRoomTimeMode(static_cast<MangoTimeMode>(next));
        static const char* kTmNames[4] = {"光照: 自动", "光照: 白天", "光照: 黄昏", "光照: 暖灯夜晚"};
        ShowNotification(kTmNames[next]);
        break;
    }
    case MenuItem::Orientation:
        if (orientation_toggle_callback_) orientation_toggle_callback_();
        break;
    case MenuItem::Reprovision:
        HideSettingsMenu();
        if (reprovision_callback_) reprovision_callback_();
        ShowNotification("进入重新配网…");
        break;
    case MenuItem::Count:
        break;
    }

    DisplayLockGuard lock(this);
    if (settings_menu_) RefreshSettingsMenuLocked();
}

void ZhengchenMinicamLcdDisplay::SetAecHandlers(std::function<bool()> getter, std::function<void()> toggle_callback) {
    aec_getter_ = std::move(getter);
    aec_toggle_callback_ = std::move(toggle_callback);
}

void ZhengchenMinicamLcdDisplay::SetOrientationHandlers(std::function<bool()> getter, std::function<void()> toggle_callback) {
    orientation_getter_ = std::move(getter);
    orientation_toggle_callback_ = std::move(toggle_callback);
}

void ZhengchenMinicamLcdDisplay::SetReprovisionCallback(std::function<void()> callback) {
    reprovision_callback_ = std::move(callback);
}

void ZhengchenMinicamLcdDisplay::SetWeatherRefreshCallback(std::function<void()> callback) {
    weather_refresh_callback_ = std::move(callback);
}

void ZhengchenMinicamLcdDisplay::CreateSettingsMenuLocked() {
    if (settings_menu_ != nullptr) return;
    auto* screen = lv_screen_active();
    auto* lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    auto* text_font = lvgl_theme->text_font()->font();

    settings_menu_ = lv_obj_create(screen);
    lv_obj_set_style_radius(settings_menu_, 12, 0);
    lv_obj_set_style_border_width(settings_menu_, 2, 0);
    lv_obj_set_scrollbar_mode(settings_menu_, LV_SCROLLBAR_MODE_AUTO);
    lv_obj_set_scroll_dir(settings_menu_, LV_DIR_VER);
    lv_obj_set_flex_flow(settings_menu_, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(settings_menu_, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);
    lv_obj_set_style_pad_row(settings_menu_, 3, 0);

    settings_title_label_ = lv_label_create(settings_menu_);
    lv_label_set_text(settings_title_label_, "知间小屋设置（音量键选 · 主键确认）");
    lv_obj_set_style_text_font(settings_title_label_, text_font, 0);
    lv_obj_set_style_text_align(settings_title_label_, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_width(settings_title_label_, LV_PCT(100));
    lv_obj_set_style_pad_bottom(settings_title_label_, 4, 0);

    for (size_t i = 0; i < menu_item_labels_.size(); ++i) {
        auto* row = lv_obj_create(settings_menu_);
        lv_obj_set_width(row, LV_PCT(100));
        lv_obj_set_height(row, LV_SIZE_CONTENT);
        lv_obj_set_style_pad_left(row, 8, 0);
        lv_obj_set_style_pad_right(row, 8, 0);
        lv_obj_set_style_pad_top(row, 4, 0);
        lv_obj_set_style_pad_bottom(row, 4, 0);
        lv_obj_set_style_border_width(row, 0, 0);
        lv_obj_set_style_radius(row, 7, 0);
        lv_obj_set_scrollbar_mode(row, LV_SCROLLBAR_MODE_OFF);
        menu_item_rows_[i] = row;

        auto* label = lv_label_create(row);
        lv_obj_set_width(label, LV_PCT(100));
        lv_obj_set_style_text_font(label, text_font, 0);
        lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_LEFT, 0);
        lv_label_set_long_mode(label, LV_LABEL_LONG_CLIP);
        menu_item_labels_[i] = label;
    }
    lv_obj_add_flag(settings_menu_, LV_OBJ_FLAG_HIDDEN);
}

void ZhengchenMinicamLcdDisplay::ApplyMenuThemeLocked() {
    if (!settings_menu_) return;
    lv_obj_set_size(settings_menu_, LV_HOR_RES - 22, LV_VER_RES - 26);
    lv_obj_align(settings_menu_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(settings_menu_, lv_color_hex(0x1E2928), 0);
    lv_obj_set_style_bg_opa(settings_menu_, LV_OPA_90, 0);
    lv_obj_set_style_border_color(settings_menu_, lv_color_hex(0xD8C29D), 0);
    lv_obj_set_style_pad_all(settings_menu_, 8, 0);
    if (settings_title_label_) {
        lv_obj_set_style_text_color(settings_title_label_, lv_color_hex(0xF6EED9), 0);
    }
}

void ZhengchenMinicamLcdDisplay::RefreshSettingsMenuLocked() {
    if (!settings_menu_) return;
    for (size_t i = 0; i < menu_item_labels_.size(); ++i) {
        auto* row = menu_item_rows_[i];
        auto* label = menu_item_labels_[i];
        if (!row || !label) continue;
        const bool selected = (static_cast<int>(i) == selected_index_);
        lv_label_set_text(label, GetMenuLabel(static_cast<MenuItem>(i)));
        lv_obj_set_style_text_color(label, selected ? lv_color_hex(0x1E2928) : lv_color_hex(0xF2E9D4), 0);
        lv_obj_set_style_bg_color(row, selected ? lv_color_hex(0xE8D6B5) : lv_color_hex(0x1E2928), 0);
        lv_obj_set_style_bg_opa(row, selected ? LV_OPA_COVER : LV_OPA_TRANSP, 0);
        if (selected) {
            lv_obj_scroll_to_view(row, LV_ANIM_OFF);
        }
    }
}

void ZhengchenMinicamLcdDisplay::SetSelectedIndex(int index) {
    const int count = static_cast<int>(MenuItem::Count);
    if (index < 0) selected_index_ = count - 1;
    else if (index >= count) selected_index_ = 0;
    else selected_index_ = index;
}

const char* ZhengchenMinicamLcdDisplay::GetAecLabel() const {
    return aec_getter_ != nullptr && aec_getter_() ? "开启" : "关闭";
}

const char* ZhengchenMinicamLcdDisplay::GetOrientationLabel() const {
    return orientation_getter_ != nullptr && orientation_getter_() ? "横屏" : "竖屏";
}

const char* ZhengchenMinicamLcdDisplay::GetMenuLabel(MenuItem item) const {
    static std::string label;
    switch (item) {
    case MenuItem::Aec:
        label = std::string("语音打断：") + GetAecLabel();
        break;
    case MenuItem::Activity: {
        static const char* kAct[4] = {"自动(按时间)", "书桌学习", "休闲时光", "躺床睡觉"};
        label = std::string("小屋作息：") + kAct[static_cast<int>(engine_.GetActivityOverride())];
        break;
    }
    case MenuItem::Weather: {
        if (!engine_.IsWeatherManual()) {
            label = "窗外天气：实时联网(每小时)";
        } else {
            static const char* kWx[4] = {"晴天(演示)", "多云(演示)", "下雨(演示)", "下雪(演示)"};
            label = std::string("窗外天气：") + kWx[static_cast<int>(engine_.GetEffectiveWeather())];
        }
        break;
    }
    case MenuItem::TimeMode: {
        static const char* kTm[4] = {"自动(按时间)", "白天", "黄昏", "暖灯夜晚"};
        label = std::string("时段光照：") + kTm[static_cast<int>(engine_.GetTimeModeOverride())];
        break;
    }
    case MenuItem::Orientation:
        label = std::string("屏幕方向：") + GetOrientationLabel();
        break;
    case MenuItem::Reprovision:
        label = "重新配网 (WiFi)";
        break;
    case MenuItem::Count:
        label.clear();
        break;
    }
    return label.c_str();
}
