"""Software-in-the-loop test bench: the Python plant-soil model drives the
compiled firmware core (firmware/native/libsaksi.so) sample by sample, exactly
as the sim/{id}/nem topic or the Wokwi custom chip would on the device."""
import ctypes
import math
import os
import sys

import numpy as np

from model import PROFILES, SCENARIOS, PlantSoil, CapacitiveProbe

HERE = os.path.dirname(os.path.abspath(__file__))
LIB_NAME = {"win32": "saksi.dll", "darwin": "libsaksi.dylib"}.get(sys.platform, "libsaksi.so")
LIB_PATH = os.path.join(HERE, "..", "firmware", "native", LIB_NAME)
if not os.path.exists(LIB_PATH):
    sys.exit("Firmware core not built yet (%s missing). Run:  python run.py build" % LIB_NAME)
try:
    LIB = ctypes.CDLL(os.path.abspath(LIB_PATH))
except OSError as e:
    sys.exit("Could not load %s (%s).\nIt was probably built with a 32-bit compiler for a 64-bit Python. "
             "Rebuild it:  python run.py build" % (LIB_NAME, e))
LIB.saksi_create.restype = ctypes.c_void_p
LIB.saksi_create.argtypes = [ctypes.c_int] * 4 + [ctypes.c_float] * 5
LIB.saksi_tick.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                           ctypes.c_int, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                           ctypes.POINTER(ctypes.c_float)]
LIB.saksi_destroy.argtypes = [ctypes.c_void_p]
LIB.saksi_reset_lock.argtypes = [ctypes.c_void_p]
LIB.saksi_restore_lock.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint]
LIB.saksi_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_double)]

FINAL_CFG = dict(sample=2, avg=5, update=5, stuck=10, guard=3.0, cap=420.0)
A2_CFG = dict(sample=10, avg=5, update=1, stuck=5, guard=3.0, cap=420.0)

FLOW_NOMINAL_ML_S = 1000.0 / 60.0
FAULT_NAMES = {0: "none", 1: "sensor disconnected", 2: "out of range", 3: "tank low",
               4: "stuck value", 5: "no response to doses", 6: "daily limit"}

# fixed-schedule baseline, re-tuned to each plant's normal-room loss
SCHEDULE_INTERVAL_D = {"succulent": 7, "pothos": 3, "fern": 2}


def schedule_amount(profile):
    return SCHEDULE_INTERVAL_D[profile] * SCENARIOS["normal"]["et"] * PROFILES[profile]["kc"]


def schedule_first_day(profile, w0):
    """Best case for the baseline: phase the schedule so that, in the normal
    room, each watering lifts W from (lower + slack/2) to (upper - slack/2)."""
    p = PROFILES[profile]
    swing = schedule_amount(profile) / 700.0 * 100.0
    trigger = p["lower"] + (p["upper"] - p["lower"] - swing) / 2.0
    loss_pts_per_day = SCENARIOS["normal"]["et"] * p["kc"] / 700.0 * 100.0
    return max(0, int(round((w0 - trigger) / loss_pts_per_day - 8.0 / 24.0)))


def run_seed(profile, scenario, rep=0):
    return 1000 + 100 * rep + 10 * list(PROFILES).index(profile) + list(SCENARIOS).index(scenario)


