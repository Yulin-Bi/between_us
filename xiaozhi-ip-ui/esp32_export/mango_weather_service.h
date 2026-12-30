#pragma once

#include "mango_room_engine.h"

#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <atomic>
#include <functional>

class MangoWeatherService {
public:
    using Callback = std::function<void(MangoWeather weather, int temp_c)>;

    MangoWeatherService() = default;
    ~MangoWeatherService();

    void Start(Callback on_update);
    void TriggerRefreshNow();

private:
    static void TaskEntry(void* arg);
    void RunLoop();
    bool FetchOnce(MangoWeather& out_weather, int& out_temp_c);
    static MangoWeather MapWmoCode(int wmo_code);

    Callback on_update_;
    TaskHandle_t task_handle_ = nullptr;
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> refresh_requested_{false};

    bool has_coords_ = false;
    double lat_ = 39.9042;
    double lon_ = 116.4074;
};
