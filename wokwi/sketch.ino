// Akilli Saksi - ESP32 firmware (Wokwi). Team 21, Interdisciplinary Design Project.
//
// The watering logic is NOT in this file: controller.cpp (the control core tested
// on the PC bench) and device_app.cpp (messages, settings, saved lock) are the same
// files the PC virtual device uses. This file only connects them to the hardware:
// ADC, float switch, DHT22, LDR, relay, OLED, Wi-Fi/MQTT, flash and the clock.
//
// Pins (report, Appendix C): probe GPIO34, LDR GPIO35, DHT22 GPIO4, float switch
// GPIO27 (pull-up, HIGH = tank low), relay GPIO26, OLED SDA 21 / SCL 22.

#include <WiFi.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <DHTesp.h>
#include <time.h>
#include <sys/time.h>
#include "esp_timer.h"
#include "controller.h"
#include "device_app.h"

// ------------------------------------------------------------------ settings
#define DEVICE_ID   "t21-mt7q4x"          // must match WOKWI_ID in run.py (topic saksi/<id>/...)
#define DEMO_SPEED  60                    // device seconds per real second; equal to the chip's "speed".
                                          // 1 = real time (the product); 60 = a day passes in 24 minutes
const char* WIFI_SSID = "Wokwi-GUEST";
const char* WIFI_PASS = "";
const char* MQTT_HOST = "test.mosquitto.org"; // public broker; run.py bridges it to the local Mosquitto
const uint16_t MQTT_PORT = 1883;
const uint32_t FALLBACK_EPOCH = 1796083200UL; // 2026-12-01, used only if the time server cannot be reached

const int PIN_PROBE = 34, PIN_LDR = 35, PIN_DHT = 4, PIN_FLOAT = 27, PIN_RELAY = 26;

// ------------------------------------------------------------------ hardware objects
WiFiClient net;
PubSubClient mqtt(net);
Preferences prefs;
Adafruit_SSD1306 oled(128, 64, &Wire, -1);
DHTesp dht;
esp_timer_handle_t pump_timer;
bool oled_ok = false;

// Device clock: real time at boot, then running DEMO_SPEED times faster.
uint32_t boot_epoch = FALLBACK_EPOCH;
int64_t boot_us = 0;
bool time_synced = false;
uint32_t device_now() {
  return boot_epoch + (uint32_t)((uint64_t)(esp_timer_get_time() - boot_us) * DEMO_SPEED / 1000000ULL);
}

// ------------------------------------------------------------------ platform for the app layer
class EspPlatform : public saksi::Platform {
 public:
  void publish(const char* topic, const char* payload, bool retain) override {
    if (mqtt.connected()) mqtt.publish(topic, payload, retain);
  }
  void save(const saksi::Saved& s) override {            // flash (NVS): lock, settings, last command id
    prefs.putBytes("saved", &s, sizeof(s));
  }
  uint64_t wall_ms() override {
    if (!time_synced) return 0;
    struct timeval tv;
    gettimeofday(&tv, nullptr);
    return (uint64_t)tv.tv_sec * 1000ULL + tv.tv_usec / 1000;
  }
};
EspPlatform platform;
saksi::DeviceApp app(DEVICE_ID, platform);

// ------------------------------------------------------------------ pump: one-shot timer
// The core runs every 2 s (device time) but asks for a 2.1 s pulse, so the relay is
// switched off by a timer, not by the loop (report 5.3, "Pump timing").
void pump_off(void*) { digitalWrite(PIN_RELAY, LOW); }
void pump_on(uint32_t device_ms) {
  uint64_t us = (uint64_t)device_ms * 1000ULL / DEMO_SPEED;
  digitalWrite(PIN_RELAY, HIGH);
  esp_timer_stop(pump_timer);
  esp_timer_start_once(pump_timer, us);
}

// ------------------------------------------------------------------ sensors
float temp_c = 22, rh = 50, lux = 0;
void read_climate() {
  TempAndHumidity v = dht.getTempAndHumidity();
  if (dht.getStatus() == 0) {
    temp_c = v.temperature;
    rh = v.humidity;
  }
  // LDR module: 10 kOhm divider; lux from the LDR resistance (Wokwi photoresistor reference)
  float x = analogRead(PIN_LDR) / 4095.0f;
  if (x > 0.001f && x < 0.999f) {
    float r = 10000.0f * x / (1.0f - x);
    lux = powf(50.0f * 1e3f * powf(10.0f, 0.7f) / r, 1.0f / 0.7f);
    if (!isfinite(lux) || lux > 60000.0f) lux = 60000.0f;
  }
}

