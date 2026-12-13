// Akilli Saksi - device application layer. See device_app.h.
#include "device_app.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace saksi {

const PlantProfile PROFILES[3] = {
    {"succulent", 15.0f, 50.0f},
    {"pothos", 35.0f, 75.0f},
    {"fern", 55.0f, 90.0f},
};
static const float FILL_MARGIN = 12.0f;      // fill target = upper - 12 (report Eq. 6)
static const char* STATE_NAMES[3] = {"idle", "soaking", "locked"};
static const char* FAULT_TEXT[7] = {"", "E1 Sensor disc.", "E2 Out of range", "E3 Tank low",
                                    "E4 Sensor stuck", "E5 No response", "Daily limit"};

static void copy(char* dst, const char* src, size_t n) {
  snprintf(dst, n, "%s", src);
}

Saved default_saved() {
  Saved s;
  memset(&s, 0, sizeof(s));
  copy(s.profile, "pothos", sizeof(s.profile));
  s.lower = 35.0f;
  s.upper = 75.0f;
  Config c = default_config();
  s.adc_air = c.adc_air;
  s.adc_water = c.adc_water;
  return s;
}

// ---------------------------------------------------------------- JSON helpers
static const char* find_value(const char* json, const char* key) {
  char pat[32];
  snprintf(pat, sizeof(pat), "\"%s\"", key);
  const char* p = strstr(json, pat);
  if (!p) return nullptr;
  p += strlen(pat);
  while (*p == ' ' || *p == '\t') p++;
  if (*p != ':') return nullptr;
  p++;
  while (*p == ' ' || *p == '\t') p++;
  return p;
}

bool json_number(const char* json, const char* key, float& out) {
  const char* p = find_value(json, key);
  if (!p || !(*p == '-' || (*p >= '0' && *p <= '9'))) return false;
  out = strtof(p, nullptr);
  return true;
}

bool json_string(const char* json, const char* key, char* out, size_t n) {
  const char* p = find_value(json, key);
  if (!p || *p != '"') return false;
  p++;
  size_t i = 0;
  while (*p && *p != '"' && i + 1 < n) out[i++] = *p++;
  out[i] = 0;
  return *p == '"';
}

void DeviceApp::saved_to_json(const Saved& s, char* buf, size_t n) {
  snprintf(buf, n,
           "{\"lock_fault\":%u,\"profile\":\"%s\",\"lower\":%.1f,\"upper\":%.1f,"
           "\"adc_air\":%u,\"adc_water\":%u,\"last_cmd_id\":\"%s\"}",
           s.lock_fault, s.profile, s.lower, s.upper, s.adc_air, s.adc_water, s.last_cmd_id);
}

bool DeviceApp::saved_from_json(const char* json, Saved& s) {
  s = default_saved();
  float v;
  if (json_number(json, "lock_fault", v)) s.lock_fault = uint8_t(v);
  json_string(json, "profile", s.profile, sizeof(s.profile));
  if (json_number(json, "lower", v)) s.lower = v;
  if (json_number(json, "upper", v)) s.upper = v;
  if (json_number(json, "adc_air", v)) s.adc_air = uint16_t(v);
  if (json_number(json, "adc_water", v)) s.adc_water = uint16_t(v);
  json_string(json, "last_cmd_id", s.last_cmd_id, sizeof(s.last_cmd_id));
  return true;
}

// ---------------------------------------------------------------- app
DeviceApp::DeviceApp(const char* device_id, Platform& pf)
    : pf_(pf), ctl_(default_config(), Profile{35.0f, 75.0f, 63.0f}) {
  copy(id_, device_id, sizeof(id_));
  snprintf(t_tel_, sizeof(t_tel_), "saksi/%s/telemetri", id_);
  snprintf(t_olay_, sizeof(t_olay_), "saksi/%s/olay", id_);
  snprintf(t_durum_, sizeof(t_durum_), "saksi/%s/durum", id_);
  snprintf(t_ayar_, sizeof(t_ayar_), "saksi/%s/ayar", id_);
  snprintf(t_komut_, sizeof(t_komut_), "saksi/%s/komut", id_);
  saved_ = default_saved();
}

Profile DeviceApp::core_profile() const {
  return Profile{saved_.lower, saved_.upper, saved_.upper - FILL_MARGIN};
}

