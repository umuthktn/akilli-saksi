// C wrapper so the Python test bench (sim/) can drive the same controller core
// that runs on the ESP32. Build: see firmware/native/build.sh
#include "controller.h"
#include <math.h>

using namespace saksi;

#if defined(_WIN32)
#define SAKSI_API __declspec(dllexport)
#else
#define SAKSI_API __attribute__((visibility("default")))
#endif

extern "C" {

SAKSI_API void* saksi_create(int sample_period_s, int avg_n, int update_n, int stuck_n,
                   float guard, float lower, float upper, float fill_target,
                   float daily_cap_ml) {
  Config c = default_config();
  c.sample_period_s = (uint16_t)sample_period_s;
  c.avg_n = (uint8_t)avg_n;
  c.update_n = (uint8_t)update_n;
  c.stuck_n = (uint8_t)stuck_n;
  c.guard = guard;
  c.daily_cap_ml = daily_cap_ml;
  Profile p{lower, upper, fill_target};
  return new Controller(c, p);
}

SAKSI_API void saksi_destroy(void* h) { delete (Controller*)h; }

// out[0]=pump_ms out[1]=state out[2]=fault out[3]=w_avg out[4]=w_valid out[5]=display_updated out[6]=warning
SAKSI_API void saksi_tick(void* h, unsigned now_s, int raw, int tank_ok, int connected,
                float t, float rh, float lux, float* out) {
  Output o = ((Controller*)h)->tick(now_s, (uint16_t)raw, tank_ok != 0, connected != 0, t, rh, lux);
  out[0] = (float)o.pump_ms;
  out[1] = (float)o.state;
  out[2] = (float)o.fault;
  out[3] = o.w_avg;
  out[4] = (float)o.w_valid;
  out[5] = (float)o.display_updated;
  out[6] = (float)o.warning;
}

SAKSI_API void saksi_reset_lock(void* h) { ((Controller*)h)->reset_lock(); }

SAKSI_API void saksi_restore_lock(void* h, int fault, unsigned now_s) {
  ((Controller*)h)->restore_lock((Fault)fault, now_s);
}

// stats[0]=doses [1]=pumped_nominal_ml [2]=published [3]=replayed [4]=dropped
// [5]=buffered [6]=display_updates [7]=lock_time_s [8]=last_replay_span_s [9]=sizeof(Record) [10]=cap_hits
SAKSI_API void saksi_stats(void* h, double* s) {
  Controller* c = (Controller*)h;
  s[0] = c->doses();
  s[1] = c->pumped_nominal_ml();
  s[2] = c->published();
  s[3] = c->replayed();
  s[4] = c->dropped();
  s[5] = c->buffered();
  s[6] = c->display_updates();
  s[7] = c->lock_time_s();
  s[8] = c->last_replay_span_s();
  s[9] = sizeof(Record);
  s[10] = c->cap_hits();
}

}