def run(profile, scenario, seed=None, controller="c1", cfg=None, days=14.0,
        flow_mult=1.0, loss_mult=1.0, calib_max=3.0, faults=None, outages=None,
        w0=None, log_every=60, stop_after_lock_s=None, calib_fixed=None,
        drift_per_day=0.0, tau_min=8.0, day_var=0.15,
        reboot_after_lock_s=None, persist_lock=False):
    cfg = dict(FINAL_CFG if cfg is None else cfg)
    seed = run_seed(profile, scenario) if seed is None else seed
    rng = np.random.default_rng(seed)
    prof = PROFILES[profile]
    plant = PlantSoil(profile, scenario,
                      w0 if w0 is not None else (prof["lower"] + prof["upper"]) / 2.0,
                      loss_mult, tau_s=tau_min * 60.0)
    probe = CapacitiveProbe(rng, calib_max, drift_per_day=drift_per_day)
    if calib_fixed is not None:
        probe.offset = calib_fixed
    dt = cfg["sample"]
    n = int(days * 86400 / dt)
    noise = rng.normal(0.0, probe.sigma, n)
    day_mult = rng.uniform(1.0 - day_var, 1.0 + day_var, int(days) + 2)
    faults = faults or []
    outages = outages or []

    h = None
    if controller == "c1":
        h = LIB.saksi_create(dt, cfg["avg"], cfg["update"], cfg["stuck"], cfg["guard"],
                             prof["lower"], prof["upper"], prof["fill"], cfg["cap"])
    out = (ctypes.c_float * 7)()

    log_t, log_w, log_wm = [], [], []
    doses = []           # (t_s, true W at start, delivered ml)
    lock_events = []     # (t_s, fault code)
    above_run = longest_above = 0.0
    in_band_steps = 0
    below_steps = 0
    delivered = 0.0
    delivered_at_upper = 0.0
    doses_at_upper = 0
    stuck_raw = None
    last_state = 0
    w_start = w0 if w0 is not None else (prof["lower"] + prof["upper"]) / 2.0
    sched_next = schedule_first_day(profile, w_start) * 86400.0 + 8 * 3600.0
    sched_int = SCHEDULE_INTERVAL_D[profile] * 86400.0
    sched_amt = schedule_amount(profile)
    w_min, w_max = 1e9, -1e9
    warn_steps = 0
    lower, upper = prof["lower"], prof["upper"]
    display_gaps = []
    last_display = None
    lock_t = None
    rebooted_at = None
    last_fault = 0

    for i in range(n):
        now = i * dt
        hour = (now / 3600.0) % 24.0
        day = int(now // 86400)
        w = plant.w

        # ---- sensor (with injected faults) ----
        w_meas = w + probe.offset + probe.drift * now / 86400.0 + noise[i]
        raw = probe.raw_from_w(w_meas)
        tank_ok = True
        for f in faults:
            if now >= f["t"]:
                k = f["type"]
                if k == "disconnect":
                    raw = int(rng.integers(0, 25))       # 1 MOhm pull-down -> ~0 V
                elif k == "out_of_range":
                    raw = f.get("value", 4095)
                elif k == "stuck":
                    if stuck_raw is None:
                        stuck_raw = raw
                    raw = stuck_raw
                elif k == "displaced":                 # probe lifted into dry top layer
                    raw = probe.raw_from_w(f.get("w_dry", 8.0) + noise[i])
                elif k == "tank_low":
                    tank_ok = False
        connected = not any(a <= now < b for a, b in outages)
        t_c, rh, lux = plant.climate(hour)

        # ---- optional reboot of the device some time after the first lock ----
        if (reboot_after_lock_s is not None and lock_t is not None and rebooted_at is None
                and now >= lock_t + reboot_after_lock_s):
            saved_fault = last_fault                    # what the target code keeps in NVS
            LIB.saksi_destroy(h)
            h = LIB.saksi_create(dt, cfg["avg"], cfg["update"], cfg["stuck"], cfg["guard"],
                                 prof["lower"], prof["upper"], prof["fill"], cfg["cap"])
            if persist_lock:
                LIB.saksi_restore_lock(h, saved_fault, int(now))
            rebooted_at = now
            last_state = 0

        # ---- controller ----
        add = 0.0
        if controller == "c1":
            LIB.saksi_tick(h, int(now), raw, int(tank_ok), int(connected), t_c, rh, lux, out)
            pump_ms = out[0]
            if out[5] > 0.5:
                if last_display is not None:
                    display_gaps.append(now - last_display)
                last_display = now
            state = int(out[1])
            last_fault = int(out[2])
            if state == 2 and last_state != 2:
                lock_events.append((now, int(out[2])))
                lock_t = now
            last_state = state
            if out[6] > 0.5:
                warn_steps += 1
            if pump_ms > 0:
                add = FLOW_NOMINAL_ML_S * flow_mult * pump_ms / 1000.0
        elif controller == "schedule":
            if now >= sched_next:
                add = sched_amt
                sched_next += sched_int
        if add > 0:
            doses.append((now, w, add))
            delivered += add
            if w >= upper:
                doses_at_upper += 1
                delivered_at_upper += add
            plant.add_water(add)

        # ---- plant ----
        plant.step(dt, hour, day_mult[day])
        w = plant.w
        w_min = min(w_min, w)
        w_max = max(w_max, w)
        if lower <= w <= upper:
            in_band_steps += 1
        if w < lower:
            below_steps += 1
        if w > upper:
            above_run += dt
            longest_above = max(longest_above, above_run)
        else:
            above_run = 0.0
        if i % max(1, int(log_every / dt)) == 0:
            log_t.append(now)
            log_w.append(w)
            log_wm.append(w_meas)
        if (reboot_after_lock_s is not None and rebooted_at is not None
                and now - rebooted_at >= (stop_after_lock_s or 7200)):
            n = i + 1
            break
        if (reboot_after_lock_s is None and stop_after_lock_s is not None and lock_t is not None
                and now - lock_t >= stop_after_lock_s):
            n = i + 1
            break

    stats = None
    if h is not None:
        s = (ctypes.c_double * 11)()
        LIB.saksi_stats(h, s)
        stats = dict(doses=s[0], pumped_nominal=s[1], published=s[2], replayed=s[3],
                     dropped=s[4], buffered=s[5], display_updates=s[6], lock_t=s[7],
                     replay_span_s=s[8], record_bytes=s[9], cap_hits=s[10])
        LIB.saksi_destroy(h)

    return dict(
        profile=profile, scenario=scenario, seed=seed, controller=controller,
        calib_offset=probe.offset, steps=n, dt=dt,
        in_band=in_band_steps / n, below_frac=below_steps / n,
        longest_above_h=longest_above / 3600.0,
        delivered_ml=delivered, drained_ml=plant.drained,
        delivered_at_upper_ml=delivered_at_upper, doses_at_upper=doses_at_upper,
        wasted_ml=plant.drained + delivered_at_upper,
        n_doses=len(doses), et_ml=plant.et_total, w_min=w_min, w_max=w_max,
        cap_warning_h=warn_steps * dt / 3600.0,
        locks=lock_events, doses=doses, stats=stats, rebooted_at=rebooted_at,
        display_gap_max=max(display_gaps) if display_gaps else None,
        log_t=np.array(log_t), log_w=np.array(log_w), log_wm=np.array(log_wm),
    )
