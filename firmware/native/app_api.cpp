// C wrapper around the device application layer (device_app) for the PC
// virtual device (device/virtual_device.py). The ESP32 sketch uses the same
// DeviceApp class directly; here the host is Python: messages go into a queue
// that Python publishes on MQTT, and "flash" is a JSON string Python saves.
#include "device_app.h"
#include <math.h>
#include <string.h>
#include <string>
#include <deque>

#if defined(_WIN32)
#define SAKSI_API __declspec(dllexport)
#else
#define SAKSI_API __attribute__((visibility("default")))
#endif

using namespace saksi;

namespace {
struct Msg {
  std::string topic, payload;
  bool retain;
};

class PcPlatform : public Platform {
 public:
  std::deque<Msg> out;
  Saved saved;
  bool saved_changed = false;
  uint64_t wall = 0;
  void publish(const char* topic, const char* payload, bool retain) override {
    if (out.size() < 5000) out.push_back(Msg{topic, payload, retain});
  }
  void save(const Saved& s) override {
    saved = s;
    saved_changed = true;
  }
  uint64_t wall_ms() override { return wall; }
};

struct Handle {
  PcPlatform pf;
  DeviceApp* app;
};
}  // namespace

extern "C" {

SAKSI_API void* saksi_app_create(const char* id) {
  Handle* h = new Handle();
  h->app = new DeviceApp(id, h->pf);
  return h;
}

SAKSI_API void saksi_app_destroy(void* p) {
  Handle* h = (Handle*)p;
  delete h->app;
  delete h;
}

// saved_json: what the virtual device stored in its "flash" file, or "" on a first start
SAKSI_API void saksi_app_begin(void* p, const char* saved_json, unsigned now, int speed, int simulated) {
  Handle* h = (Handle*)p;
  if (saved_json && saved_json[0]) {
    Saved s;
    DeviceApp::saved_from_json(saved_json, s);
    h->app->begin(&s, now, (uint16_t)speed, simulated != 0);
  } else {
    h->app->begin(nullptr, now, (uint16_t)speed, simulated != 0);
  }
}

// out[0]=pump_ms out[1]=state out[2]=fault out[3]=w (NAN if none) out[4]=display
SAKSI_API void saksi_app_tick(void* p, unsigned now, int raw, int tank_ok, int connected,
                              float t, float rh, float lux, double wall_ms, float* out) {
  Handle* h = (Handle*)p;
  h->pf.wall = (uint64_t)wall_ms;
  AppOutput a = h->app->tick(now, (uint16_t)raw, tank_ok != 0, connected != 0, t, rh, lux);
  out[0] = (float)a.pump_ms;
  out[1] = a.state;
  out[2] = a.fault;
  out[3] = a.w;
  out[4] = a.display ? 1.f : 0.f;
}

SAKSI_API void saksi_app_on_connect(void* p, unsigned now) { ((Handle*)p)->app->on_connect(now); }

SAKSI_API void saksi_app_on_message(void* p, const char* topic, const char* payload, unsigned now) {
  ((Handle*)p)->app->on_message(topic, payload, now);
}

// Pops the next outgoing message. Returns 1 if one was copied, 0 if the queue is empty.
SAKSI_API int saksi_app_pop(void* p, char* topic, int tn, char* payload, int pn, int* retain) {
  Handle* h = (Handle*)p;
  if (h->pf.out.empty()) return 0;
  const Msg& m = h->pf.out.front();
  strncpy(topic, m.topic.c_str(), tn - 1);
  topic[tn - 1] = 0;
  strncpy(payload, m.payload.c_str(), pn - 1);
  payload[pn - 1] = 0;
  *retain = m.retain ? 1 : 0;
  h->pf.out.pop_front();
  return 1;
}

// Copies the saved state as JSON if it changed since the last call. Returns 1 if copied.
SAKSI_API int saksi_app_saved(void* p, char* buf, int n) {
  Handle* h = (Handle*)p;
  if (!h->pf.saved_changed) return 0;
  h->pf.saved_changed = false;
  DeviceApp::saved_to_json(h->pf.saved, buf, (size_t)n);
  return 1;
}

SAKSI_API void saksi_app_display(void* p, char* buf, int n) {
  char lines[6][22];
  ((Handle*)p)->app->display_lines(lines);
  std::string s;
  for (int i = 0; i < 6; ++i) {
    s += lines[i];
    if (i < 5) s += "\n";
  }
  strncpy(buf, s.c_str(), n - 1);
  buf[n - 1] = 0;
}

SAKSI_API void saksi_app_will(void* p, char* topic, int tn, char* payload, int pn) {
  Handle* h = (Handle*)p;
  strncpy(topic, h->app->will_topic(), tn - 1);
  topic[tn - 1] = 0;
  strncpy(payload, h->app->will_payload(), pn - 1);
  payload[pn - 1] = 0;
}

}  // extern "C"
