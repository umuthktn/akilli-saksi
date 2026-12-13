"""Plant-soil water balance model of the Akilli Saksi test bench (F10).

Root-zone water balance after FAO-56 [Allen et al. 1998], reduced to one pot:
  S(t+dt) = S(t) + I_in - ET_c * Ks * dt - D
with S the usable water in the pot (ml), I_in the water that has soaked in
from the surface, ET_c the crop water loss and D the drainage above field
capacity. W = 100 * S / TAW is the "usable water %" used everywhere in the
project. All parameters are the Assignment 2 [VARSAYIM] values (A2 Table 6.1).
"""
import math

TAW_ML = 700.0            # 2.0 L soil x (0.45 - 0.10)
THETA_WP, THETA_FC = 0.10, 0.45
TAU_INFIL_S = 8 * 60      # surface -> root zone time constant
KS_THRESHOLD = 30.0       # W below which loss is reduced (FAO-56 Ks, p = 0.7)
DAY_START_H, DAY_END_H = 7, 19
DAY_SHARE = 0.80          # 80 % of the daily loss happens in daylight

PROFILES = {
    # W % band, species coefficient
    "succulent": dict(lower=15.0, upper=50.0, kc=0.5),
    "pothos":    dict(lower=35.0, upper=75.0, kc=1.0),
    "fern":      dict(lower=55.0, upper=90.0, kc=1.2),
}
FILL_MARGIN = 12.0        # fill target = upper - 12 (report Eq. 6)
for _p in PROFILES.values():
    _p["fill"] = _p["upper"] - FILL_MARGIN

SCENARIOS = {
    # daily loss for kc = 1 (ml/day), room climate for telemetry and advisor
    "normal":     dict(et=60.0,  temp=22.0, rh=50.0, lux_day=900.0),
    "hot_dry":    dict(et=110.0, temp=29.0, rh=25.0, lux_day=1500.0),
    "cool_humid": dict(et=35.0,  temp=17.0, rh=75.0, lux_day=500.0),
}


class PlantSoil:
    def __init__(self, profile, scenario, w0, loss_mult=1.0, tau_s=TAU_INFIL_S):
        self.tau_s = tau_s
        self.p = PROFILES[profile]
        self.s = SCENARIOS[scenario]
        self.stored = w0 / 100.0 * TAW_ML
        self.transit = 0.0
        self.loss_mult = loss_mult
        self.drained = 0.0
        self.et_total = 0.0
        self.k_inf = None

    @property
    def w(self):
        return 100.0 * self.stored / TAW_ML

    def add_water(self, ml):
        self.transit += ml

    def step(self, dt, hour, day_mult):
        if self.k_inf is None or self._dt != dt:
            self._dt = dt
            self.k_inf = 1.0 - math.exp(-dt / self.tau_s)
        moved = self.transit * self.k_inf
        self.transit -= moved
        self.stored += moved
        daily = self.s["et"] * self.p["kc"] * self.loss_mult * day_mult
        share = DAY_SHARE if DAY_START_H <= hour < DAY_END_H else 1.0 - DAY_SHARE
        rate = daily * share / (12 * 3600.0)          # ml/s
        w = self.w
        ks = 1.0 if w >= KS_THRESHOLD else max(w, 0.0) / KS_THRESHOLD
        loss = rate * ks * dt
        self.stored -= loss
        self.et_total += loss
        if self.stored > TAW_ML:                      # above field capacity
            self.drained += self.stored - TAW_ML
            self.stored = TAW_ML

    def climate(self, hour):
        day = DAY_START_H <= hour < DAY_END_H
        t = self.s["temp"] + (2.0 if day else -2.0)
        rh = self.s["rh"] + (-5.0 if day else 5.0)
        lux = self.s["lux_day"] if day else 5.0
        return t, rh, lux


class CapacitiveProbe:
    """Capacitive probe + ESP32 ADC. Calibration error is a fixed offset in W
    points per run, noise is white with sigma in W points per raw sample."""
    ADC_AIR, ADC_WATER = 2978, 1365

    def __init__(self, rng, calib_err_max=3.0, sigma_w=1.5, drift_per_day=0.0):
        self.offset = rng.uniform(-calib_err_max, calib_err_max)
        # slow drift of the probe reading (W points per day), random sign
        # (sign drawn only when drift is used, so the nominal runs keep their random sequence)
        self.drift = drift_per_day * (1 if rng.uniform() < 0.5 else -1) if drift_per_day else 0.0
        self.sigma = sigma_w
        self.rng = rng

    def raw_from_w(self, w_meas):
        theta = THETA_WP + w_meas / 100.0 * (THETA_FC - THETA_WP)
        raw = self.ADC_AIR - (self.ADC_AIR - self.ADC_WATER) * theta
        return int(min(4095, max(0, round(raw))))

    def counts_per_point(self):
        return (self.ADC_AIR - self.ADC_WATER) * (THETA_FC - THETA_WP) / 100.0
