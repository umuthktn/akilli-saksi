// Akilli Saksi - controller core implementation. See controller.h.
#include "controller.h"
#include <string.h>

namespace saksi {

Config default_config() {
  Config c;
  c.sample_period_s = 2;    // final design (A2 used 10 s, see report 6.3)
  c.avg_n = 5;              // 5-sample average
  c.update_n = 5;           // -> one moisture value every 10 s
  c.stuck_n = 10;           // 10 identical raw readings = 18-20 s
  c.range_n = 3;
  c.adc_air = 2978;         // ~2.40 V on a 12-bit, 3.3 V scale
  c.adc_water = 1365;       // ~1.10 V
  c.adc_margin = 100;
  c.adc_disconnect = 100;   // ~80 mV
  c.theta_wp = 0.10f;
  c.theta_fc = 0.45f;
  c.guard = 3.0f;
  c.dose_ml = 35.0f;
  c.flow_ml_s = 1000.0f / 60.0f;  // effective 1 L/min
  c.soak_s = 20 * 60;
  c.taw_ml = 700.0f;
  c.daily_cap_ml = 420.0f;
  c.noresp_fraction = 0.25f;
  c.telemetry_period_s = 60;
  return c;
}

Controller::Controller(const Config& c, const Profile& p) : c_(c), p_(p) {
  memset(buf_, 0, sizeof(buf_));
}

float Controller::raw_to_w(float raw) const {
  float theta = (float(c_.adc_air) - raw) / (float(c_.adc_air) - float(c_.adc_water));
  return (theta - c_.theta_wp) / (c_.theta_fc - c_.theta_wp) * 100.0f;
}

void Controller::lock(Fault f, uint32_t now) {
  if (state_ == LOCKED) return;  // keep the first fault
  state_ = LOCKED;
  fault_ = f;
  lock_t_ = now;
  episode_doses_ = 0;
}

void Controller::reset_lock() {
  state_ = IDLE;
  fault_ = F_NONE;
  stuck_run_ = 1;
  range_run_ = 0;
  disc_run_ = 0;
  episode_doses_ = 0;
}

void Controller::restore_lock(Fault f, uint32_t now) {
  if (f == F_NONE || f == F_DAILY_LIMIT) return;  // nothing latched
  lock(f, now);
}

void Controller::set_profile(const Profile& p) { p_ = p; }

void Controller::set_calibration(uint16_t adc_air, uint16_t adc_water) {
  if (adc_air > adc_water + 200) {   // plausibility: air reads higher than water
    c_.adc_air = adc_air;
    c_.adc_water = adc_water;
  }
}

float Controller::pumped_last_24h(uint32_t now) const {
  float sum = 0;
  for (int i = 0; i < 64; ++i)
    if (dose_t_[i] != 0 && now - dose_t_[i] < 86400u) sum += c_.dose_ml;
  return sum;
}

bool Controller::start_dose(uint32_t now, Output& o) {
  // Rolling 24 h cap (last line of defence). Since the final design it pauses
  // dosing and raises a warning instead of latching a lock: a weak pump needs
  // more nominal doses and must not leave the plant to dry (report 6.3, P2).
  if (pumped_last_24h(now) + c_.dose_ml > c_.daily_cap_ml) {
    if (!cap_blocked_) cap_hits_++;
    cap_blocked_ = true;
    return false;
  }
  cap_blocked_ = false;
  w_before_[0] = w_before_[1];
  w_before_[1] = w_before_[2];
  w_before_[2] = w_avg_;
  o.pump_ms = uint32_t(c_.dose_ml / c_.flow_ml_s * 1000.0f + 0.5f);
  doses_++;
  pumped_ml_ += c_.dose_ml;
  dose_t_[dose_head_] = now == 0 ? 1 : now;
  dose_head_ = (dose_head_ + 1) % 64;
  last_dose_t_ = now;
  episode_doses_++;
  soak_until_ = now + c_.soak_s;
  state_ = SOAKING;
  return true;
}

Record Controller::make_record(uint32_t now, bool tank_ok, float t, float rh, float lux) const {
  Record r;
  memset(&r, 0, sizeof(r));
  r.t_s = now;
  r.w_x10 = w_valid_ ? int16_t(w_avg_ * 10.0f) : int16_t(-32768);
  r.temp_x10 = int16_t(t * 10.0f);
  r.rh_x10 = uint16_t(rh * 10.0f);
  r.light = uint16_t(lux);
  r.tank_ok = tank_ok;
  r.state = state_;
  r.fault = fault_;
  uint8_t n = 0;
  for (int i = 0; i < 64; ++i)
    if (dose_t_[i] != 0 && now - dose_t_[i] < 86400u) n++;
  r.doses_24h = n;
  r.pumped_ml_total = pumped_ml_;
  r.last_dose_t_s = last_dose_t_;
  r.raw_avg = uint16_t(raw_avg_ + 0.5f);
  return r;
}

void Controller::push_record(const Record& r) {
  if (buf_count_ == BUF_CAP) {           // overwrite the oldest record
    buf_head_ = (buf_head_ + 1) % BUF_CAP;
    buf_count_--;
    dropped_++;
  }
  buf_[(buf_head_ + buf_count_) % BUF_CAP] = r;
  buf_count_++;
}

void Controller::flush(uint32_t now) {
  (void)now;
  if (buf_count_ == 0) return;
  const Record& first = buf_[buf_head_];
  const Record& last = buf_[(buf_head_ + buf_count_ - 1) % BUF_CAP];
  last_replay_span_ = last.t_s - first.t_s + c_.telemetry_period_s;
  replayed_ += buf_count_;   // publish each record, oldest first
  if (sink_)
    for (uint16_t i = 0; i < buf_count_; ++i) sink_(buf_[(buf_head_ + i) % BUF_CAP], true, sink_ctx_);
  buf_head_ = 0;
  buf_count_ = 0;
}

Output Controller::tick(uint32_t now, uint16_t raw, bool tank_ok, bool connected,
                        float temp_c, float rh, float light_lux) {
  Output o;
  o.pump_ms = 0;
  o.display_updated = 0;
  o.warning = F_NONE;
  last_t_ = temp_c; last_rh_ = rh; last_lux_ = light_lux;

  // 1. connectivity: replay the buffer when the link comes back
  if (connected && !was_connected_) flush(now);
  was_connected_ = connected;

  // 2. reservoir float switch
  if (!tank_ok) {
    lock(F_TANK_LOW, now);
  } else if (state_ == LOCKED && fault_ == F_TANK_LOW) {
    state_ = IDLE;          // refilled: not a malfunction, resume
    fault_ = F_NONE;
  }

  // 3. sensor plausibility on the raw reading
  bool valid = true;
  if (raw < c_.adc_disconnect) {
    valid = false;
    range_run_ = 0;
    if (++disc_run_ >= c_.range_n) lock(F_SENSOR_DISCONNECTED, now);
  } else {
    disc_run_ = 0;
    if (raw + c_.adc_margin < c_.adc_water || raw > uint32_t(c_.adc_air) + c_.adc_margin) {
      valid = false;
      if (++range_run_ >= c_.range_n) lock(F_OUT_OF_RANGE, now);
    } else {
      range_run_ = 0;
    }
  }
  if (raw == last_raw_) {
    if (++stuck_run_ >= c_.stuck_n && valid) lock(F_STUCK, now);
  } else {
    stuck_run_ = 1;
  }
  last_raw_ = raw;

  // 4. moving average of the last avg_n valid samples
  if (valid) {
    for (int i = 15; i > 0; --i) raw_hist_[i] = raw_hist_[i - 1];
    raw_hist_[0] = raw;
    if (raw_n_ < 16) raw_n_++;
  }
  if (++since_avg_ >= c_.update_n) {
    since_avg_ = 0;
    if (raw_n_ >= c_.avg_n && valid) {
      float s = 0;
      for (int i = 0; i < c_.avg_n; ++i) s += raw_hist_[i];
      raw_avg_ = s / c_.avg_n;
      w_avg_ = raw_to_w(raw_avg_);
      w_valid_ = true;
    } else {
      w_valid_ = false;
    }
    o.display_updated = 1;   // OLED: W status + fault code, also offline
    display_updates_++;
  }

  // 5. watering state machine
  if (state_ != LOCKED && w_valid_) {
    if (state_ == SOAKING && now >= soak_until_) {
      bool locked_now = false;
      if (episode_doses_ >= 3) {
        float expected = 3.0f * c_.dose_ml / c_.taw_ml * 100.0f;
        float rise = w_avg_ - w_before_[0];
        if (rise < c_.noresp_fraction * expected) {
          lock(F_NO_RESPONSE, now);
          locked_now = true;
        }
      }
      if (!locked_now) {
        if (w_avg_ < p_.fill_target && w_avg_ < p_.upper && tank_ok) {
          start_dose(now, o);   // if paused by the cap, retried next update
        } else {
          state_ = IDLE;
          episode_doses_ = 0;
        }
      }
    } else if (state_ == IDLE && w_avg_ <= p_.lower + c_.guard && w_avg_ < p_.upper && tank_ok) {
      episode_doses_ = 0;
      start_dose(now, o);
    }
  }
  if (cap_blocked_) o.warning = F_DAILY_LIMIT;

  // 6. telemetry every telemetry_period_s; buffered while offline
  if (now >= next_tel_) {
    next_tel_ = now + c_.telemetry_period_s;
    if (connected) {
      published_++;
      if (sink_) sink_(make_record(now, tank_ok, temp_c, rh, light_lux), false, sink_ctx_);
    } else {
      push_record(make_record(now, tank_ok, temp_c, rh, light_lux));
    }
  }

  o.state = state_;
  o.fault = fault_;
  o.w_avg = w_avg_;
  o.w_valid = w_valid_;
  return o;
}

}  // namespace saksi