// ------------------------------------------------------------------ OLED
void draw_oled() {
  if (!oled_ok) return;
  char lines[6][22];
  app.display_lines(lines);
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(1);
  oled.setCursor(0, 0);
  oled.println(lines[0]);
  oled.setTextSize(2);                      // moisture and status word, large
  oled.setCursor(0, 11);
  oled.println(lines[1]);
  oled.setTextSize(1);
  for (int i = 2; i < 6; ++i) {
    oled.setCursor(0, 30 + (i - 2) * 9);
    oled.println(lines[i]);
  }
  oled.display();
}

// ------------------------------------------------------------------ MQTT
char inbuf[512];
void on_mqtt(char* topic, byte* payload, unsigned int len) {
  if (len >= sizeof(inbuf)) len = sizeof(inbuf) - 1;
  memcpy(inbuf, payload, len);
  inbuf[len] = 0;
  app.on_message(topic, inbuf, device_now());
}

uint32_t last_try_ms = 0;
void keep_connected() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  if (millis() - last_try_ms < 3000) return;
  last_try_ms = millis();
  String cid = String("saksi-") + DEVICE_ID;
  // last will: the broker announces "offline" (retained) if the device stops answering
  if (mqtt.connect(cid.c_str(), app.will_topic(), 1, true, app.will_payload())) {
    mqtt.subscribe(app.topic_ayar(), 1);
    mqtt.subscribe(app.topic_komut(), 1);
    app.on_connect(device_now());
    Serial.println("MQTT connected");
  } else {
    Serial.printf("MQTT connect failed (%d)\n", mqtt.state());
  }
}

// ------------------------------------------------------------------ setup / loop
void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, LOW);
  pinMode(PIN_FLOAT, INPUT_PULLUP);
  analogReadResolution(12);
  esp_timer_create_args_t targs = {};
  targs.callback = &pump_off;
  targs.name = "pump";
  esp_timer_create(&targs, &pump_timer);

  Wire.begin(21, 22);
  oled_ok = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (oled_ok) {
    oled.clearDisplay();
    oled.setTextColor(SSD1306_WHITE);
    oled.setCursor(0, 0);
    oled.println("Akilli Saksi");
    oled.println("starting...");
    oled.display();
  }
  dht.setup(PIN_DHT, DHTesp::DHT22);

  WiFi.begin(WIFI_SSID, WIFI_PASS, 6);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; ++i) delay(250);
  if (WiFi.status() == WL_CONNECTED) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    struct tm tmv;
    if (getLocalTime(&tmv, 8000)) {
      time_synced = true;
      boot_epoch = (uint32_t)time(nullptr);
    }
  }
  boot_us = esp_timer_get_time();
  Serial.printf("Wi-Fi %s, clock %s\n", WiFi.status() == WL_CONNECTED ? "connected" : "not connected",
                time_synced ? "from NTP" : "fallback");

  // flash: a lock that was active before the restart stays active (report P5)
  prefs.begin("saksi", false);
  saksi::Saved saved;
  bool have = prefs.getBytesLength("saved") == sizeof(saved) && prefs.getBytes("saved", &saved, sizeof(saved));
  app.begin(have ? &saved : nullptr, device_now(), DEMO_SPEED, false);
  if (have && saved.lock_fault) Serial.printf("Lock E%u restored from flash\n", saved.lock_fault);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(on_mqtt);
  mqtt.setKeepAlive(15);
  mqtt.setBufferSize(768);
  mqtt.setSocketTimeout(3);
  read_climate();
}

int64_t next_sample_us = 0, next_climate_us = 0, next_log_us = 0;
void loop() {
  keep_connected();
  mqtt.loop();
  int64_t now_us = esp_timer_get_time();
  if (now_us >= next_climate_us) {          // DHT22 needs >= 2 s between reads (real time)
    next_climate_us = now_us + 2500000;
    read_climate();
  }
  if (now_us >= next_sample_us) {           // one controller sample every 2 s of device time
    next_sample_us = now_us + 2000000LL / DEMO_SPEED;
    uint16_t raw = analogRead(PIN_PROBE);
    bool tank_ok = digitalRead(PIN_FLOAT) == LOW;
    saksi::AppOutput o = app.tick(device_now(), raw, tank_ok, mqtt.connected(), temp_c, rh, lux);
    if (o.pump_ms > 0) pump_on(o.pump_ms);
    if (o.display) draw_oled();
    if (now_us >= next_log_us) {
      next_log_us = now_us + 5000000;
      Serial.printf("raw %u  W %.1f  state %u  fault %u  tank %s  %.1fC %.0f%% %.0flx\n", raw, o.w, o.state,
                    o.fault, tank_ok ? "ok" : "LOW", temp_c, rh, lux);
    }
  }
  delay(1);
}
