#include "wifi_board.h"
#include "codecs/es8388_audio_codec.h"
#include "display/lcd_display.h"
#include "system_reset.h"
#include "application.h"
#include "button.h"
#include "config.h"
#include "mcp_server.h"
#include "led/single_led.h"
#include "esp32_camera.h"
#include "zhengchen_minicam_lcd_display.h"
#include "mango_weather_service.h"
#include "assets/lang_config.h"

#include <atomic>
#include <cctype>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <esp_log.h>
#include <esp_timer.h>
#if CONFIG_PM_ENABLE
#include <esp_pm.h>
#endif
#include <driver/i2c_master.h>
#include <driver/gpio.h>
#include <soc/lcd_cam_struct.h>
#include <wifi_manager.h>
#include <esp_lcd_panel_vendor.h>
#include <esp_lcd_panel_io.h>
#include <esp_lcd_panel_ops.h>
#include <driver/spi_common.h>
#include <driver/i2c_master.h>
#include <esp_adc/adc_oneshot.h>
#include <esp_adc/adc_cali.h>
#include <esp_adc/adc_cali_scheme.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/semphr.h>

#define TAG "zhengchen_minicam"

// On-demand camera wrapper: keeps camera powered down (0 Hz XCLK, 0 PSRAM buffers)
// until Capture() is invoked, then auto-powers down after 15 s of inactivity.
class LazyEsp32Camera : public Camera {
private:
    static constexpr int64_t kIdlePowerDownUs = 15LL * 1000LL * 1000LL;

    struct ScopeGuard {
        LazyEsp32Camera* self;
        explicit ScopeGuard(LazyEsp32Camera* s) : self(s) {
            self->busy_count_++;
            if (self->idle_timer_ != nullptr) {
                esp_timer_stop(self->idle_timer_);
            }
        }
        ~ScopeGuard() {
            if (self->busy_count_ > 0) {
                self->busy_count_--;
            }
            if (self->busy_count_ == 0 && self->impl_ != nullptr) {
                self->ScheduleIdlePowerDownLocked();
            }
        }
    };

    camera_config_t config_;
    std::mutex mutex_;
    std::unique_ptr<Esp32Camera> impl_;
    esp_timer_handle_t idle_timer_ = nullptr;
    int busy_count_ = 0;
    int64_t idle_deadline_us_ = 0;

    std::string explain_url_;
    std::string explain_token_;
    bool has_hmirror_ = false;
    bool hmirror_ = false;
    bool has_vflip_ = false;
    bool vflip_ = false;
    bool has_swap_bytes_ = false;
    bool swap_bytes_ = true;

    static void StopXclkPin() {
        if (CAMERA_PIN_XCLK != GPIO_NUM_NC) {
            gpio_reset_pin(CAMERA_PIN_XCLK);
            gpio_set_direction(CAMERA_PIN_XCLK, GPIO_MODE_OUTPUT);
            gpio_set_level(CAMERA_PIN_XCLK, 0);
        }
    }

    static void StopXclkAndPeripheral() {
        // ESP32-S3 esp32-camera ll_cam_deinit() leaves LCD_CAM XCLK running; gate it explicitly.
        LCD_CAM.cam_ctrl.cam_clk_sel = 0;
        LCD_CAM.cam_ctrl.cam_update = 1;
        StopXclkPin();
    }

    void ScheduleIdlePowerDownLocked() {
        idle_deadline_us_ = esp_timer_get_time() + kIdlePowerDownUs;
        if (idle_timer_ != nullptr) {
            esp_timer_stop(idle_timer_);
            esp_timer_start_once(idle_timer_, kIdlePowerDownUs);
        }
    }

    bool EnsureInitializedLocked() {
        if (impl_ != nullptr) {
            return true;
        }
        ESP_LOGI(TAG, "Powering on camera on demand...");
        impl_ = std::make_unique<Esp32Camera>(config_);
        sensor_t* s = esp_camera_sensor_get();
        if (s == nullptr) {
            ESP_LOGE(TAG, "On-demand camera init failed - sensor not detected");
            impl_.reset();
            StopXclkAndPeripheral();
            return false;
        }
        if (!explain_url_.empty()) {
            impl_->SetExplainUrl(explain_url_, explain_token_);
        }
        if (has_hmirror_) {
            impl_->SetHMirror(hmirror_);
        }
        if (has_vflip_) {
            impl_->SetVFlip(vflip_);
        }
        if (has_swap_bytes_) {
            impl_->SetSwapBytes(swap_bytes_);
        }
        camera_sensor_info_t* info = esp_camera_sensor_get_info(&s->id);
        ESP_LOGI(TAG, "Camera ready: %s (PID=0x%04x, VER=0x%02x)",
                 info ? info->name : "Unknown", s->id.PID, s->id.VER);
        // Brief AE/AWB warm-up + discard first frame so exposure is stable
        vTaskDelay(pdMS_TO_TICKS(150));
        if (camera_fb_t* warmup = esp_camera_fb_get()) {
            esp_camera_fb_return(warmup);
        }
        return true;
    }

    void PowerDownIfIdle() {
        std::lock_guard<std::mutex> lock(mutex_);
        if (impl_ == nullptr || busy_count_ > 0) {
            return;
        }
        if (esp_timer_get_time() < idle_deadline_us_) {
            return;
        }
        impl_.reset();  // Calls ~Esp32Camera() -> esp_camera_deinit() (preserves shared I2C_NUM_0)
        StopXclkAndPeripheral();
        ESP_LOGI(TAG, "Camera powered down after 15s idle (XCLK stopped, PSRAM freed)");
    }

public:
    explicit LazyEsp32Camera(const camera_config_t& config) : config_(config) {
        StopXclkPin();
        const esp_timer_create_args_t timer_args = {
            .callback = [](void* arg) {
                auto* self = static_cast<LazyEsp32Camera*>(arg);
                Application::GetInstance().Schedule([self]() {
                    self->PowerDownIfIdle();
                });
            },
            .arg = this,
            .dispatch_method = ESP_TIMER_TASK,
            .name = "cam_idle_off",
            .skip_unhandled_events = true,
        };
        ESP_ERROR_CHECK(esp_timer_create(&timer_args, &idle_timer_));
        ESP_LOGI(TAG, "Lazy camera configured (off at boot until first capture)");
    }

