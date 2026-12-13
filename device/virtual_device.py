"""PC virtual device: the same device code as the ESP32 (firmware/src/app + core,
compiled into saksi.dll / libsaksi.so) driven by the plant-soil model instead of
real sensors, connected to the MQTT broker with the 'device' account.

  python device/virtual_device.py --profile pothos --room normal --speed 60

--speed 60 means one real second is one device minute (a day takes 24 minutes).
Demo controls arrive on sim/{id}/ctl (the panel's demo box sends them):
  {"dry": 10}                      water loss x10 (soil dries faster)
  {"probe": "soil"|"air"|"water"}  probe position (air = pulled out, water = calibration)
  {"tank": "empty"|"refill"}       reservoir
  {"room": "normal"|"hot_dry"|"cool_humid"}
  {"wifi": false|true}             network outage (telemetry is buffered and replayed)
  {"restart": true}                reboot the device (an active lock must survive)
"""
import argparse
import ctypes
import json
import math
import os
import queue
import random
import sys
import time

import paho.mqtt.client as mqtt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim"))
from model import PROFILES, SCENARIOS, THETA_FC, THETA_WP, PlantSoil, CapacitiveProbe  # noqa: E402

LIB_NAME = {"win32": "saksi.dll", "darwin": "libsaksi.dylib"}.get(sys.platform, "libsaksi.so")
LIB = ctypes.CDLL(os.path.join(ROOT, "firmware", "native", LIB_NAME))
LIB.saksi_app_create.restype = ctypes.c_void_p
LIB.saksi_app_create.argtypes = [ctypes.c_char_p]
LIB.saksi_app_destroy.argtypes = [ctypes.c_void_p]
LIB.saksi_app_begin.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int]
LIB.saksi_app_tick.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_double,
                               ctypes.POINTER(ctypes.c_float)]
LIB.saksi_app_on_connect.argtypes = [ctypes.c_void_p, ctypes.c_uint]
LIB.saksi_app_on_message.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
LIB.saksi_app_pop.restype = ctypes.c_int
LIB.saksi_app_pop.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                              ctypes.POINTER(ctypes.c_int)]
LIB.saksi_app_saved.restype = ctypes.c_int
LIB.saksi_app_saved.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
LIB.saksi_app_display.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
LIB.saksi_app_will.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]

FLOW_ML_S = 1000.0 / 60.0      # pump: 1 L/min (35 ml in 2.1 s)
TANK_ML = 2500.0               # usable reservoir (R12)
FLOAT_LOW_ML = 150.0           # float switch opens below this


class App:
    """Thin Python wrapper around DeviceApp (the ESP32 application code)."""

    def __init__(self, dev_id, saved_json, now, speed, simulated=True):
        self.h = LIB.saksi_app_create(dev_id.encode())
        LIB.saksi_app_begin(self.h, (saved_json or "").encode(), now, speed, int(simulated))
        self.out = (ctypes.c_float * 5)()
        self._t, self._p, self._r = ctypes.create_string_buffer(128), ctypes.create_string_buffer(1024), ctypes.c_int()
        self._s = ctypes.create_string_buffer(512)

    def tick(self, now, raw, tank_ok, connected, t, rh, lux):
        LIB.saksi_app_tick(self.h, now, raw, int(tank_ok), int(connected), t, rh, lux, time.time() * 1000.0,
                           self.out)
        return dict(pump_ms=self.out[0], state=int(self.out[1]), fault=int(self.out[2]), w=self.out[3],
                    display=self.out[4] > 0.5)

    def on_connect(self, now):
        LIB.saksi_app_on_connect(self.h, now)

    def on_message(self, topic, payload, now):
        LIB.saksi_app_on_message(self.h, topic.encode(), payload.encode(), now)

    def pop_all(self):
        t, p, r = self._t, self._p, self._r
        while LIB.saksi_app_pop(self.h, t, 128, p, 1024, ctypes.byref(r)):
            yield t.value.decode(), p.value.decode(), bool(r.value)

    def saved(self):
        return self._s.value.decode() if LIB.saksi_app_saved(self.h, self._s, 512) else None

    def display(self):
        b = ctypes.create_string_buffer(256)
        LIB.saksi_app_display(self.h, b, 256)
        return b.value.decode()

    def will(self):
        t, p = ctypes.create_string_buffer(128), ctypes.create_string_buffer(128)
        LIB.saksi_app_will(self.h, t, 128, p, 128)
        return t.value.decode(), p.value.decode()

    def close(self):
        LIB.saksi_app_destroy(self.h)


