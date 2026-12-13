// Akilli Saksi - Wokwi custom chip "soil-pot": the pot, its soil, the capacitive
// probe and the water tank. It is the plant-soil model of the test bench
// (sim/model.py, FAO-56 water balance) written as a Wokwi chip, so the ESP32 in
// Wokwi waters a pot that dries out and responds like the simulated one.
//
// Pins:  PROBE  analog output: the probe voltage the ESP32 reads on GPIO34
//        PUMP   input: the pump command (GPIO26); on-time x flow = water added
//        FLOAT  float switch to GND: driven LOW while the tank has water,
//               released (the ESP32 pull-up reads HIGH) when the tank is low
//        REFILL input with pull-up: a push button to GND refills the tank
// Sliders (click the chip while the simulation runs):
//        dryingSpeed    water loss multiplier (1 = normal room; 20 = dries 20x faster)
//        probePosition  0 = in the soil, 1 = pulled out (air), 2 = in a glass of water
//        roomLoss       daily water loss of the room for a species coefficient of 1 (ml/day)
// Attributes (diagram.json): speed (must equal DEMO_SPEED in the sketch), kc,
//        startW, adcRef (full-scale voltage of the virtual ADC), tankMl.
#include "wokwi-api.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>

#define TAW_ML 700.0f          // usable water of the pot (2 L soil x (0.45 - 0.10))
#define THETA_WP 0.10f
#define THETA_FC 0.45f
#define TAU_S 480.0f           // surface -> root zone, 8 min
#define KS_W 30.0f             // below W = 30 % the plant loses less water (FAO-56 Ks)
#define ADC_AIR 2978.0f        // probe calibration (report, Table "sensing")
#define ADC_WATER 1365.0f
#define NOISE_W 1.5f           // probe noise, W points (1 sigma)
#define FLOW_ML_S (1000.0f / 60.0f)
#define FLOAT_LOW_ML 150.0f
#define STEP_US 20000          // model step: 20 ms of simulation time

typedef struct {
  pin_t probe, pump, flt, refill;
  uint32_t a_dry, a_pos, a_room;          // live sliders
  float speed, kc, adc_ref, tank_full;
  float stored, transit, tank, t_dev;     // ml, ml, ml, device seconds since start
  uint64_t pump_on_ns;
  bool pump_on, float_low;
  uint32_t rng;
} chip_t;

// ---- small maths without the C library ----
static float fexp(float x) {               // e^x for -10 < x <= 0 (enough for k_inf)
  float r = 1.0f, term = 1.0f;
  for (int i = 1; i < 30; ++i) { term *= x / (float)i; r += term; }
  return r < 0.0f ? 0.0f : r;
}
static float urand(chip_t *c) {            // uniform 0..1
  c->rng = c->rng * 1664525u + 1013904223u;
  return (float)(c->rng >> 8) / 16777216.0f;
}
static float nrand(chip_t *c) {            // approx. standard normal (sum of 12 uniforms)
  float s = 0.0f;
  for (int i = 0; i < 12; ++i) s += urand(c);
  return s - 6.0f;
}

static float w_of(chip_t *c) { return 100.0f * c->stored / TAW_ML; }

static void write_probe(chip_t *c) {
  uint32_t pos = attr_read(c->a_pos);
  float w;
  if (pos == 1) w = (0.0f - THETA_WP) / (THETA_FC - THETA_WP) * 100.0f;        // in air
  else if (pos == 2) w = (1.0f - THETA_WP) / (THETA_FC - THETA_WP) * 100.0f;   // in water
  else w = w_of(c);
  w += NOISE_W * nrand(c);
  float theta = THETA_WP + w / 100.0f * (THETA_FC - THETA_WP);
  float raw = ADC_AIR - (ADC_AIR - ADC_WATER) * theta;
  if (raw < 0.0f) raw = 0.0f;
  if (raw > 4095.0f) raw = 4095.0f;
  pin_dac_write(c->probe, raw / 4095.0f * c->adc_ref);
}

static void write_float(chip_t *c) {
  bool low = c->tank < FLOAT_LOW_ML;
  if (low == c->float_low) return;
  c->float_low = low;
  if (low) pin_mode(c->flt, INPUT);        // switch open: the ESP32 pull-up reads HIGH
  else pin_mode(c->flt, OUTPUT_LOW);       // switch closed to GND: LOW = water OK
}