    ~LazyEsp32Camera() {
        if (idle_timer_ != nullptr) {
            esp_timer_stop(idle_timer_);
            esp_timer_delete(idle_timer_);
            idle_timer_ = nullptr;
        }
        std::lock_guard<std::mutex> lock(mutex_);
        if (impl_ != nullptr) {
            impl_.reset();
            StopXclkAndPeripheral();
        }
    }

    void SetExplainUrl(const std::string& url, const std::string& token) override {
        std::lock_guard<std::mutex> lock(mutex_);
        explain_url_ = url;
        explain_token_ = token;
        if (impl_ != nullptr) {
            impl_->SetExplainUrl(url, token);
        }
    }

    bool Capture() override {
        std::lock_guard<std::mutex> lock(mutex_);
        ScopeGuard guard(this);
        if (!EnsureInitializedLocked()) {
            return false;
        }
        return impl_->Capture();
    }

    bool SetHMirror(bool enabled) override {
        std::lock_guard<std::mutex> lock(mutex_);
        has_hmirror_ = true;
        hmirror_ = enabled;
        return impl_ != nullptr ? impl_->SetHMirror(enabled) : true;
    }

    bool SetVFlip(bool enabled) override {
        std::lock_guard<std::mutex> lock(mutex_);
        has_vflip_ = true;
        vflip_ = enabled;
        return impl_ != nullptr ? impl_->SetVFlip(enabled) : true;
    }

    bool SetSwapBytes(bool enabled) override {
        std::lock_guard<std::mutex> lock(mutex_);
        has_swap_bytes_ = true;
        swap_bytes_ = enabled;
        return impl_ != nullptr ? impl_->SetSwapBytes(enabled) : true;
    }

    std::string Explain(const std::string& question) override {
        std::lock_guard<std::mutex> lock(mutex_);
        ScopeGuard guard(this);
        if (impl_ == nullptr) {
            throw std::runtime_error("Camera is not active; capture a frame first");
        }
        return impl_->Explain(question);
    }
};

class zhengchen_minicam : public WifiBoard {
private:
    static constexpr int64_t kBatteryIdleScreenOffUs = 60LL * 1000LL * 1000LL;

    Button boot_button_;
    Button volume_up_button_;
    Button volume_down_button_;
    Camera* camera_;
    i2c_master_bus_handle_t codec_i2c_bus_;
    adc_oneshot_unit_handle_t adc_handle_;
    adc_cali_handle_t adc_cali_handle_;
    TaskHandle_t adc_task_handle_;
    TaskHandle_t volume_key_task_handle_;
    SemaphoreHandle_t adc_mutex_;
    Display* display_;
    static constexpr size_t kBatteryAverageWindowSize = 8;
    int battery_samples_mv_[kBatteryAverageWindowSize] = {0};
    int battery_ref_samples_mv_[kBatteryAverageWindowSize] = {0};
    size_t battery_sample_count_ = 0;
    size_t battery_sample_index_ = 0;
    int battery_voltage_mv_ = BATTERY_FULL_VOLTAGE_MV;
    int battery_percent_ = 100;
    int battery_sample_raw_ = 0;
    int battery_ref_raw_ = 0;
    int battery_sample_voltage_mv_ = 0;
    int battery_ref_voltage_mv_ = BATTERY_REF_VOLTAGE_MV;
    int volume_key_voltage_mv_ = 0;
    bool is_charging_ = false;
    int last_reported_battery_percent_ = -1;
    bool last_reported_is_charging_ = false;
    enum class AdcVolumeKeyState : uint8_t {
        None,
        VolumeDown,
        VolumeUp,
    };
    AdcVolumeKeyState volume_key_state_ = AdcVolumeKeyState::None;
    AdcVolumeKeyState volume_key_candidate_state_ = AdcVolumeKeyState::None;
    uint8_t volume_key_stable_count_ = 0;
    bool is_landscape_ = true;
    MangoWeatherService weather_service_;
    int charging_samples_[3] = {0, 0, 0};
    size_t charging_sample_count_ = 0;
    size_t charging_sample_index_ = 0;
    int last_state_output_level_ = -1;
    std::atomic<int64_t> last_activity_us_{0};
    std::atomic<bool> manual_sleep_override_{false};
    bool low_battery_warned_ = false;
#if CONFIG_PM_ENABLE
    std::atomic<esp_pm_lock_handle_t> cpu_boost_lock_{nullptr};
    bool cpu_boost_held_ = false;
#endif

    void NoteUserActivity(bool wake_screen = true) {
        last_activity_us_.store(esp_timer_get_time(), std::memory_order_relaxed);
        if (wake_screen) {
            manual_sleep_override_.store(false, std::memory_order_relaxed);
            auto* disp = GetMinicamDisplay();
            if (disp != nullptr && disp->IsScreenAsleep()) {
                Application::GetInstance().Schedule([this]() {
                    if (auto* d = GetMinicamDisplay()) {
                        d->SetScreenSleep(false);
                    }
                });
            }
        }
    }

    void EnterManualScreenSleep(ScreenSleepMode mode = ScreenSleepMode::MonochromeClock) {
        manual_sleep_override_.store(true, std::memory_order_relaxed);
        Application::GetInstance().Schedule([this, mode]() {
            if (auto* d = GetMinicamDisplay()) {
                d->SetScreenSleepMode(mode);
            }
        });
    }

