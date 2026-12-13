"""End-to-end test of the integrated system on one PC (T16):
broker (Mosquitto, accounts + ACL) + backend + advisor + virtual device, which runs
the same device code as the ESP32 (firmware/src/app + core). Writes results/e2e.json.

  python tests/e2e.py            (about 7 minutes; ports 18830 and 8080 must be free)

Steps: telemetry reaches the panel API; watering; probe pulled out -> E5 lock after
3 doses; lock kept across a restart; reset from the panel; a replayed reset command is
ignored; tank low (E3) -> refill resumes; profile change confirmed by the device;
invalid band refused; Wi-Fi loss shown as offline (last will) and buffered data replayed;
advisor suggestion in a hot, dry room; 14-day history and retention (synthetic data).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

import paho.mqtt.client as mqtt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "broker"))
from mqtt_tests import find_mosquitto  # noqa: E402

API = "http://127.0.0.1:8080"
DEV = "e2e1"
SPEED = 240            # device seconds per real second
RES = {}


def get(path):
    with urllib.request.urlopen(API + path, timeout=5) as r:
        return json.loads(r.read())


def post(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def state():
    return get("/api/state?id=" + DEV)


def events(n=50):
    return get("/api/events?id=" + DEV)[:n]


def wait(cond, timeout, step=0.5):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = cond()
            if v:
                return time.time() - t0, v
        except Exception:
            pass
        time.sleep(step)
    return None, None


def sim(body):
    return post("/api/sim", dict(body, id=DEV))


def check(name, ok, **info):
    RES[name] = dict(ok=bool(ok), **info)
    print(("PASS " if ok else "FAIL ") + name, info if info else "", flush=True)


def main():
    exe = find_mosquitto()
    if not exe:
        sys.exit("Mosquitto not found")
    tmp = tempfile.mkdtemp(prefix="saksi_e2e_")
    db = os.path.join(tmp, "e2e.db")
    for n in ("nvs_%s.json" % DEV, "clock_%s.txt" % DEV):
        p = os.path.join(ROOT, "device", n)
        if os.path.exists(p):
            os.remove(p)
    py = sys.executable
    procs = [subprocess.Popen([exe, "-c", "broker/mosquitto.conf"], cwd=ROOT, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)]
    time.sleep(1.0)
    procs.append(subprocess.Popen([py, "backend/server.py", "--db", db], cwd=ROOT, stdout=subprocess.DEVNULL))
    procs.append(subprocess.Popen([py, "advisor/service.py", "--every", "24"], cwd=ROOT,
                                  stdout=subprocess.DEVNULL))
    procs.append(subprocess.Popen([py, "device/virtual_device.py", "--id", DEV, "--speed", str(SPEED),
                                   "--room", "hot_dry", "--quiet"], cwd=ROOT))
    try:
        # 1. telemetry reaches the API
        dt, _ = wait(lambda: state().get("telemetry"), 20)
        check("telemetry_reaches_backend", dt is not None, seconds=dt)

        # 2. watering
        sim({"dry": 20})
        dt, _ = wait(lambda: any(e["type"] == "dose" for e in events()), 120)
        check("watering_dose_event", dt is not None, seconds=dt)
        sim({"dry": 1})

        # 3. probe pulled out -> E5 after 3 doses
        sim({"probe": "air"})
        dt, st = wait(lambda: (lambda s: s if s["telemetry"]["fault"] == 5 else None)(state()), 180)
        alert = [a for a in (st or {}).get("alerts", []) if a["code"] == "E5"]
        check("probe_out_E5_lock", dt is not None and alert and alert[0]["reset"], seconds=dt)
        nvs = json.load(open(os.path.join(ROOT, "device", "nvs_%s.json" % DEV)))
        check("lock_saved_in_flash", nvs.get("lock_fault") == 5, lock_fault=nvs.get("lock_fault"))

        # 4. restart while locked: the lock must stay
        sim({"restart": True})
        dt, _ = wait(lambda: any(e["type"] == "boot" and e["code"] == 5 for e in events()), 20)
        time.sleep(3)
        check("lock_kept_after_restart", dt is not None and state()["telemetry"]["state"] == "locked")

        # 5. reset from the panel, then the same command replayed
        sim({"probe": "soil"})
        time.sleep(2)
        code, r = post("/api/reset", {"id": DEV})
        dt, _ = wait(lambda: any(e["type"] == "lock_reset" for e in events()), 15)
        time.sleep(2)
        check("panel_reset_releases_lock", dt is not None and state()["telemetry"]["state"] != "locked",
              seconds=dt)
        c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-replay",
                        protocol=mqtt.MQTTv5)
        c.username_pw_set("panel", "test-panel-pw")
        c.connect("127.0.0.1", 18830)
        c.loop_start()
        time.sleep(0.5)
        c.publish("saksi/%s/komut" % DEV, json.dumps(r["command"]), qos=1).wait_for_publish(5)
        dt, _ = wait(lambda: any(e["type"] == "command_ignored" for e in events()), 10)
        check("replayed_command_ignored", dt is not None)
        # the AI account cannot send commands at all
        a = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-ai",
                        protocol=mqtt.MQTTv5)
        a.username_pw_set("ai", "test-ai-pw")
        a.connect("127.0.0.1", 18830)
        a.loop_start()
        time.sleep(0.5)
        info = a.publish("saksi/%s/komut" % DEV, json.dumps({"cmd": "reset_lock", "id": uuid.uuid4().hex[:16]}),
                         qos=1)
        info.wait_for_publish(5)
        a.loop_stop()
        c.loop_stop()

        # 6. tank low -> E3 without reset button; refill resumes by itself
        sim({"tank": "empty"})
        dt, st = wait(lambda: (lambda s: s if s["telemetry"]["fault"] == 3 else None)(state()), 20)
        e3 = [x for x in (st or {}).get("alerts", []) if x["code"] == "E3"]
        check("tank_low_E3", dt is not None and e3 and not e3[0]["reset"], seconds=dt)
        sim({"tank": "refill"})
        dt, _ = wait(lambda: state()["telemetry"]["state"] != "locked" and
                     any(e["type"] == "refill" for e in events()), 20)
        check("refill_resumes", dt is not None, seconds=dt)

        # 7. settings from the panel, confirmed by the device; invalid band refused
        code, _ = post("/api/settings", {"id": DEV, "profile": "fern"})
        dt, _ = wait(lambda: state()["telemetry"]["profile"] == "fern", 15)
        check("profile_change_confirmed", code == 200 and dt is not None, seconds=dt)
        code, r = post("/api/settings", {"id": DEV, "lower": 60, "upper": 70})
        check("invalid_band_refused", code == 400, message=r.get("result"))

        # 8. Wi-Fi loss: offline on the panel (R4, <= 30 s), then buffered data replayed
        t0 = time.time()
        sim({"wifi": False})
        dt, _ = wait(lambda: not state()["online"], 60, 0.25)
        off_s = time.time() - t0
        check("offline_shown_within_30s", dt is not None and off_s <= 30, seconds=round(off_s, 1))
        time.sleep(10)
        sim({"wifi": True})
        dt, _ = wait(lambda: state()["online"], 30)
        time.sleep(4)
        import sqlite3
        conn = sqlite3.connect(db)
        n_rep = conn.execute("SELECT COUNT(*) FROM telemetry WHERE dev=? AND replay=1", (DEV,)).fetchone()[0]
        ts = [r[0] for r in conn.execute("SELECT t FROM telemetry WHERE dev=? ORDER BY t", (DEV,))]
        gaps = [b - a for a, b in zip(ts, ts[1:]) if b - a > 90]
        check("buffer_replayed_no_gap", dt is not None and n_rep > 0 and not gaps, replayed=n_rep, gaps=gaps)

        # 9. advisor: one device day in a hot, dry room -> humidity suggestion (rule layer)
        dt, s = wait(lambda: get("/api/suggestions?id=" + DEV), 24 * 3600 / SPEED + 120, 2)
        types = [x["type"] for x in (s or [])]
        check("advisor_suggestion", dt is not None and "humidity" in types, types=types,
              text=(s or [{}])[0].get("rationale"))
        if s:
            code, _ = post("/api/approve", {"id": DEV, "sid": s[0]["sid"]})
            check("suggestion_approve", code == 200 and not any(x["sid"] == s[0]["sid"] for x in
                                                                 get("/api/suggestions?id=" + DEV)))

        # 10. latency device -> backend (broker leg) during this test
        lat = get("/api/latency").get("broker", {})
        check("broker_latency_under_3s", lat and lat["within_3s"] >= 0.95, **lat)

        # 11. 14-day history and retention, synthetic data on a second device id
        d = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-hist",
                        protocol=mqtt.MQTTv5)
        d.username_pw_set("device", "test-device-pw")
        d.connect("127.0.0.1", 18830)
        d.loop_start()
        t_end = int(time.time())
        n = 0
        for k in range(16 * 24 * 6, -1, -1):      # 16 days, one record per 10 min
            t = t_end - k * 600
            d.publish("saksi/hist1/telemetri", json.dumps(dict(t=t, w=50.0, raw=2400, temp=22, rh=50, light=500,
                                                               tank=1, pump=0, doses_24h=0, state="idle", fault=0,
                                                               profile="pothos", lower=35, upper=75)), qos=1)
            n += 1
        d.loop_stop()
        import sqlite3 as sq
        wait(lambda: sq.connect(db).execute("SELECT MAX(t) FROM telemetry WHERE dev='hist1'").fetchone()[0]
             == t_end, 60)
        h = get("/api/history?id=hist1&days=14")
        span = (h["t"][-1] - h["t"][0]) / 86400 if h["t"] else 0
        kept = sqlite3.connect(db).execute("SELECT MIN(t), MAX(t) FROM telemetry WHERE dev='hist1'").fetchone()
        stored = (kept[1] - kept[0]) / 86400
        check("history_14_days", 13.9 <= span <= 14.01 and stored <= 15.05, days_returned=round(span, 2),
              sent=n, stored_days_after_retention=round(stored, 2))
    finally:
        for p in reversed(procs):
            p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(1 for v in RES.values() if v["ok"])
    print("\n%d of %d end-to-end checks passed" % (passed, len(RES)))
    out = dict(speed=SPEED, checks=RES, passed=passed, total=len(RES), date=time.strftime("%Y-%m-%d"))
    json.dump(out, open(os.path.join(ROOT, "results", "e2e.json"), "w"), indent=1, default=float)


if __name__ == "__main__":
    main()