void DeviceApp::begin(const Saved* saved, uint32_t now, uint16_t speed, bool simulated) {
  speed_ = speed ? speed : 1;
  simulated_ = simulated;
  if (saved) saved_ = *saved;
  ctl_.set_profile(core_profile());
  ctl_.set_calibration(saved_.adc_air, saved_.adc_water);
  ctl_.set_sink(&DeviceApp::sink, this);
  if (saved_.lock_fault) {          // a reboot must not release a lock (report P5)
    ctl_.restore_lock(Fault(saved_.lock_fault), now);
    last_state_ = LOCKED;
    last_fault_ = saved_.lock_fault;
  }
  boot_fault_ = saved_.lock_fault;
  boot_pending_ = true;     // reported on the first connection
}

void DeviceApp::persist_lock(uint8_t fault) {
  if (saved_.lock_fault == fault) return;
  saved_.lock_fault = fault;
  pf_.save(saved_);
}

void DeviceApp::sink(const Record& r, bool replay, void* ctx) {
  static_cast<DeviceApp*>(ctx)->publish_record(r, replay);
}

void DeviceApp::publish_record(const Record& r, bool replay) {
  char w[16];
  if (r.w_x10 == int16_t(-32768)) snprintf(w, sizeof(w), "null");
  else snprintf(w, sizeof(w), "%.1f", r.w_x10 / 10.0f);
  char buf[400];
  int n = snprintf(buf, sizeof(buf),
                   "{\"t\":%lu,\"w\":%s,\"raw\":%u,\"temp\":%.1f,\"rh\":%.1f,\"light\":%u,\"tank\":%u,"
                   "\"pump\":%.0f,\"doses_24h\":%u,\"last_dose\":%lu,\"state\":\"%s\",\"fault\":%u,"
                   "\"profile\":\"%s\",\"lower\":%.1f,\"upper\":%.1f",
                   (unsigned long)r.t_s, w, r.raw_avg, r.temp_x10 / 10.0f, r.rh_x10 / 10.0f, r.light,
                   r.tank_ok, r.pumped_ml_total, r.doses_24h, (unsigned long)r.last_dose_t_s,
                   STATE_NAMES[r.state < 3 ? r.state : 0], r.fault, saved_.profile, saved_.lower,
                   saved_.upper);
  uint64_t wall = pf_.wall_ms();
  if (replay) n += snprintf(buf + n, sizeof(buf) - n, ",\"replay\":true");
  else if (wall) n += snprintf(buf + n, sizeof(buf) - n, ",\"sent\":%llu", (unsigned long long)wall);
  snprintf(buf + n, sizeof(buf) - n, "}");
  pf_.publish(t_tel_, buf, false);
}

void DeviceApp::event(uint32_t now, const char* type, float value, int code, const char* extra) {
  char buf[256];
  snprintf(buf, sizeof(buf), "{\"t\":%lu,\"type\":\"%s\",\"value\":%.1f,\"code\":%d%s}",
           (unsigned long)now, type, value, code, extra);
  pf_.publish(t_olay_, buf, false);
}

void DeviceApp::on_connect(uint32_t now) {
  char buf[200];
  snprintf(buf, sizeof(buf),
           "{\"state\":\"online\",\"id\":\"%s\",\"t\":%lu,\"speed\":%u,\"sim\":%s,\"fw\":\"1.0\"}",
           id_, (unsigned long)now, speed_, simulated_ ? "true" : "false");
  pf_.publish(t_durum_, buf, true);
  if (boot_pending_) {
    boot_pending_ = false;
    event(now, "boot", 0, boot_fault_);
  }
}

void DeviceApp::apply_settings(uint32_t now) {
  ctl_.set_profile(core_profile());
  ctl_.set_calibration(saved_.adc_air, saved_.adc_water);
  pf_.save(saved_);
  char extra[120];
  snprintf(extra, sizeof(extra), ",\"profile\":\"%s\",\"lower\":%.1f,\"upper\":%.1f,\"adc_air\":%u,\"adc_water\":%u",
           saved_.profile, saved_.lower, saved_.upper, saved_.adc_air, saved_.adc_water);
  event(now, "settings", 0, 0, extra);
}

static bool ends_with(const char* s, const char* suffix) {
  size_t a = strlen(s), b = strlen(suffix);
  return a >= b && strcmp(s + a - b, suffix) == 0;
}