    void CheckBatteryScreenSleep() {
        auto* disp = GetMinicamDisplay();
        if (disp == nullptr) {
            return;
        }
        const int64_t now = esp_timer_get_time();
        if (is_charging_) {
            last_activity_us_.store(now, std::memory_order_relaxed);
            // Respect explicit manual sleep (voice "晚安/熄屏" or long-press) even while on USB power
            if (disp->IsScreenAsleep() && !manual_sleep_override_.load(std::memory_order_relaxed)) {
                Application::GetInstance().Schedule([this]() {
                    if (auto* d = GetMinicamDisplay()) {
                        d->SetScreenSleep(false);
                    }
                });
            }
            return;
        }

        const bool app_idle = Application::GetInstance().CanEnterSleepMode() &&
                              !disp->IsSettingsMenuVisible() &&
                              !disp->IsPreviewVisible() &&
                              !disp->IsBubbleVisible();
        if (!app_idle) {
            last_activity_us_.store(now, std::memory_order_relaxed);
            return;
        }

        if (!disp->IsScreenAsleep()) {
            const int64_t last = last_activity_us_.load(std::memory_order_relaxed);
            if (last > 0 && (now - last) >= kBatteryIdleScreenOffUs) {
                Application::GetInstance().Schedule([this]() {
                    if (auto* d = GetMinicamDisplay()) {
                        d->SetScreenSleep(true);
                    }
                });
            }
        }
    }

    void UpdateStateOutput() {
        const auto state = Application::GetInstance().GetDeviceState();
        const int level = (state == kDeviceStateListening || state == kDeviceStateSpeaking) ? 0 : 1;
        if (level != last_state_output_level_) {
            last_state_output_level_ = level;
            gpio_set_level(STATE_OUTPUT_GPIO, level);
        }
#if CONFIG_PM_ENABLE
        esp_pm_lock_handle_t boost_lock = cpu_boost_lock_.load(std::memory_order_acquire);
        if (boost_lock != nullptr) {
            // Keep full 240 MHz during boot, Wi-Fi scan/WPA3-SAE handshake, activation, and active voice;
            // allow DFS 80 MHz only when Wi-Fi is connected and device is peacefully idle.
            const bool need_full_cpu =
                (state != kDeviceStateIdle) || !WifiManager::GetInstance().IsConnected();
            if (need_full_cpu && !cpu_boost_held_) {
                esp_pm_lock_acquire(boost_lock);
                cpu_boost_held_ = true;
            } else if (!need_full_cpu && cpu_boost_held_) {
                esp_pm_lock_release(boost_lock);
                cpu_boost_held_ = false;
            }
        }
#endif
    }

    void InitializeStateOutput() {
        const gpio_config_t io_conf = {
            .pin_bit_mask = 1ULL << STATE_OUTPUT_GPIO,
            .mode = GPIO_MODE_OUTPUT,
            .pull_up_en = GPIO_PULLUP_DISABLE,
            .pull_down_en = GPIO_PULLDOWN_DISABLE,
            .intr_type = GPIO_INTR_DISABLE,
        };
        ESP_ERROR_CHECK(gpio_config(&io_conf));
        gpio_set_level(STATE_OUTPUT_GPIO, 1);
    }

    ZhengchenMinicamLcdDisplay* GetMinicamDisplay() {
        return dynamic_cast<ZhengchenMinicamLcdDisplay*>(display_);
    }

    void EnterSettingsMenu() {
        auto* display = GetMinicamDisplay();
        if (display == nullptr) {
            return;
        }
        display->ShowSettingsMenu();
        display->ShowNotification("设置菜单");
    }

    void ToggleSettingsMenu() {
        auto* display = GetMinicamDisplay();
        if (display == nullptr) {
            return;
        }

        if (display->IsSettingsMenuVisible()) {
            display->HideSettingsMenu();
            display->ShowNotification("关闭设置");
        } else {
            display->ShowSettingsMenu();
            display->ShowNotification("设置菜单");
        }
    }

    void AdjustVolume(int delta) {
        auto* codec = GetAudioCodec();
        if (codec == nullptr) {
            return;
        }

        int volume = codec->output_volume() + delta;
        if (volume < 0) {
            volume = 0;
        }
        if (volume > 100) {
            volume = 100;
        }

        codec->SetOutputVolume(volume);
        GetDisplay()->ShowNotification(std::to_string(volume / 10));
    }

    void ToggleAec() {
        auto& app = Application::GetInstance();
        app.SetAecMode(app.GetAecMode() == kAecOff ? kAecOnDeviceSide : kAecOff);
    }

    void ToggleOrientation() {
        auto* display = GetMinicamDisplay();
        if (display == nullptr) {
            return;
        }
        display->ToggleOrientation();
        display->ShowNotification(display->IsLandscape() ? "横屏" : "竖屏");
    }

    void ReprovisionNetwork() {
        EnterWifiConfigMode();
    }

    void HandleAdcVolumeKey(int voltage_mv) {
        volume_key_voltage_mv_ = voltage_mv;

        AdcVolumeKeyState new_state = AdcVolumeKeyState::None;
        if (voltage_mv >= VOLUME_DOWN_KEY_MIN_MV && voltage_mv <= VOLUME_DOWN_KEY_MAX_MV) {
            new_state = AdcVolumeKeyState::VolumeDown;
        } else if (voltage_mv >= VOLUME_UP_KEY_MIN_MV && voltage_mv <= VOLUME_UP_KEY_MAX_MV) {
            new_state = AdcVolumeKeyState::VolumeUp;
        }

        if (new_state != volume_key_candidate_state_) {
            volume_key_candidate_state_ = new_state;
            volume_key_stable_count_ = 1;
            return;
        }

        if (volume_key_stable_count_ < 2) {
            ++volume_key_stable_count_;
            return;
        }

        if (new_state == volume_key_state_) {
            return;
        }

        if (new_state != AdcVolumeKeyState::None) {
            auto* disp = GetMinicamDisplay();
            const bool was_asleep = (disp != nullptr && disp->IsScreenAsleep());
            NoteUserActivity(true);
            if (was_asleep) {
                // First key press while screen is dark simply wakes the screen cleanly
                volume_key_state_ = new_state;
                return;
            }
        }

        switch (new_state) {
        case AdcVolumeKeyState::VolumeDown: {
            auto* display = GetMinicamDisplay();
            if (display != nullptr && display->IsSettingsMenuVisible()) {
                display->SelectNextMenuItem();
            } else {
                AdjustVolume(-10);
            }
            break;
        }
        case AdcVolumeKeyState::VolumeUp: {
            auto* display = GetMinicamDisplay();
            if (display != nullptr && display->IsSettingsMenuVisible()) {
                display->SelectPreviousMenuItem();
            } else {
                AdjustVolume(10);
            }
            break;
        }
        case AdcVolumeKeyState::None:
            break;
        }

        volume_key_state_ = new_state;
    }