static void on_pump(void *user, pin_t pin, uint32_t value) {
  (void)pin;
  chip_t *c = (chip_t *)user;
  uint64_t now = get_sim_nanos();
  if (value == HIGH && !c->pump_on) {
    c->pump_on = true;
    c->pump_on_ns = now;
  } else if (value == LOW && c->pump_on) {
    c->pump_on = false;
    float on_dev_s = (float)(now - c->pump_on_ns) / 1e9f * c->speed;   // device seconds
    float ml = on_dev_s * FLOW_ML_S;
    if (ml > c->tank) ml = c->tank;
    c->tank -= ml;
    c->transit += ml;
    write_float(c);
    printf("soil-pot: pump %.2f s -> %.0f ml, tank %.0f ml, soil W %.1f %%\n", on_dev_s, ml, c->tank, w_of(c));
  }
}

static void on_refill(void *user, pin_t pin, uint32_t value) {
  (void)pin;
  (void)value;
  chip_t *c = (chip_t *)user;
  c->tank = c->tank_full;
  write_float(c);
  printf("soil-pot: tank refilled (%.0f ml)\n", c->tank);
}

static void on_step(void *user) {
  chip_t *c = (chip_t *)user;
  float dt = STEP_US / 1e6f * c->speed;                     // device seconds per step
  c->t_dev += dt;
  // water soaking in from the surface
  float moved = c->transit * (1.0f - fexp(-dt / TAU_S));
  c->transit -= moved;
  c->stored += moved;
  // plant water use: 80 % of the daily loss in daylight (07-19 h), less when the soil is dry
  float hour = 7.0f + c->t_dev / 3600.0f;                    // the simulation starts at 07:00
  while (hour >= 24.0f) hour -= 24.0f;
  float share = (hour >= 7.0f && hour < 19.0f) ? 0.8f : 0.2f;
  float daily = attr_read_float(c->a_room) * c->kc * attr_read_float(c->a_dry);
  float w = w_of(c);
  float ks = w >= KS_W ? 1.0f : (w > 0.0f ? w / KS_W : 0.0f);
  c->stored -= daily * share / (12.0f * 3600.0f) * ks * dt;
  if (c->stored > TAW_ML) c->stored = TAW_ML;                // drains above field capacity
  if (c->stored < 0.0f) c->stored = 0.0f;
  write_probe(c);
}

void chip_init(void) {
  chip_t *c = malloc(sizeof(chip_t));
  c->probe = pin_init("PROBE", ANALOG);
  c->pump = pin_init("PUMP", INPUT_PULLDOWN);
  c->flt = pin_init("FLOAT", OUTPUT_LOW);
  c->refill = pin_init("REFILL", INPUT_PULLUP);
  c->a_dry = attr_init_float("dryingSpeed", 1.0f);
  c->a_pos = attr_init("probePosition", 0);
  c->a_room = attr_init_float("roomLoss", 60.0f);
  c->speed = attr_read_float(attr_init_float("speed", 60.0f));
  c->kc = attr_read_float(attr_init_float("kc", 1.0f));
  c->adc_ref = attr_read_float(attr_init_float("adcRef", 5.0f));
  c->tank_full = attr_read_float(attr_init_float("tankMl", 2500.0f));
  c->stored = attr_read_float(attr_init_float("startW", 41.0f)) / 100.0f * TAW_ML;
  c->transit = 0.0f;
  c->tank = c->tank_full;
  c->t_dev = 0.0f;
  c->pump_on = false;
  c->float_low = false;
  c->rng = 12345u;

  const pin_watch_config_t pump_watch = {.edge = BOTH, .pin_change = on_pump, .user_data = c};
  pin_watch(c->pump, &pump_watch);
  const pin_watch_config_t refill_watch = {.edge = FALLING, .pin_change = on_refill, .user_data = c};
  pin_watch(c->refill, &refill_watch);
  const timer_config_t step = {.callback = on_step, .user_data = c};
  timer_start(timer_init(&step), STEP_US, true);
  write_probe(c);
  printf("soil-pot: start W %.0f %%, tank %.0f ml, speed x%.0f\n", w_of(c), c->tank, c->speed);
}