void DeviceApp::on_message(const char* topic, const char* payload, uint32_t now) {
  if (ends_with(topic, "/ayar")) {
    // Settings from the panel account (retained; re-applying them is harmless).
    Saved s = saved_;
    char prof[12];
    if (json_string(payload, "profile", prof, sizeof(prof))) {
      for (int i = 0; i < 3; ++i)
        if (strcmp(prof, PROFILES[i].name) == 0) {
          copy(s.profile, prof, sizeof(s.profile));
          s.lower = PROFILES[i].lower;
          s.upper = PROFILES[i].upper;
        }
    }
    float v;
    if (json_number(payload, "lower", v)) s.lower = v;
    if (json_number(payload, "upper", v)) s.upper = v;
    if (json_number(payload, "adc_air", v)) s.adc_air = uint16_t(v);
    if (json_number(payload, "adc_water", v)) s.adc_water = uint16_t(v);
    bool band_ok = s.lower >= 5 && s.upper <= 95 && s.upper - s.lower >= 20;
    bool cal_ok = s.adc_air > s.adc_water + 200 && s.adc_air <= 4095;
    if (!band_ok || !cal_ok) {
      event(now, "settings_rejected", 0, band_ok ? 2 : 1);
      return;
    }
    if (memcmp(&s, &saved_, sizeof(Saved)) == 0) return;   // same as before (re-delivered)
    saved_ = s;
    apply_settings(now);
  } else if (ends_with(topic, "/komut")) {
    // One-off commands (never retained). A command id seen before is ignored,
    // so an old command can never be replayed to release a lock (report P4).
    char cmd[24], id[24] = "";
    if (!json_string(payload, "cmd", cmd, sizeof(cmd))) return;
    json_string(payload, "id", id, sizeof(id));
    if (id[0] == 0 || strcmp(id, saved_.last_cmd_id) == 0) {
      event(now, "command_ignored", 0, 0);
      return;
    }
    copy(saved_.last_cmd_id, id, sizeof(saved_.last_cmd_id));
    if (strcmp(cmd, "reset_lock") == 0) {
      uint8_t f = last_fault_;
      ctl_.reset_lock();
      last_state_ = IDLE;
      last_fault_ = F_NONE;
      saved_.lock_fault = 0;
      pf_.save(saved_);
      event(now, "lock_reset", 0, f);
    } else {
      pf_.save(saved_);
    }
  }
}

AppOutput DeviceApp::tick(uint32_t now, uint16_t raw, bool tank_ok, bool connected,
                          float temp_c, float rh, float lux) {
  connected_ = connected;
  tank_ok_ = tank_ok;
  temp_ = temp_c;
  rh_ = rh;
  lux_ = lux;
  Output o = ctl_.tick(now, raw, tank_ok, connected, temp_c, rh, lux);
  AppOutput a;
  a.pump_ms = o.pump_ms;
  a.state = o.state;
  a.fault = o.fault;
  a.w = o.w_valid ? o.w_avg : NAN;
  a.display = o.display_updated != 0;
  w_ = o.w_avg;
  w_valid_ = o.w_valid != 0;

  if (o.pump_ms > 0) {
    event(now, "dose", ctl_.config().dose_ml, 0);
  }
  if (o.state == LOCKED && last_state_ != LOCKED) {
    event(now, "fault", 0, o.fault);
    persist_lock(o.fault);
  } else if (o.state != LOCKED && last_state_ == LOCKED) {
    if (last_fault_ == F_TANK_LOW) event(now, "refill", 0, F_TANK_LOW);   // float switch closed again
    persist_lock(0);
  }
  bool warning = o.warning != 0;
  if (warning && !last_warning_) event(now, "cap_warning", 0, F_DAILY_LIMIT);
  last_warning_ = warning;
  last_state_ = o.state;
  last_fault_ = o.fault;
  return a;
}

void DeviceApp::display_lines(char out[6][22]) const {
  for (int i = 0; i < 6; ++i) out[i][0] = 0;
  snprintf(out[0], 22, "Plant: %.12s", saved_.profile);
  if (w_valid_) {
    const char* word = w_ <= saved_.lower ? "DRY" : (w_ > saved_.upper ? "WET" : "OK");
    snprintf(out[1], 22, "W %.0f%% %s", w_, word);
  } else {
    snprintf(out[1], 22, "W --");
  }
  if (last_state_ == LOCKED) snprintf(out[2], 22, "LOCK %s", FAULT_TEXT[last_fault_ < 7 ? last_fault_ : 0]);
  else if (last_warning_) snprintf(out[2], 22, "Daily limit reached");
  else snprintf(out[2], 22, "%s  band %.0f-%.0f", last_state_ == SOAKING ? "Soaking" : "Idle",
                saved_.lower, saved_.upper);
  snprintf(out[3], 22, "%.1fC %.0f%%RH %.0flx", temp_, rh_, lux_);
  snprintf(out[4], 22, "Tank %s", tank_ok_ ? "OK" : "LOW - refill");
  snprintf(out[5], 22, "%s", connected_ ? "Online" : "Offline: buffering");
}

}  // namespace saksi