    void UpdateBatteryState(int battery_raw, int battery_voltage, int ref_raw, int ref_voltage) {
        battery_sample_raw_ = battery_raw;
        battery_sample_voltage_mv_ = battery_voltage;
        battery_ref_raw_ = ref_raw;
        battery_ref_voltage_mv_ = ref_voltage;

        battery_samples_mv_[battery_sample_index_] = battery_voltage;
        battery_ref_samples_mv_[battery_sample_index_] = ref_voltage;
        battery_sample_index_ = (battery_sample_index_ + 1) % kBatteryAverageWindowSize;
        if (battery_sample_count_ < kBatteryAverageWindowSize) {
            ++battery_sample_count_;
        }

        int battery_voltage_sum = 0;
        int ref_voltage_sum = 0;
        for (size_t i = 0; i < battery_sample_count_; ++i) {
            battery_voltage_sum += battery_samples_mv_[i];
            ref_voltage_sum += battery_ref_samples_mv_[i];
        }
        battery_voltage = battery_voltage_sum / static_cast<int>(battery_sample_count_);
        ref_voltage = ref_voltage_sum / static_cast<int>(battery_sample_count_);

        const bool was_charging = is_charging_;
        is_charging_ = ref_raw > 2300;
        if (!was_charging && is_charging_) {
            NoteUserActivity(true);
        }

        float battery_voltage_v = 0.0f;
        if (is_charging_) {
            battery_voltage_v = static_cast<float>(battery_voltage) * 2.0f / 1000.0f;
        } else {
            if (ref_voltage <= 0) {
                return;
            }
            battery_voltage_v = static_cast<float>(battery_voltage) * static_cast<float>(BATTERY_REF_VOLTAGE_MV) * 2.0f /
                (static_cast<float>(ref_voltage) * 1000.0f);
        }

        battery_voltage_mv_ = static_cast<int>(battery_voltage_v * 1000.0f + 0.5f);

        int percent = static_cast<int>(((battery_voltage_v - 3.4f) * 100.0f / 0.8f) + 0.5f);
        if (percent < 0) {
            percent = 0;
        }
        if (percent > 100) {
            percent = 100;
        }
        battery_percent_ = percent;

        if (display_ != nullptr && (battery_percent_ != last_reported_battery_percent_ || is_charging_ != last_reported_is_charging_)) {
            last_reported_battery_percent_ = battery_percent_;
            last_reported_is_charging_ = is_charging_;
            Application::GetInstance().Schedule([this]() {
                if (display_ != nullptr) {
                    display_->UpdateStatusBar(true);
                }
            });
        }

        // One-shot gentle low-battery reminder at <=15% (resets on charging or >=22%)
        if (is_charging_ || battery_percent_ >= 22) {
            low_battery_warned_ = false;
        } else if (battery_sample_count_ >= kBatteryAverageWindowSize && battery_percent_ <= 15 && !low_battery_warned_) {
            low_battery_warned_ = true;
            const int pct = battery_percent_;
            Application::GetInstance().Schedule([this, pct]() {
                if (display_ != nullptr) {
                    std::string msg = "电量偏低 (" + std::to_string(pct) + "%)，记得充电";
                    display_->ShowNotification(msg.c_str(), 4500);
                }
                Application::GetInstance().PlaySound(Lang::Sounds::OGG_VIBRATION);
            });
        }
    }

    void InitializeI2c() {
        i2c_master_bus_config_t i2c_bus_cfg = {
            .i2c_port = I2C_NUM_0,
            .sda_io_num = AUDIO_CODEC_I2C_SDA_PIN,
            .scl_io_num = AUDIO_CODEC_I2C_SCL_PIN,
            .clk_source = I2C_CLK_SRC_DEFAULT,
            .glitch_ignore_cnt = 7,
            .intr_priority = 0,
            .trans_queue_depth = 0,
            .flags = {
                .enable_internal_pullup = 1,
            },
        };
        ESP_ERROR_CHECK(i2c_new_master_bus(&i2c_bus_cfg, &codec_i2c_bus_));

        // 扫描 I2C 总线上的设备
        ESP_LOGI(TAG, "Scanning I2C bus...");
        for (uint8_t addr = 0x08; addr < 0x78; addr++) {
            i2c_device_config_t dev_cfg = {
                .dev_addr_length = I2C_ADDR_BIT_LEN_7,
                .device_address = addr,
                .scl_speed_hz = 100000,
            };

            i2c_master_dev_handle_t dev_handle;
            if (i2c_master_bus_add_device(codec_i2c_bus_, &dev_cfg, &dev_handle) == ESP_OK) {
                uint8_t data;
                if (i2c_master_receive(dev_handle, &data, 1, 100) == ESP_OK) {
                    ESP_LOGI(TAG, "Found I2C device at address 0x%02X", addr);
                }
                i2c_master_bus_rm_device(dev_handle);
            }
        }
        ESP_LOGI(TAG, "I2C scan complete");
    }

