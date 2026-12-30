#include "mango_weather_service.h"

#include "board.h"
#include <cJSON.h>
#include <esp_log.h>
#include <wifi_manager.h>

#include <cmath>
#include <cstdio>
#include <string>

#define TAG "MangoWeather"

namespace {
constexpr int kRefreshIntervalSec = 3600;  // Strictly once per hour after initial boot fetch!
constexpr int kRetryDelaySec = 60;
}

MangoWeatherService::~MangoWeatherService() {
    stop_requested_ = true;
}

void MangoWeatherService::Start(Callback on_update) {
    if (task_handle_ != nullptr) {
        return;
    }
    on_update_ = std::move(on_update);
    stop_requested_ = false;
    xTaskCreatePinnedToCore(TaskEntry, "mango_wx", 6144, this, 2, &task_handle_, 0);
}

void MangoWeatherService::TriggerRefreshNow() {
    refresh_requested_ = true;
}

void MangoWeatherService::TaskEntry(void* arg) {
    static_cast<MangoWeatherService*>(arg)->RunLoop();
    vTaskDelete(nullptr);
}

MangoWeather MangoWeatherService::MapWmoCode(int code) {
    if (code == 0 || code == 1) return MangoWeather::Sunny;
    if (code == 2 || code == 3 || code == 45 || code == 48) return MangoWeather::Cloudy;
    if ((code >= 71 && code <= 77) || code == 85 || code == 86) return MangoWeather::Snow;
    if ((code >= 51 && code <= 67) || (code >= 80 && code <= 82) || (code >= 95 && code <= 99)) {
        return MangoWeather::Rain;
    }
    return MangoWeather::Cloudy;
}

bool MangoWeatherService::FetchOnce(MangoWeather& out_weather, int& out_temp_c) {
    auto network = Board::GetInstance().GetNetwork();
    if (network == nullptr) {
        return false;
    }

    // 1. Resolve approximate city coordinates once on boot via fast plain-HTTP IP geolocation
    if (!has_coords_) {
        auto http = network->CreateHttp(0);
        if (http) {
            http->SetHeader("User-Agent", "zhijian-mango/1.0");
            if (http->Open("GET", "http://ip-api.com/json/?fields=status,lat,lon")) {
                if (http->GetStatusCode() == 200) {
                    std::string body = http->ReadAll();
                    cJSON* root = cJSON_Parse(body.c_str());
                    if (root) {
                        cJSON* st = cJSON_GetObjectItem(root, "status");
                        cJSON* jlat = cJSON_GetObjectItem(root, "lat");
                        cJSON* jlon = cJSON_GetObjectItem(root, "lon");
                        if (cJSON_IsString(st) && std::string(st->valuestring) == "success" &&
                            cJSON_IsNumber(jlat) && cJSON_IsNumber(jlon)) {
                            lat_ = jlat->valuedouble;
                            lon_ = jlon->valuedouble;
                            has_coords_ = true;
                            ESP_LOGI(TAG, "Resolved IP location: lat=%.4f lon=%.4f", lat_, lon_);
                        }
                        cJSON_Delete(root);
                    }
                }
                http->Close();
            }
        }
    }

    // 2. Fetch live current weather + temperature from Open-Meteo over plain HTTP (zero TLS RAM overhead!)
    char url[192];
    std::snprintf(url, sizeof(url),
                  "http://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f&current=weather_code,temperature_2m",
                  lat_, lon_);

    auto http = network->CreateHttp(0);
    if (!http) {
        return false;
    }
    http->SetHeader("User-Agent", "zhijian-mango/1.0");
    if (!http->Open("GET", url)) {
        ESP_LOGW(TAG, "Failed to open weather URL");
        return false;
    }
    int status = http->GetStatusCode();
    if (status != 200) {
        ESP_LOGW(TAG, "Weather HTTP status=%d", status);
        http->Close();
        return false;
    }
    std::string body = http->ReadAll();
    http->Close();

    cJSON* root = cJSON_Parse(body.c_str());
    if (!root) {
        return false;
    }
    bool ok = false;
    cJSON* cur = cJSON_GetObjectItem(root, "current");
    if (cJSON_IsObject(cur)) {
        cJSON* jcode = cJSON_GetObjectItem(cur, "weather_code");
        cJSON* jtemp = cJSON_GetObjectItem(cur, "temperature_2m");
        if (cJSON_IsNumber(jcode) && cJSON_IsNumber(jtemp)) {
            out_weather = MapWmoCode(jcode->valueint);
            out_temp_c = static_cast<int>(std::lround(jtemp->valuedouble));
            ok = true;
            ESP_LOGI(TAG, "Live weather updated: wmo=%d -> mode=%d, temp=%dC",
                     jcode->valueint, static_cast<int>(out_weather), out_temp_c);
        }
    }
    cJSON_Delete(root);
    return ok;
}

void MangoWeatherService::RunLoop() {
    // Wait until WiFi connects on boot
    while (!stop_requested_ && !WifiManager::GetInstance().IsConnected()) {
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
    // Brief grace period after WiFi join so OTA & MQTT connect first cleanly
    vTaskDelay(pdMS_TO_TICKS(2500));

    int boot_retries = 0;
    while (!stop_requested_) {
        refresh_requested_ = false;
        int wait_sec = kRefreshIntervalSec;

        if (WifiManager::GetInstance().IsConnected()) {
            MangoWeather wx = MangoWeather::Sunny;
            int temp_c = 22;
            if (FetchOnce(wx, temp_c)) {
                boot_retries = 3;  // Boot fetch succeeded -> switch to strict 1-hour cadence!
                if (on_update_) {
                    on_update_(wx, temp_c);
                }
            } else if (boot_retries < 3) {
                boot_retries++;
                wait_sec = kRetryDelaySec;
            }
        } else {
            wait_sec = 30;
        }

        for (int s = 0; s < wait_sec && !stop_requested_; s += 5) {
            if (refresh_requested_.exchange(false)) {
                break;
            }
            vTaskDelay(pdMS_TO_TICKS(5000));
        }
    }
}
