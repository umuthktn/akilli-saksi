// Akilli Saksi - device application layer (portable C++11).
// Everything the ESP32 does besides talking to the hardware: plant profiles,
// MQTT topics and JSON messages, events, settings from the panel, saving the
// lock in flash (NVS) and the OLED text. The same file runs on the ESP32
// (Wokwi sketch) and on the PC (virtual device), so both behave identically.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "controller.h"

namespace saksi {

struct PlantProfile {
  const char* name;
  float lower, upper;   // W % band
};
extern const PlantProfile PROFILES[3];  // succulent, pothos, fern

// What survives a restart (ESP32: Preferences / NVS; PC: a JSON file).
struct Saved {
  uint8_t  lock_fault;        // fault code of an active lock, 0 = none (report P5)
  char     profile[12];
  float    lower, upper;      // band; fill target = upper - 12
  uint16_t adc_air, adc_water;
  char     last_cmd_id[24];   // last komut id: a repeated id is ignored (report P4)
};
Saved default_saved();

// Implemented by the host: ESP32 glue or the PC wrapper.
class Platform {
 public:
  virtual ~Platform() {}
  virtual void publish(const char* topic, const char* payload, bool retain) = 0;
  virtual void save(const Saved& s) = 0;
  virtual uint64_t wall_ms() { return 0; }   // real time for latency checks, 0 if unknown
};

struct AppOutput {
  uint32_t pump_ms;     // >0: switch the relay on for this long (device time), one-shot timer
  uint8_t  state, fault;
  float    w;           // NAN while no valid value
  bool     display;     // OLED text changed
};

class DeviceApp {
 public:
  DeviceApp(const char* device_id, Platform& pf);
  // saved: what was read from flash, or nullptr on a first start.
  void begin(const Saved* saved, uint32_t now, uint16_t speed, bool simulated);
  AppOutput tick(uint32_t now, uint16_t raw, bool tank_ok, bool connected,
                 float temp_c, float rh, float lux);
  void on_connect(uint32_t now);     // publish "online" (retained)
  void on_message(const char* topic, const char* payload, uint32_t now);

  // MQTT last will: "offline" on saksi/{id}/durum, retained
  const char* will_topic() const { return t_durum_; }
  const char* will_payload() const { return "{\"state\":\"offline\"}"; }
  const char* topic_ayar() const { return t_ayar_; }
  const char* topic_komut() const { return t_komut_; }

  // OLED: up to 6 lines of 21 characters
  void display_lines(char out[6][22]) const;

  const Saved& saved() const { return saved_; }
  static void saved_to_json(const Saved& s, char* buf, size_t n);
  static bool saved_from_json(const char* json, Saved& s);

 private:
  static void sink(const Record& r, bool replay, void* ctx);
  void publish_record(const Record& r, bool replay);
  void event(uint32_t now, const char* type, float value, int code, const char* extra = "");
  void apply_settings(uint32_t now);
  void persist_lock(uint8_t fault);
  Profile core_profile() const;

  Platform& pf_;
  Controller ctl_;
  Saved saved_;
  char id_[24];
  char t_tel_[48], t_olay_[48], t_durum_[48], t_ayar_[48], t_komut_[48];
  uint16_t speed_ = 1;
  bool simulated_ = false;
  bool connected_ = false;
  uint8_t last_state_ = 0, last_fault_ = 0;
  bool last_warning_ = false;
  float w_ = 0;
  bool w_valid_ = false;
  bool tank_ok_ = true;
  float temp_ = 0, rh_ = 0, lux_ = 0;
  bool boot_pending_ = true;
  uint8_t boot_fault_ = 0;
};

// Small JSON helpers for the fixed message formats (no library needed).
bool json_number(const char* json, const char* key, float& out);
bool json_string(const char* json, const char* key, char* out, size_t n);

}  // namespace saksi