    static void adc_read_task(void* arg) {
        zhengchen_minicam* self = static_cast<zhengchen_minicam*>(arg);
        int battery_raw = 0;
        int battery_voltage = 0;
        int ref_raw = 0;
        int ref_voltage = 0;
        size_t warmup_samples = 0;

        while (1) {
            if (xSemaphoreTake(self->adc_mutex_, portMAX_DELAY) == pdTRUE) {
                ESP_ERROR_CHECK(adc_oneshot_read(self->adc_handle_, BATTERY_ADC_CHANNEL, &battery_raw));
                ESP_ERROR_CHECK(adc_oneshot_read(self->adc_handle_, BATTERY_REF_ADC_CHANNEL, &ref_raw));
                xSemaphoreGive(self->adc_mutex_);
            }

            if (self->adc_cali_handle_) {
                ESP_ERROR_CHECK(adc_cali_raw_to_voltage(self->adc_cali_handle_, battery_raw, &battery_voltage));
                ESP_ERROR_CHECK(adc_cali_raw_to_voltage(self->adc_cali_handle_, ref_raw, &ref_voltage));
                self->UpdateBatteryState(battery_raw, battery_voltage, ref_raw, ref_voltage);
            }

            if (warmup_samples < kBatteryAverageWindowSize) {
                ++warmup_samples;
                vTaskDelay(pdMS_TO_TICKS(50));
            } else {
                self->CheckBatteryScreenSleep();
                vTaskDelay(pdMS_TO_TICKS(2000));
            }
        }
    }

    static void volume_key_task(void* arg) {
        zhengchen_minicam* self = static_cast<zhengchen_minicam*>(arg);
        int volume_key_raw = 0;
        int volume_key_voltage = 0;

        while (1) {
            self->UpdateStateOutput();
            if (xSemaphoreTake(self->adc_mutex_, portMAX_DELAY) == pdTRUE) {
                ESP_ERROR_CHECK(adc_oneshot_read(self->adc_handle_, VOLUME_KEY_ADC_CHANNEL, &volume_key_raw));
                xSemaphoreGive(self->adc_mutex_);
            }

            if (self->adc_cali_handle_) {
                ESP_ERROR_CHECK(adc_cali_raw_to_voltage(self->adc_cali_handle_, volume_key_raw, &volume_key_voltage));
                self->HandleAdcVolumeKey(volume_key_voltage);
            } else {
                self->HandleAdcVolumeKey(0);
            }
            vTaskDelay(pdMS_TO_TICKS(50));
        }
    }

    void InitializeADC() {
        // 配置 ADC
        adc_oneshot_unit_init_cfg_t init_config = {
            .unit_id = ADC_UNIT_1,
            .ulp_mode = ADC_ULP_MODE_DISABLE,
        };
        ESP_ERROR_CHECK(adc_oneshot_new_unit(&init_config, &adc_handle_));

        // 配置 ADC 通道
        adc_oneshot_chan_cfg_t config = {
            .atten = ADC_ATTEN_DB_12,
            .bitwidth = ADC_BITWIDTH_DEFAULT,
        };
        ESP_ERROR_CHECK(adc_oneshot_config_channel(adc_handle_, BATTERY_ADC_CHANNEL, &config));
        ESP_ERROR_CHECK(adc_oneshot_config_channel(adc_handle_, BATTERY_REF_ADC_CHANNEL, &config));
        ESP_ERROR_CHECK(adc_oneshot_config_channel(adc_handle_, VOLUME_KEY_ADC_CHANNEL, &config));

        // 尝试初始化校准 (ESP32-S3 使用 curve_fitting)
        adc_cali_curve_fitting_config_t cali_config = {
            .unit_id = ADC_UNIT_1,
            .atten = ADC_ATTEN_DB_12,
            .bitwidth = ADC_BITWIDTH_DEFAULT,
        };
        esp_err_t ret = adc_cali_create_scheme_curve_fitting(&cali_config, &adc_cali_handle_);
        if (ret == ESP_OK) {
            ESP_LOGI(TAG, "ADC calibration initialized");
        } else {
            ESP_LOGW(TAG, "ADC calibration not available");
            adc_cali_handle_ = nullptr;
        }

        adc_mutex_ = xSemaphoreCreateMutex();
        assert(adc_mutex_ != nullptr);

        // 创建 ADC 读取任务
        xTaskCreate(adc_read_task, "adc_read", 4096, this, 5, &adc_task_handle_);
        xTaskCreatePinnedToCore(volume_key_task, "volume_key", 4096, this, 6, &volume_key_task_handle_, 1);
        ESP_LOGI(TAG, "ADC monitoring task started for IO3/IO4 battery sampling");
        ESP_LOGI(TAG, "Volume key task started on CPU1");
    }

    void InitializeSpi() {
        spi_bus_config_t buscfg = {};
        buscfg.mosi_io_num = DISPLAY_MOSI_PIN;
        buscfg.miso_io_num = GPIO_NUM_NC;
        buscfg.sclk_io_num = DISPLAY_CLK_PIN;
        buscfg.quadwp_io_num = GPIO_NUM_NC;
        buscfg.quadhd_io_num = GPIO_NUM_NC;
        buscfg.max_transfer_sz = DISPLAY_WIDTH * DISPLAY_HEIGHT * sizeof(uint16_t);
        ESP_ERROR_CHECK(spi_bus_initialize(SPI3_HOST, &buscfg, SPI_DMA_CH_AUTO));
    }

