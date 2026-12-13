// Akilli Saksi - portable irrigation controller core (Concept 1, Nem Dongusu)
// Plain C++11, no Arduino or OS calls: the same file is compiled for the ESP32
// target and natively for software-in-the-loop (SIL) tests.
#pragma once
#include <stdint.h>

namespace saksi {

enum State : uint8_t { IDLE = 0, SOAKING = 1, LOCKED = 2 };

enum Fault : uint8_t {
  F_NONE = 0,
  F_SENSOR_DISCONNECTED = 1,  // raw ADC near 0 V (1 MOhm pull-down)
  F_OUT_OF_RANGE = 2,         // raw outside calibrated window
  F_TANK_LOW = 3,             // float switch reports "low"
  F_STUCK = 4,                // identical raw readings
  F_NO_RESPONSE = 5,          // 3 doses without expected moisture rise
  F_DAILY_LIMIT = 6           // warning only: rolling 24 h cap pauses dosing
};

struct Profile {
  float lower;        // W % lower threshold
  float upper;        // W % upper threshold
  float fill_target;  // W % at which a watering episode ends
};

struct Config {
  // sensing
  uint16_t sample_period_s;   // ADC read period
  uint8_t  avg_n;             // samples averaged for one moisture value
  uint8_t  update_n;          // recompute the average every update_n samples
  uint8_t  stuck_n;           // identical raw readings that mean "stuck"
  uint8_t  range_n;           // consecutive out-of-range readings for a fault
  uint16_t adc_air;           // two-point calibration: probe in air
  uint16_t adc_water;         // two-point calibration: probe in water
  uint16_t adc_margin;        // valid window = [adc_water - m, adc_air + m]
  uint16_t adc_disconnect;    // below this = disconnected (pull-down)
  float    theta_wp;          // volumetric water content at wilting point
  float    theta_fc;          // volumetric water content at field capacity
  // watering
  float    guard;             // W points added to the lower threshold
  float    dose_ml;           // nominal dose
  float    flow_ml_s;         // nominal pump flow used to time the dose
  uint32_t soak_s;            // wait after each dose
  float    taw_ml;            // total available water of the pot
  float    daily_cap_ml;      // last line of defence
  float    noresp_fraction;   // lock if rise over 3 doses < fraction x expected
  // telemetry
  uint32_t telemetry_period_s;
};

Config default_config();

struct Output {
  uint32_t pump_ms;     // >0: switch relay on for this many ms now
  uint8_t  state;
  uint8_t  fault;
  float    w_avg;       // latest averaged moisture (W %), NAN if none yet
  uint8_t  w_valid;
  uint8_t  display_updated;  // local OLED text refreshed on this tick
  uint8_t  warning;          // F_DAILY_LIMIT while the 24 h cap pauses dosing
};

// One telemetry record: 32 bytes (fits 1440 records = 24 h in 46,080 bytes)
struct __attribute__((packed)) Record {
  uint32_t t_s;          // device time, s
  int16_t  w_x10;        // W % x10
  int16_t  temp_x10;     // deg C x10
  uint16_t rh_x10;       // % x10
  uint16_t light;        // lux
  uint8_t  tank_ok;
  uint8_t  state;
  uint8_t  fault;
  uint8_t  doses_24h;
  float    pumped_ml_total;
  uint32_t last_dose_t_s;
  uint16_t raw_avg;      // mean raw ADC of the last moisture value (calibration wizard)
  uint8_t  reserved[6];
};

// Optional receiver for telemetry records (target code: publish on MQTT).
// live = record of this period; replay = buffered record sent after a reconnect.
typedef void (*RecordSink)(const Record& r, bool replay, void* ctx);

static const uint16_t BUF_CAP = 1440;

class Controller {
 public:
  Controller(const Config& c, const Profile& p);
  // Call once per sample period.
  Output tick(uint32_t now_s, uint16_t raw_adc, bool tank_ok, bool connected,
              float temp_c, float rh, float light_lux);
  void reset_lock();               // user command on saksi/{id}/komut (never retained)
  // Called once at start-up with the fault code saved in flash (NVS) by the
  // target code whenever a lock starts, so a reboot cannot release a lock.
  void restore_lock(Fault f, uint32_t now);
  void set_profile(const Profile& p);  // only from the ayar topic (panel account)
  void set_calibration(uint16_t adc_air, uint16_t adc_water);  // two-point wizard (ayar)
  void set_sink(RecordSink fn, void* ctx) { sink_ = fn; sink_ctx_ = ctx; }
  const Profile& profile() const { return p_; }
  const Config& config() const { return c_; }

  // statistics for tests
  uint32_t doses() const { return doses_; }
  float pumped_nominal_ml() const { return pumped_ml_; }
  uint32_t published() const { return published_; }
  uint32_t replayed() const { return replayed_; }
  uint32_t dropped() const { return dropped_; }
  uint16_t buffered() const { return buf_count_; }
  uint32_t display_updates() const { return display_updates_; }
  uint32_t lock_time_s() const { return lock_t_; }
  uint32_t last_replay_span_s() const { return last_replay_span_; }
  uint32_t cap_hits() const { return cap_hits_; }

 private:
  float raw_to_w(float raw) const;
  void lock(Fault f, uint32_t now);
  bool start_dose(uint32_t now, Output& o);  // false if the 24 h cap pauses it
  float pumped_last_24h(uint32_t now) const;
  Record make_record(uint32_t now, bool tank_ok, float t, float rh, float lux) const;
  void push_record(const Record& r);
  void flush(uint32_t now);

  Config c_;
  Profile p_;
  State state_ = IDLE;
  Fault fault_ = F_NONE;
  // sampling
  uint16_t raw_hist_[16] = {0};
  uint8_t raw_n_ = 0;          // valid entries in raw_hist_
  uint8_t stuck_run_ = 1;
  uint16_t last_raw_ = 0xFFFF;
  uint8_t range_run_ = 0;
  uint8_t disc_run_ = 0;
  float w_avg_ = -1000.f;
  bool w_valid_ = false;
  uint8_t since_avg_ = 0;
  // watering
  uint32_t soak_until_ = 0;
  uint8_t episode_doses_ = 0;
  float w_before_[3] = {0, 0, 0};  // W before the last three doses
  uint32_t doses_ = 0;
  float pumped_ml_ = 0;
  uint32_t dose_t_[64] = {0};      // ring of dose times for the 24 h cap
  uint8_t dose_head_ = 0;
  uint32_t last_dose_t_ = 0;
  uint32_t lock_t_ = 0;
  // telemetry ring buffer
  Record buf_[BUF_CAP];
  uint16_t buf_head_ = 0, buf_count_ = 0;
  uint32_t next_tel_ = 0;
  bool was_connected_ = true;
  uint32_t published_ = 0, replayed_ = 0, dropped_ = 0, last_replay_span_ = 0;
  uint32_t display_updates_ = 0;
  uint32_t cap_hits_ = 0;
  bool cap_blocked_ = false;
  float last_t_ = 0, last_rh_ = 0, last_lux_ = 0;
  float raw_avg_ = 0;
  RecordSink sink_ = nullptr;
  void* sink_ctx_ = nullptr;
};

}  // namespace saksi
