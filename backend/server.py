"""Akilli Saksi backend (F8): MQTT client, SQLite store, REST API and live push
(server-sent events) for the web panel in web/.

  python backend/server.py                 -> panel at http://localhost:8080

It connects to the broker with the 'panel' account (reads saksi/#, writes only
saksi/+/ayar and saksi/+/komut) and, for the demo box of the virtual device,
with the 'sim' account (sim/#). It never talks to the pump: watering decisions
stay on the device.
"""
import argparse
import json
import os
import queue
import sqlite3
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import paho.mqtt.client as mqtt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
sys.path.insert(0, os.path.join(ROOT, "advisor"))
import rules  # noqa: E402  (same validator as the advisor: the panel only shows valid suggestions, R9)

DOSE_ML = 35.0
TANK_ML = 2500.0
HISTORY_DAYS = 14
PROFILES = {"succulent": (15.0, 50.0), "pothos": (35.0, 75.0), "fern": (55.0, 90.0)}
# Troubleshooting table of the user manual (Appendix A)
FAULTS = {
    1: ("E1 Sensor disconnected", "The probe cable is loose or broken", "Reconnect the probe, then press Reset"),
    2: ("E2 Out of range", "The probe gives an impossible value", "Check the cable; repeat the calibration"),
    3: ("E3 Tank low", "The tank is almost empty", "Refill it; watering resumes by itself"),
    4: ("E4 Sensor stuck", "The reading has not changed at all", "Check the probe and cable; press Reset"),
    5: ("E5 No response to watering", "Water does not reach the probe",
        "Push the probe back to the marked depth; check the hose; press Reset"),
}


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS telemetry(dev TEXT, t INTEGER, w REAL, raw INTEGER, temp REAL, rh REAL,
                light REAL, tank INTEGER, pump REAL, doses_24h INTEGER, state TEXT, fault INTEGER,
                profile TEXT, lower REAL, upper REAL, replay INTEGER, sent REAL, recv REAL);
            CREATE INDEX IF NOT EXISTS tel_dt ON telemetry(dev, t);
            CREATE TABLE IF NOT EXISTS events(dev TEXT, t INTEGER, type TEXT, value REAL, code INTEGER,
                json TEXT, recv REAL);
            CREATE INDEX IF NOT EXISTS ev_dt ON events(dev, t);
            CREATE TABLE IF NOT EXISTS suggestions(id INTEGER PRIMARY KEY AUTOINCREMENT, dev TEXT, t INTEGER,
                json TEXT, status TEXT, reasons TEXT, recv REAL);
            CREATE TABLE IF NOT EXISTS refills(dev TEXT, t INTEGER);
            CREATE TABLE IF NOT EXISTS settings(dev TEXT PRIMARY KEY, json TEXT);
            CREATE TABLE IF NOT EXISTS devices(dev TEXT PRIMARY KEY, durum TEXT, recv REAL);
            CREATE TABLE IF NOT EXISTS latency(dev TEXT, kind TEXT, ms REAL, recv REAL);
            """)
            self.db.commit()

    def q(self, sql, args=(), one=False):
        with self.lock:
            cur = self.db.execute(sql, args)
            rows = cur.fetchall()
            cols = [c[0] for c in cur.description] if cur.description else []
        rows = [dict(zip(cols, r)) for r in rows]
        return (rows[0] if rows else None) if one else rows

    def x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.lastrowid


class Hub:
    """Fan-out of live updates to every open panel (server-sent events)."""

    def __init__(self):
        self.clients = set()
        self.lock = threading.Lock()

    def add(self):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.clients.add(q)
        return q

    def remove(self, q):
        with self.lock:
            self.clients.discard(q)

    def send(self, msg):
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass


class Backend:
    def __init__(self, args):
        self.a = args
        self.store = Store(args.db)
        self.hub = Hub()
        self.panel = self._client("panel", args.panel_password, "backend-panel")
        self.panel.on_message = self.on_message
        self.panel.on_connect = lambda c, u, f, rc, p=None: c.subscribe("saksi/#", qos=1)
        self.sim = self._client("sim", args.sim_password, "backend-sim")
        for c in (self.panel, self.sim):
            c.connect_async(args.host, args.port, keepalive=30)
            c.loop_start()

    def _client(self, user, pw, cid):
        c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=cid,
                        protocol=mqtt.MQTTv5)
        c.username_pw_set(user, pw)
        c.reconnect_delay_set(1, 10)
        return c

    # ------------------------------------------------------------------ MQTT in
    def on_message(self, c, u, m):
        parts = m.topic.split("/")
        if len(parts) != 3 or parts[0] != "saksi":
            return
        dev, leaf = parts[1], parts[2]
        now_ms = time.time() * 1000.0
        try:
            d = json.loads(m.payload.decode())
        except ValueError:
            return
        if leaf == "telemetri":
            last = self.latest(dev)
            if last and not d.get("replay") and d.get("t") and d["t"] < last["t"] - 3600:
                # The device clock went back: a demo device (speed > 1) was restarted fresh,
                # e.g. a new Wokwi run. Its old accelerated history no longer fits the timeline.
                for tbl in ("telemetry", "events", "refills"):
                    self.store.x("DELETE FROM %s WHERE dev=?" % tbl, (dev,))
                print("device %s: clock went back (demo restart), history cleared" % dev, flush=True)
            self.store.x("INSERT INTO telemetry VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                dev, d.get("t"), d.get("w"), d.get("raw"), d.get("temp"), d.get("rh"), d.get("light"),
                d.get("tank"), d.get("pump"), d.get("doses_24h"), d.get("state"), d.get("fault"),
                d.get("profile"), d.get("lower"), d.get("upper"), int(bool(d.get("replay"))), d.get("sent"),
                now_ms / 1000.0))
            if d.get("sent") and not d.get("replay"):
                self.store.x("INSERT INTO latency VALUES(?,?,?,?)", (dev, "broker", now_ms - d["sent"],
                                                                      now_ms / 1000.0))
            self.n_tel = getattr(self, "n_tel", 0) + 1
            if self.n_tel % 200 == 0 and d.get("t"):      # keep 14 days (+1 day margin) of device time
                for tbl in ("telemetry", "events"):
                    self.store.x("DELETE FROM %s WHERE dev=? AND t < ?" % tbl, (dev, d["t"] - 15 * 86400))
        elif leaf == "olay":
            self.store.x("INSERT INTO events VALUES(?,?,?,?,?,?,?)", (dev, d.get("t"), d.get("type"),
                                                                     d.get("value"), d.get("code"),
                                                                     json.dumps(d), now_ms / 1000.0))
        elif leaf == "durum":
            # The last will only says {"state": "offline"}: keep what the device said when it came online
            # (speed, simulated or not) and only change the state.
            prev, _ = self.device_info(dev)
            merged = dict(prev, **d)
            self.store.x("INSERT OR REPLACE INTO devices VALUES(?,?,?)", (dev, json.dumps(merged), now_ms / 1000.0))
        elif leaf == "ayar":
            self.store.x("INSERT OR REPLACE INTO settings VALUES(?,?)", (dev, json.dumps(d)))
        elif leaf == "oneri":
            tel = self.latest(dev)
            profile = (tel or {}).get("profile") or "pothos"
            ok, reasons = rules.validate(d, profile)
            self.store.x("INSERT INTO suggestions(dev,t,json,status,reasons,recv) VALUES(?,?,?,?,?,?)",
                         (dev, d.get("t"), json.dumps(d), "pending" if ok else "blocked", json.dumps(reasons),
                          now_ms / 1000.0))
        else:
            return
        self.hub.send(dict(kind=leaf, dev=dev, data=d, recv_ms=now_ms))

    # ------------------------------------------------------------------ queries
    def latest(self, dev):
        return self.store.q("SELECT * FROM telemetry WHERE dev=? ORDER BY t DESC, recv DESC LIMIT 1", (dev,),
                            one=True)

    def device_info(self, dev):
        r = self.store.q("SELECT * FROM devices WHERE dev=?", (dev,), one=True)
        return (json.loads(r["durum"]), r["recv"]) if r else ({}, None)

    def devices(self):
        return [r["dev"] for r in self.store.q(
            "SELECT dev, MAX(recv) AS last FROM (SELECT dev, recv FROM devices UNION ALL "
            "SELECT dev, recv FROM telemetry) GROUP BY dev ORDER BY last DESC")]

    def state(self, dev):
        tel = self.latest(dev)
        durum, durum_recv = self.device_info(dev)
        speed = durum.get("speed", 1) or 1
        now = time.time()
        res = dict(dev=dev, speed=speed, sim=bool(durum.get("sim")), telemetry=tel, alerts=[])
        if not tel:
            res["online"] = durum.get("state") == "online"
            return res
        # device clock "now", estimated from the last live message
        dev_now = tel["t"] + (now - tel["recv"]) * speed
        res["device_now"] = dev_now
        res["age_s"] = dev_now - tel["t"]                       # device seconds
        res["age_real_s"] = now - tel["recv"]
        stale = res["age_real_s"] > max(30.0, 3 * 60.0 / speed)
        online = durum.get("state") == "online" and not stale
        res["online"] = online
        lower, upper = tel["lower"], tel["upper"]
        w = tel["w"]
        res["status"] = "unknown" if w is None else ("dry" if w < lower else ("wet" if w > upper else "ok"))
        # water left in the tank: 2.5 L at the last refill minus the doses since then
        ref = self.store.q("SELECT MAX(t) AS t FROM refills WHERE dev=?", (dev,), one=True)
        ev_ref = self.store.q("SELECT MAX(t) AS t FROM events WHERE dev=? AND type='refill'", (dev,), one=True)
        first = self.store.q("SELECT MIN(t) AS t FROM telemetry WHERE dev=?", (dev,), one=True)
        since = max([x for x in (ref["t"], ev_ref["t"], first["t"]) if x is not None])
        n_since = self.store.q("SELECT COUNT(*) AS n FROM events WHERE dev=? AND type='dose' AND t>=?",
                               (dev, since), one=True)["n"]
        tank_left = 0.0 if not tel["tank"] else max(0.0, TANK_ML - DOSE_ML * n_since)
        win = min(7 * 86400.0, max(dev_now - first["t"], 3600.0))
        n_week = self.store.q("SELECT COUNT(*) AS n FROM events WHERE dev=? AND type='dose' AND t>=?",
                              (dev, dev_now - win), one=True)["n"]
        use_day = DOSE_ML * n_week / (win / 86400.0)
        res["water"] = dict(tank_ml=tank_left, use_ml_day=use_day,
                            days_left=(tank_left / use_day) if use_day > 0 else None,
                            since_refill_t=since)
        last_dose = self.store.q("SELECT MAX(t) AS t FROM events WHERE dev=? AND type='dose'", (dev,), one=True)
        res["last_dose_t"] = last_dose["t"]
        # alerts: only things the user has to act on
        if not online:
            res["alerts"].append(dict(code="offline", title="Offline on the panel", text="The device has no network",
                                      action="Watering continues; check the Wi-Fi", reset=False))
        if tel["state"] == "locked" and tel["fault"] in FAULTS:
            title, text, action = FAULTS[tel["fault"]]
            res["alerts"].append(dict(code="E%d" % tel["fault"], title=title, text=text, action=action,
                                      reset=tel["fault"] != 3))
        cap = self.store.q("SELECT MAX(t) AS t FROM events WHERE dev=? AND type='cap_warning'", (dev,), one=True)
        if cap["t"] and dev_now - cap["t"] < 86400 and tel["doses_24h"] * DOSE_ML >= 420 - DOSE_ML:
            res["alerts"].append(dict(code="cap", title="Daily limit warning",
                                      text="Unusually much water was needed today",
                                      action="Check the pump and hose", reset=False))
        days_left = res["water"]["days_left"]
        if tel["tank"] and days_left is not None and days_left < 3:
            res["alerts"].append(dict(code="water", title="Refill soon",
                                      text="About %.1f days of water left" % days_left,
                                      action="Refill the tank, then press \"I refilled it\"", reset=False))
        return res

    def history(self, dev, days):
        tel = self.latest(dev)
        if not tel:
            return dict(t=[], w=[], doses=[])
        for tbl in ("telemetry", "events"):     # retention: 14 days (+1 day margin) of device time
            self.store.x("DELETE FROM %s WHERE dev=? AND t < ?" % tbl, (dev, tel["t"] - 15 * 86400))
        t0 = tel["t"] - days * 86400
        rows = self.store.q("SELECT t, w FROM telemetry WHERE dev=? AND t>=? ORDER BY t", (dev, t0))
        step = max(1, len(rows) // 1500)
        rows = rows[::step]
        doses = [r["t"] for r in self.store.q("SELECT t FROM events WHERE dev=? AND type='dose' AND t>=? "
                                              "ORDER BY t", (dev, t0))]
        return dict(t=[r["t"] for r in rows], w=[r["w"] for r in rows], doses=doses,
                    lower=tel["lower"], upper=tel["upper"], t_end=tel["t"], days=days)

    def events(self, dev, n=30):
        return [json.loads(r["json"]) for r in self.store.q(
            "SELECT json FROM events WHERE dev=? ORDER BY t DESC, recv DESC LIMIT ?", (dev, n))]

    def suggestions(self, dev):
        out = []
        for r in self.store.q("SELECT * FROM suggestions WHERE dev=? AND status='pending' ORDER BY id DESC",
                              (dev,)):
            s = json.loads(r["json"])
            s["sid"] = r["id"]
            out.append(s)
        return out

    def latency(self):
        out = {}
        for kind in ("broker", "panel"):
            v = sorted(r["ms"] for r in self.store.q("SELECT ms FROM latency WHERE kind=?", (kind,)))
            if v:
                out[kind] = dict(n=len(v), p50_ms=v[len(v) // 2], p95_ms=v[max(0, int(0.95 * len(v)) - 1)],
                                 max_ms=v[-1], within_3s=sum(1 for x in v if x <= 3000) / len(v))
        return out

    # ------------------------------------------------------------------ actions
    def current_settings(self, dev):
        r = self.store.q("SELECT json FROM settings WHERE dev=?", (dev,), one=True)
        if r:
            return json.loads(r["json"])
        tel = self.latest(dev) or {}
        return dict(profile=tel.get("profile", "pothos"), lower=tel.get("lower", 35.0),
                    upper=tel.get("upper", 75.0))

    def set_settings(self, dev, body):
        s = dict(self.current_settings(dev))
        if body.get("profile") in PROFILES and body["profile"] != s.get("profile"):
            s["profile"] = body["profile"]
            s["lower"], s["upper"] = PROFILES[body["profile"]]
        for k in ("lower", "upper", "adc_air", "adc_water"):
            if body.get(k) is not None:
                s[k] = float(body[k]) if k in ("lower", "upper") else int(body[k])
        if not (5 <= s["lower"] and s["upper"] <= 95 and s["upper"] - s["lower"] >= 20):
            return False, "The band must be inside 5-95 % and at least 20 points wide."
        if "adc_air" in s and "adc_water" in s and not s["adc_air"] > s["adc_water"] + 200:
            return False, "Calibration: the reading in air must be clearly higher than in water."
        s["by"] = "panel"
        self.panel.publish("saksi/%s/ayar" % dev, json.dumps(s), qos=1, retain=True)
        self.store.x("INSERT OR REPLACE INTO settings VALUES(?,?)", (dev, json.dumps(s)))
        return True, s

    def reset_lock(self, dev):
        cmd = dict(cmd="reset_lock", id=uuid.uuid4().hex[:16], by="panel")
        self.panel.publish("saksi/%s/komut" % dev, json.dumps(cmd), qos=1, retain=False)
        return cmd

    def refilled(self, dev):
        st = self.state(dev)
        t = int(st.get("device_now") or time.time())
        self.store.x("INSERT INTO refills VALUES(?,?)", (dev, t))
        return t

    def decide(self, dev, sid, approve):
        r = self.store.q("SELECT * FROM suggestions WHERE id=? AND dev=?", (sid, dev), one=True)
        if not r or r["status"] != "pending":
            return False, "Suggestion not found"
        s = json.loads(r["json"])
        result = None
        if approve and s.get("type") == "threshold_change":
            ok, result = self.set_settings(dev, dict(lower=s["params"]["lower"], upper=s["params"]["upper"]))
            if not ok:
                return False, result
        self.store.x("UPDATE suggestions SET status=? WHERE id=?", ("approved" if approve else "dismissed", sid))
        return True, result

    def sim_control(self, dev, body):
        durum, _ = self.device_info(dev)
        if not durum.get("sim"):
            return False
        self.sim.publish("sim/%s/ctl" % dev, json.dumps(body), qos=1)
        return True


def make_handler(be):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            dev = q.get("id") or (be.devices() or [""])[0]
            if u.path == "/api/devices":
                return self._json(be.devices())
            if u.path == "/api/state":
                return self._json(be.state(dev))
            if u.path == "/api/history":
                return self._json(be.history(dev, float(q.get("days", HISTORY_DAYS))))
            if u.path == "/api/events":
                return self._json(be.events(dev))
            if u.path == "/api/suggestions":
                return self._json(be.suggestions(dev))
            if u.path == "/api/latency":
                return self._json(be.latency())
            if u.path == "/api/settings":
                return self._json(be.current_settings(dev))
            if u.path == "/api/stream":
                return self.stream()
            # static files of the panel
            name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            path = os.path.normpath(os.path.join(WEB, name))
            if not path.startswith(WEB) or not os.path.isfile(path):
                return self._json(dict(error="not found"), 404)
            ctype = {"html": "text/html; charset=utf-8", "js": "text/javascript", "css": "text/css",
                     "svg": "image/svg+xml", "png": "image/png"}.get(name.rsplit(".", 1)[-1], "text/plain")
            b = open(path, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            q = be.hub.add()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                        self.wfile.write(("data: %s\n\n" % json.dumps(msg)).encode())
                    except queue.Empty:
                        self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                be.hub.remove(q)

        def do_POST(self):
            u = urlparse(self.path)
            b = self._body()
            dev = b.get("id") or (be.devices() or [""])[0]
            if u.path == "/api/settings":
                ok, res = be.set_settings(dev, b)
                return self._json(dict(ok=ok, result=res), 200 if ok else 400)
            if u.path == "/api/reset":
                return self._json(dict(ok=True, command=be.reset_lock(dev)))
            if u.path == "/api/refill":
                return self._json(dict(ok=True, t=be.refilled(dev)))
            if u.path in ("/api/approve", "/api/dismiss"):
                ok, res = be.decide(dev, int(b.get("sid", 0)), u.path.endswith("approve"))
                return self._json(dict(ok=ok, result=res), 200 if ok else 400)
            if u.path == "/api/sim":
                body = {k: v for k, v in b.items() if k != "id"}
                return self._json(dict(ok=be.sim_control(dev, body)))
            if u.path == "/api/latency":
                now = time.time()
                for ms in b.get("panel_ms", [])[:200]:
                    if 0 <= ms < 600000:
                        be.store.x("INSERT INTO latency VALUES(?,?,?,?)", (dev, "panel", float(ms), now))
                return self._json(dict(ok=True))
            return self._json(dict(error="not found"), 404)

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18830)
    ap.add_argument("--http", type=int, default=8080)
    ap.add_argument("--db", default=os.path.join(ROOT, "backend", "saksi.db"))
    ap.add_argument("--panel-password", default="test-panel-pw")
    ap.add_argument("--sim-password", default="test-sim-pw")
    a = ap.parse_args()
    be = Backend(a)
    srv = ThreadingHTTPServer(("127.0.0.1", a.http), make_handler(be))
    srv.daemon_threads = True
    print("Backend running: panel at http://localhost:%d  (broker %s:%d, database %s)" % (
        a.http, a.host, a.port, os.path.relpath(a.db, ROOT)), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