    void InitializeLcdDisplay() {
        esp_lcd_panel_io_handle_t panel_io = nullptr;
        esp_lcd_panel_handle_t panel = nullptr;

        ESP_LOGD(TAG, "Install panel IO");
        esp_lcd_panel_io_spi_config_t io_config = {};
        io_config.cs_gpio_num = DISPLAY_CS_PIN;
        io_config.dc_gpio_num = DISPLAY_DC_PIN;
        io_config.spi_mode = DISPLAY_SPI_MODE;
        io_config.pclk_hz = 40 * 1000 * 1000;
        io_config.trans_queue_depth = 10;
        io_config.lcd_cmd_bits = 8;
        io_config.lcd_param_bits = 8;

        if (esp_lcd_new_panel_io_spi(SPI3_HOST, &io_config, &panel_io) != ESP_OK) {
            ESP_LOGE(TAG, "Failed to create panel IO");
            display_ = new NoDisplay();
            return;
        }

        ESP_LOGD(TAG, "Install LCD driver");
        esp_lcd_panel_dev_config_t panel_config = {};
        panel_config.reset_gpio_num = DISPLAY_RST_PIN;
        panel_config.rgb_ele_order = DISPLAY_RGB_ORDER;
        panel_config.bits_per_pixel = 16;

        if (esp_lcd_new_panel_st7789(panel_io, &panel_config, &panel) != ESP_OK) {
            ESP_LOGE(TAG, "Failed to create panel");
            display_ = new NoDisplay();
            return;
        }

        esp_lcd_panel_reset(panel);
        esp_lcd_panel_init(panel);
        esp_lcd_panel_invert_color(panel, DISPLAY_INVERT_COLOR);
        esp_lcd_panel_swap_xy(panel, DISPLAY_SWAP_XY_1);
        esp_lcd_panel_mirror(panel, DISPLAY_MIRROR_X_1, DISPLAY_MIRROR_Y_1);

        display_ = new ZhengchenMinicamLcdDisplay(panel_io, panel,
                                    DISPLAY_WIDTH_1, DISPLAY_HEIGHT_1,
                                    DISPLAY_OFFSET_X, DISPLAY_OFFSET_Y,
                                    DISPLAY_MIRROR_X_1, DISPLAY_MIRROR_Y_1,
                                    DISPLAY_SWAP_XY_1);
    }

    void InitializeButtons() {
        boot_button_.OnClick([this]() {
            NoteUserActivity(true);
            auto* display = GetMinicamDisplay();
            if (display != nullptr && display->IsSettingsMenuVisible()) {
                display->ActivateSelectedMenuItem();
                return;
            }
            if (display != nullptr && display->IsPreviewVisible()) {
                display->DismissPreview();
                return;
            }

            auto& app = Application::GetInstance();
            app.ToggleChatState();
        });

        boot_button_.OnDoubleClick([this]() {
            NoteUserActivity(true);
            ToggleSettingsMenu();
        });

        boot_button_.OnLongPress([this]() {
            auto* disp = GetMinicamDisplay();
            if (disp == nullptr) {
                return;
            }
            const auto mode = disp->GetScreenSleepMode();
            if (mode == ScreenSleepMode::Awake) {
                EnterManualScreenSleep(ScreenSleepMode::MonochromeClock);
            } else if (mode == ScreenSleepMode::MonochromeClock) {
                EnterManualScreenSleep(ScreenSleepMode::Blackout);
            } else {
                NoteUserActivity(true);
            }
        });
    }

    void InitializeCamera() {
        camera_config_t config = {};
        config.ledc_channel = LEDC_CHANNEL_2;
        config.ledc_timer   = LEDC_TIMER_2;
        config.pin_d0       = CAMERA_PIN_D0;
        config.pin_d1       = CAMERA_PIN_D1;
        config.pin_d2       = CAMERA_PIN_D2;
        config.pin_d3       = CAMERA_PIN_D3;
        config.pin_d4       = CAMERA_PIN_D4;
        config.pin_d5       = CAMERA_PIN_D5;
        config.pin_d6       = CAMERA_PIN_D6;
        config.pin_d7       = CAMERA_PIN_D7;
        config.pin_xclk     = CAMERA_PIN_XCLK;
        config.pin_pclk     = CAMERA_PIN_PCLK;
        config.pin_vsync    = CAMERA_PIN_VSYNC;
        config.pin_href     = CAMERA_PIN_HREF;
        config.pin_sccb_sda = -1;
        config.pin_sccb_scl = -1;
        config.sccb_i2c_port= I2C_NUM_0;
        config.pin_pwdn     = CAMERA_PIN_PWDN;
        config.pin_reset    = CAMERA_PIN_RESET;
        config.xclk_freq_hz = 20000000;
        config.pixel_format = PIXFORMAT_RGB565;
        config.frame_size   = FRAMESIZE_VGA;
        config.jpeg_quality = 12;
        config.fb_count     = 2;
        config.fb_location  = CAMERA_FB_IN_PSRAM;
        config.grab_mode    = CAMERA_GRAB_LATEST;

        // Powered down by default; lazily powers on for capture/explain and shuts down after 15s idle
        camera_ = new LazyEsp32Camera(config);
    }