class VirtualPot:
    """Soil, probe and reservoir around the device (what the Wokwi soil chip does)."""

    def __init__(self, profile, room, w0=None, seed=1):
        self.rng = __import__("numpy").random.default_rng(seed)
        p = PROFILES[profile]
        self.plant = PlantSoil(profile, room, w0 if w0 is not None else (p["lower"] + p["upper"]) / 2)
        self.probe = CapacitiveProbe(self.rng, calib_err_max=1.0)
        self.position = "soil"
        self.tank_ml = TANK_ML

    def set_profile(self, profile):
        self.plant.p = PROFILES[profile]

    def set_room(self, room):
        self.plant.s = SCENARIOS[room]

    def raw(self):
        if self.position == "air":
            w = (0.0 - THETA_WP) / (THETA_FC - THETA_WP) * 100.0
        elif self.position == "water":
            w = (1.0 - THETA_WP) / (THETA_FC - THETA_WP) * 100.0
        else:
            w = self.plant.w + self.probe.offset
        return self.probe.raw_from_w(w + self.rng.normal(0.0, self.probe.sigma))

    def pump(self, ms):
        ml = min(self.tank_ml, FLOW_ML_S * ms / 1000.0)
        self.tank_ml -= ml
        self.plant.add_water(ml)
        return ml

    def tank_ok(self):
        return self.tank_ml >= FLOAT_LOW_ML


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", default="pot1")
    ap.add_argument("--profile", default="pothos", choices=list(PROFILES))
    ap.add_argument("--room", default="normal", choices=list(SCENARIOS))
    ap.add_argument("--speed", type=int, default=60, help="device seconds per real second (1 = real time)")
    ap.add_argument("--w0", type=float, default=None, help="starting moisture W %% (default: just above the "
                                                         "watering point, so watering starts soon)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18830)
    ap.add_argument("--user", default="device")
    ap.add_argument("--password", default="test-device-pw")
    ap.add_argument("--sim-password", default="test-sim-pw")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    prof = PROFILES[a.profile]
    w0 = a.w0 if a.w0 is not None else prof["lower"] + 6.0
    pot = VirtualPot(a.profile, a.room, w0)
    nvs_path = os.path.join(ROOT, "device", "nvs_%s.json" % a.id)
    saved = open(nvs_path).read() if os.path.exists(nvs_path) else ""
    if not saved:   # first start: settings come from the command line, as the set-up wizard would
        saved = json.dumps(dict(lock_fault=0, profile=a.profile, lower=prof["lower"], upper=prof["upper"],
                                adc_air=CapacitiveProbe.ADC_AIR, adc_water=CapacitiveProbe.ADC_WATER,
                                last_cmd_id=""))
    clock_path = os.path.join(ROOT, "device", "clock_%s.txt" % a.id)
    try:      # the device clock never goes back, also across runs at demo speed
        boot_epoch = max(int(time.time()), int(float(open(clock_path).read())) + 60)
    except (OSError, ValueError):
        boot_epoch = int(time.time())
    dev_t = 0.0                              # device seconds since start
    now = lambda: boot_epoch + int(dev_t)   # noqa: E731  device clock (runs `speed` times faster)
    app = App(a.id, saved, now(), a.speed)

    inbox = queue.Queue()
    st = dict(connected=False, wifi=True, dry=1.0)
    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="dev-" + a.id,
                    protocol=mqtt.MQTTv5)
    c.username_pw_set(a.user, a.password)
    wt, wp = app.will()
    c.will_set(wt, wp, qos=1, retain=True)

    def on_connect(cl, u, flags, rc, props=None):
        if rc == 0:
            st["connected"] = True
            inbox.put(("__connect__", ""))
            cl.subscribe([("saksi/%s/ayar" % a.id, 1), ("saksi/%s/komut" % a.id, 1)])

    def on_disconnect(cl, u, flags, rc, props=None):
        st["connected"] = False

    c.on_connect = on_connect
    c.on_disconnect = on_disconnect
    c.on_message = lambda cl, u, m: inbox.put((m.topic, m.payload.decode(errors="replace")))
    c.reconnect_delay_set(1, 5)
    c.connect_async(a.host, a.port, keepalive=15)
    c.loop_start()

    # Demo controls use a separate connection (the 'sim' account): they belong to the
    # simulated world around the device, and must still work while the device is offline.
    sim = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="sim-" + a.id,
                      protocol=mqtt.MQTTv5)
    sim.username_pw_set("sim", a.sim_password)
    sim.on_connect = lambda cl, u, f, rc, p=None: cl.subscribe("sim/%s/ctl" % a.id, 1)
    sim.on_message = lambda cl, u, m: inbox.put((m.topic, m.payload.decode(errors="replace")))
    sim.connect_async(a.host, a.port, keepalive=30)
    sim.loop_start()

    def log(*x):
        if not a.quiet:
            print(time.strftime("%H:%M:%S"), *x, flush=True)

    log("virtual device %s: %s in a %s room, speed x%d, broker %s:%d" % (a.id, a.profile, a.room, a.speed,
                                                                          a.host, a.port))
    dt = 2.0                         # controller sample period (device seconds)
    t_real0 = time.time()
    last_print = -1e9
    try:
        while True:
            # ---- messages from the broker ----
            while not inbox.empty():
                topic, payload = inbox.get()
                if topic == "__connect__":
                    app.on_connect(now())
                    log("connected to the broker")
                elif topic.startswith("sim/"):
                    try:
                        ctl = json.loads(payload)
                    except ValueError:
                        continue
                    log("demo control", ctl)
                    if "dry" in ctl:
                        st["dry"] = max(0.1, min(100.0, float(ctl["dry"])))
                        pot.plant.loss_mult = st["dry"]
                    if ctl.get("probe") in ("soil", "air", "water"):
                        pot.position = ctl["probe"]
                    if ctl.get("tank") == "empty":
                        pot.tank_ml = 100.0
                    elif ctl.get("tank") == "refill":
                        pot.tank_ml = TANK_ML
                    if ctl.get("room") in SCENARIOS:
                        pot.set_room(ctl["room"])
                    if "wifi" in ctl and bool(ctl["wifi"]) != st["wifi"]:
                        st["wifi"] = bool(ctl["wifi"])
                        if not st["wifi"]:
                            # network lost: no more packets, the socket is not closed, so the broker
                            # publishes the last will after 1.5 x keep-alive (as for a real Wi-Fi loss)
                            c.loop_stop()
                            st["connected"] = False
                        else:
                            c.loop_start()       # paho notices the dropped session and reconnects
                    if ctl.get("restart"):
                        saved = open(nvs_path).read() if os.path.exists(nvs_path) else ""
                        app.close()
                        app = App(a.id, saved, now(), a.speed)
                        log("restarted; lock read from flash:", json.loads(saved).get("lock_fault") if saved else 0)
                        if st["connected"]:
                            app.on_connect(now())
                else:
                    app.on_message(topic, payload, now())
                    if topic.endswith("/ayar"):
                        try:
                            prof_name = json.loads(payload).get("profile")
                            if prof_name in PROFILES:
                                pot.set_profile(prof_name)
                        except ValueError:
                            pass

            # ---- one controller sample ----
            hour = ((now() + 3 * 3600) % 86400) / 3600.0      # local time (UTC+3) for day/night
            t_c, rh, lux = pot.plant.climate(hour)
            connected = st["connected"] and st["wifi"]
            o = app.tick(now(), pot.raw(), pot.tank_ok(), connected, t_c, rh, lux)
            if o["pump_ms"] > 0:
                ml = pot.pump(o["pump_ms"])
                log("pump %.1f s -> %.0f ml (tank %.0f ml), true soil W %.1f" % (o["pump_ms"] / 1000, ml,
                                                                                 pot.tank_ml, pot.plant.w))
            for topic, payload, retain in app.pop_all():
                if connected:
                    c.publish(topic, payload, qos=1, retain=retain)
            s = app.saved()
            if s:
                with open(nvs_path, "w") as f:
                    f.write(s)
            pot.plant.step(dt, hour, 1.0)
            dev_t += dt
            if dev_t - last_print >= 3600:
                last_print = dev_t
                with open(clock_path, "w") as f:
                    f.write(str(now()))
            if dev_t - last_print == 0 and not a.quiet:
                print("--- OLED, device day %.1f ---\n%s" % (dev_t / 86400, app.display()), flush=True)
            # ---- keep pace with real time ----
            target = t_real0 + dev_t / a.speed
            pause = target - time.time()
            if pause > 0:
                time.sleep(pause)
    except KeyboardInterrupt:
        pass
    finally:
        with open(clock_path, "w") as f:
            f.write(str(now()))
        c.loop_stop()
        sim.loop_stop()
        app.close()


if __name__ == "__main__":
    main()