    void InitializeTools() {
        auto &mcp_server = McpServer::GetInstance();

        auto* minicam_display = GetMinicamDisplay();
        if (minicam_display != nullptr) {
            minicam_display->SetAecHandlers(
                []() -> bool {
                    return Application::GetInstance().GetAecMode() != kAecOff;
                },
                [this]() {
                    ToggleAec();
                });
            minicam_display->SetOrientationHandlers(
                [minicam_display]() -> bool {
                    return minicam_display->IsLandscape();
                },
                [this]() {
                    ToggleOrientation();
                });
            minicam_display->SetReprovisionCallback([this]() {
                ReprovisionNetwork();
            });
            minicam_display->SetWeatherRefreshCallback([this]() {
                weather_service_.TriggerRefreshNow();
            });
            // Fetch real local weather once on boot after WiFi joins, then refresh once every 1 hour
            weather_service_.Start([this](MangoWeather wx, int temp_c) {
                auto* disp = GetMinicamDisplay();
                if (disp != nullptr) {
                    disp->OnLiveWeatherUpdated(wx, temp_c);
                }
            });
        }

        auto apply_room_time_mode = [](ZhengchenMinicamLcdDisplay* disp, const std::string& raw, bool notify) -> bool {
            if (disp == nullptr) return false;
            std::string val;
            val.reserve(raw.size());
            for (unsigned char ch : raw) {
                if (!std::isspace(ch)) {
                    val.push_back(static_cast<char>(std::tolower(ch)));
                }
            }
            if (val == "auto") {
                disp->SetRoomTimeMode(MangoTimeMode::Auto);
                if (notify) disp->ShowNotification("光照: 自动");
                return true;
            }
            if (val == "day" || val == "light") {
                disp->SetRoomTimeMode(MangoTimeMode::Day);
                if (notify) disp->ShowNotification("光照: 白天");
                return true;
            }
            if (val == "dusk" || val == "sunset") {
                disp->SetRoomTimeMode(MangoTimeMode::Dusk);
                if (notify) disp->ShowNotification("光照: 黄昏");
                return true;
            }
            if (val == "night" || val == "dark") {
                disp->SetRoomTimeMode(MangoTimeMode::Night);
                if (notify) disp->ShowNotification("光照: 暖灯夜晚");
                return true;
            }
            return false;
        };

        // 覆盖官方 self.screen.set_theme：直接切换 Mango 小屋时段光照主题（自动跟随时间 / 白天 / 黄昏 / 暖灯夜晚，并兼容 light/dark）
        mcp_server.AddTool("self.screen.set_theme",
            "Set Mango room screen lighting theme / time of day. "
            "Supported values: `auto` (follow real local time: day before 17:00, dusk 17:00-19:30, warm-lamp night 19:30-06:00), "
            "`day` (or `light`), `dusk` (sunset), `night` (or `dark`).",
            PropertyList({
                Property("theme", kPropertyTypeString)
            }),
            [this, apply_room_time_mode](const PropertyList& properties) -> ReturnValue {
                NoteUserActivity(false);
                auto theme_name = properties["theme"].value<std::string>();
                return apply_room_time_mode(GetMinicamDisplay(), theme_name, true);
            });

        // 小屋场景控制工具（可让 AI 控制 Mango 作息、窗外演示天气或时段光照）
        mcp_server.AddTool("self.room.set_mode",
            "Switch Mango's room activity (auto/study/play/sleep), demo weather (auto/sunny/cloudy/rain/snow), or lighting time (auto/day/dusk/night)",
            PropertyList({
                Property("activity", kPropertyTypeString, std::string("")),
                Property("weather", kPropertyTypeString, std::string("")),
                Property("time", kPropertyTypeString, std::string(""))
            }),
            [this, apply_room_time_mode](const PropertyList& properties) {
                NoteUserActivity(false);
                auto* disp = GetMinicamDisplay();
                if (disp == nullptr) return false;
                std::string act = properties["activity"].value<std::string>();
                if (act == "auto") disp->SetRoomActivity(MangoActivity::Auto);
                else if (act == "study") disp->SetRoomActivity(MangoActivity::Study);
                else if (act == "play") disp->SetRoomActivity(MangoActivity::Play);
                else if (act == "sleep") disp->SetRoomActivity(MangoActivity::Sleep);

                std::string wx = properties["weather"].value<std::string>();
                if (wx == "auto") disp->ClearRoomWeatherManual();
                else if (wx == "sunny") disp->SetRoomWeatherManual(MangoWeather::Sunny);
                else if (wx == "cloudy") disp->SetRoomWeatherManual(MangoWeather::Cloudy);
                else if (wx == "rain") disp->SetRoomWeatherManual(MangoWeather::Rain);
                else if (wx == "snow") disp->SetRoomWeatherManual(MangoWeather::Snow);

                std::string tm = properties["time"].value<std::string>();
                if (!tm.empty()) {
                    apply_room_time_mode(disp, tm, false);
                }
                return true;
            });

        // 对话结束回调：若用户要求顺手熄屏，播完告别语并关通道后自动进入待机息屏
        Application::GetInstance().SetPostCloseCallback([this](bool sleep_after) {
            if (sleep_after) {
                EnterManualScreenSleep();
            }
        });

        // 主动退出唤醒 / 结束对话工具（播完告别语后自动关闭音频通道回到待机唤醒监听）
        mcp_server.AddTool("self.chat.end",
            "End the current voice conversation and return the device to standby / wake-word mode right after finishing your brief goodbye reply. "
            "Call this when the user says goodbye or asks you to stop listening, pause, rest, or sleep (e.g. 再见, 拜拜, 退下吧, 先聊到这, 不用听了, 去休息吧, 晚安). "
            "Set `sleep_screen` to true if the user also wants to turn off / dim the screen or say goodnight.",
            PropertyList({
                Property("sleep_screen", kPropertyTypeBoolean, false)
            }),
            [](const PropertyList& properties) -> ReturnValue {
                const bool sleep_screen = properties["sleep_screen"].value<bool>();
                Application::GetInstance().RequestCloseAfterReply(sleep_screen);
                return std::string("OK: Say a short warm goodbye now; the audio session will close automatically right after your speech finishes.");
            });

        // 语音切换待机息屏模式（黑白 Mango 时钟 / 0% 彻底全黑 / 唤醒彩色小屋）
        mcp_server.AddTool("self.screen.set_sleep",
            "Switch the display mode: `clock` (or `sleep`) for monochrome Pixel Mango standby clock with soft dim backlight, "
            "`blackout` (or `off`) for complete 0% pitch-black screen off, or `wake` (or `on`) to return to the active Mango room. "
            "Works even while USB charging.",
            PropertyList({
                Property("mode", kPropertyTypeString)
            }),
            [this](const PropertyList& properties) -> ReturnValue {
                std::string m = properties["mode"].value<std::string>();
                for (auto& ch : m) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
                if (m == "clock" || m == "sleep" || m == "aod") {
                    EnterManualScreenSleep(ScreenSleepMode::MonochromeClock);
                    return true;
                }
                if (m == "blackout" || m == "off" || m == "dark") {
                    EnterManualScreenSleep(ScreenSleepMode::Blackout);
                    return true;
                }
                if (m == "wake" || m == "on") {
                    NoteUserActivity(true);
                    return true;
                }
                return false;
            });

        // 添加摄像头拍照工具
        mcp_server.AddTool("self.camera.capture",
            "Capture a photo with the camera and display it",
            PropertyList(),
            [this](const PropertyList& properties) {
                if (camera_ && camera_->Capture()) {
                    ESP_LOGI(TAG, "Camera capture successful");
                    return true;
                } else {
                    ESP_LOGE(TAG, "Camera capture failed");
                    return false;
                }
            });
    }

public:
    zhengchen_minicam()
        : boot_button_(BOOT_BUTTON_GPIO),
          volume_up_button_(VOLUME_UP_BUTTON_GPIO),
          volume_down_button_(VOLUME_DOWN_BUTTON_GPIO),
          camera_(nullptr),
          adc_handle_(nullptr),
          adc_cali_handle_(nullptr),
          adc_task_handle_(nullptr),
          volume_key_task_handle_(nullptr),
          adc_mutex_(nullptr),
          display_(nullptr) {
        InitializeStateOutput();
        last_activity_us_.store(esp_timer_get_time(), std::memory_order_relaxed);
        InitializeI2c();
        InitializeADC();
        InitializeSpi();
        InitializeLcdDisplay();
        if (DISPLAY_BACKLIGHT_PIN != GPIO_NUM_NC) {
            GetBacklight()->RestoreBrightness();
        }
        InitializeButtons();
        InitializeCamera();
        InitializeTools();
#if CONFIG_PM_ENABLE
        // Hold 240 MHz lock during boot / Wi-Fi scan / WPA3 handshake / activation;
        // UpdateStateOutput() releases it once connected & idle so standby saves ~25-35 mA.
        esp_pm_lock_handle_t boost_lock = nullptr;
        if (esp_pm_lock_create(ESP_PM_CPU_FREQ_MAX, 0, "minicam_active", &boost_lock) == ESP_OK &&
            boost_lock != nullptr) {
            esp_pm_lock_acquire(boost_lock);
            cpu_boost_held_ = true;
            cpu_boost_lock_.store(boost_lock, std::memory_order_release);
        }
        // Dynamic Frequency Scaling (80-240 MHz) without aggressive tickless light sleep
        // so I2S audio / AFE wake-word & LEDC PWM backlight stay glitch-free while saving ~25-35 mA idle.
        esp_pm_config_t pm_cfg = {
            .max_freq_mhz = 240,
            .min_freq_mhz = 80,
            .light_sleep_enable = false,
        };
        esp_err_t pm_err = esp_pm_configure(&pm_cfg);
        if (pm_err == ESP_OK) {
            ESP_LOGI(TAG, "DFS power management enabled (80-240 MHz, light_sleep=off, boot_boost=on)");
        } else {
            ESP_LOGW(TAG, "esp_pm_configure failed: %s", esp_err_to_name(pm_err));
        }
#endif
    }

    virtual Led* GetLed() override {
        static SingleLed led(BUILTIN_LED_GPIO);
        return &led;
    }

    virtual Display* GetDisplay() override {
        return display_;
    }

    virtual AudioCodec* GetAudioCodec() override {
        static Es8388AudioCodec audio_codec(
            codec_i2c_bus_, I2C_NUM_0, AUDIO_INPUT_SAMPLE_RATE,
            AUDIO_OUTPUT_SAMPLE_RATE, AUDIO_I2S_GPIO_MCLK, AUDIO_I2S_GPIO_BCLK,
            AUDIO_I2S_GPIO_WS, AUDIO_I2S_GPIO_DOUT, AUDIO_I2S_GPIO_DIN,
            AUDIO_CODEC_PA_PIN, AUDIO_CODEC_ES8388_ADDR, AUDIO_INPUT_REFERENCE);
        return &audio_codec;
    }

    virtual Backlight* GetBacklight() override {
        if (DISPLAY_BACKLIGHT_PIN != GPIO_NUM_NC) {
            static PwmBacklight backlight(DISPLAY_BACKLIGHT_PIN, DISPLAY_BACKLIGHT_OUTPUT_INVERT);
            return &backlight;
        }
        return nullptr;
    }

    virtual std::string GetDeviceStatusJson() override {
        auto root = cJSON_CreateObject();

        auto audio_speaker = cJSON_CreateObject();
        if (auto codec = GetAudioCodec()) {
            cJSON_AddNumberToObject(audio_speaker, "volume", codec->output_volume());
        }
        cJSON_AddItemToObject(root, "audio_speaker", audio_speaker);

        auto screen = cJSON_CreateObject();
        if (auto backlight = GetBacklight()) {
            cJSON_AddNumberToObject(screen, "brightness", backlight->brightness());
        }
        if (auto* minicam_display = GetMinicamDisplay()) {
            cJSON_AddStringToObject(screen, "theme", minicam_display->GetRoomTimeModeString().c_str());
        } else if (auto display = GetDisplay(); display && display->height() > 64) {
            if (auto theme = display->GetTheme()) {
                cJSON_AddStringToObject(screen, "theme", theme->name().c_str());
            }
        }
        cJSON_AddItemToObject(root, "screen", screen);

        auto network = cJSON_CreateObject();
        auto& wifi = WifiManager::GetInstance();
        cJSON_AddStringToObject(network, "type", "wifi");
        cJSON_AddStringToObject(network, "ssid", wifi.GetSsid().c_str());
        int rssi = wifi.GetRssi();
        const char* signal = rssi >= -60 ? "strong" : (rssi >= -70 ? "medium" : "weak");
        cJSON_AddStringToObject(network, "signal", signal);
        cJSON_AddItemToObject(root, "network", network);

        auto battery = cJSON_CreateObject();
        cJSON_AddNumberToObject(battery, "level", battery_percent_);
        cJSON_AddBoolToObject(battery, "charging", is_charging_);
        cJSON_AddItemToObject(root, "battery", battery);

        auto str = cJSON_PrintUnformatted(root);
        std::string result(str);
        cJSON_free(str);
        cJSON_Delete(root);
        return result;
    }

    virtual bool GetBatteryLevel(int& level, bool& charging, bool& discharging) override {
        level = battery_percent_;
        charging = is_charging_;
        discharging = !charging;
        return true;
    }

    virtual Camera* GetCamera() override {
        return camera_;
    }
};

DECLARE_BOARD(zhengchen_minicam);
