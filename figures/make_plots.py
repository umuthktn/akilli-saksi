"""Result figures for the final report (static, print). Run from project root."""
import json
import os

import matplotlib
from matplotlib import font_manager


def _font():
    names = {f.name for f in font_manager.fontManager.ttflist}
    return next((n for n in ("Carlito", "Calibri") if n in names), "DejaVu Sans")


matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R = os.path.join(ROOT, "results")
F = os.path.join(ROOT, "figures")

BLUE, ORANGE = "#257de0", "#f47230"
INK, INK2, GRID, BAND = "#191919", "#666666", "#e3e3e3", "#efefef"
plt.rcParams.update({
    "font.family": _font(), "font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "legend.frameon": False, "savefig.dpi": 200, "savefig.bbox": "tight",
})
PROF = {"succulent": (15, 50), "pothos": (35, 75), "fern": (55, 90)}
ROOMS = ["normal", "hot_dry", "cool_humid"]
ROOM_LBL = {"normal": "normal", "hot_dry": "hot-dry", "cool_humid": "cool-humid"}

S = json.load(open(os.path.join(R, "validation_summary.json")))
T = np.load(os.path.join(R, "traces.npz"))


def get(set_name, p, s, rep=0):
    for r in S:
        if r["set"] == set_name and r["profile"] == p and r["scenario"] == s and r["rep"] == rep:
            return r
    raise KeyError((set_name, p, s, rep))


def fig_traces():
    fig, axes = plt.subplots(3, 1, figsize=(6.8, 6.4), sharex=True)
    for ax, p in zip(axes, PROF):
        lo, up = PROF[p]
        ax.axhspan(lo, up, color=BAND, zorder=0)
        for key, col, lbl in (("schedule", ORANGE, "Fixed schedule (best-phased)"),
                              ("final", BLUE, "Concept 1, final design")):
            t = T[f"{key}|0|{p}|hot_dry|t"] / 86400
            w = T[f"{key}|0|{p}|hot_dry|w"]
            ax.plot(t, w, color=col, lw=1.4, label=lbl)
        ax.set_ylim(0, 100)
        ax.set_ylabel("W (%)")
        ax.text(0.01, 0.93, f"{p}  (target band {lo}-{up} %)", transform=ax.transAxes,
                va="top", color=INK, fontsize=10, fontweight="bold")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", bbox_to_anchor=(0.5, 1.03), ncol=2, fontsize=9)
    axes[-1].set_xlabel("Simulated time (days)")
    axes[-1].set_xlim(0, 14)
    fig.savefig(os.path.join(F, "fig_traces_hotdry.png"))
    plt.close(fig)


def fig_inband():
    labels, c1, sc = [], [], []
    for p in PROF:
        for s in ROOMS:
            labels.append(f"{p}\n{ROOM_LBL[s]}")
            c1.append(100 * get("final", p, s)["in_band"])
            sc.append(100 * get("schedule", p, s)["in_band"])
    x = np.arange(len(labels))
    fig, ax = plt.subplots(figsize=(6.8, 3.2))
    b1 = ax.bar(x - 0.2, c1, 0.38, color=BLUE, label="Concept 1, final design")
    b2 = ax.bar(x + 0.2, sc, 0.38, color=ORANGE, label="Fixed schedule (best-phased)")
    ax.axhline(95, color=INK, lw=1.0, ls="--", label="R1 target (95 %)")
    for xi, v in zip(x + 0.2, sc):
        ax.text(xi, v + 1.5, f"{v:.0f}", ha="center", fontsize=8, color=INK2)
    ax.set_xticks(x, labels, fontsize=8.5)
    ax.set_ylabel("Time in target band (%)")
    ax.set_ylim(0, 112)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=3, fontsize=9)
    fig.savefig(os.path.join(F, "fig_inband.png"))
    plt.close(fig)


def fig_water():
    labels, c1, sc, wasted = [], [], [], []
    for p in PROF:
        for s in ROOMS:
            labels.append(f"{p}\n{ROOM_LBL[s]}")
            c1.append(get("final", p, s)["delivered_ml"] / 1000)
            r = get("schedule", p, s)
            sc.append(r["delivered_ml"] / 1000)
            wasted.append(r["wasted_ml"])
    x = np.arange(len(labels))
    fig, ax = plt.subplots(figsize=(6.8, 3.2))
    ax.bar(x - 0.2, c1, 0.38, color=BLUE, label="Concept 1, final design")
    ax.bar(x + 0.2, sc, 0.38, color=ORANGE, label="Fixed schedule (best-phased)")
    ax.axhline(2.5, color=INK, lw=1.0, ls="--")
    ax.text(-0.5, 2.55, "R12: usable reservoir 2.5 L", ha="left", va="bottom", fontsize=9, color=INK)
    for xi, v, wv in zip(x + 0.2, sc, wasted):
        if wv > 0:
            ax.text(xi, v + 0.05, f"{wv:.0f} ml\nwasted", ha="center", fontsize=7.5, color=INK2)
    ax.set_xticks(x, labels, fontsize=8.5)
    ax.set_ylabel("Water pumped in 14 days (L)")
    ax.set_ylim(0, 2.9)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=2, fontsize=9)
    fig.savefig(os.path.join(F, "fig_water.png"))
    plt.close(fig)


def fig_faults():
    fl = json.load(open(os.path.join(R, "faults.json")))
    kinds = ["disconnect", "out_of_range", "tank_low", "stuck", "displaced"]
    names = ["Sensor\ndisconnected", "Out-of-range\nvalue", "Tank\nlow", "Stuck\nvalue", "Probe displaced\n(no response)"]
    fig, ax = plt.subplots(figsize=(6.8, 3.0))
    for i, k in enumerate(kinds):
        ys = [f["detection_s"] for f in fl if f["kind"] == k]
        xs = i + np.linspace(-0.15, 0.15, len(ys))
        ax.plot(xs, ys, "o", ms=6, color=BLUE, mec="white", mew=1.2)
    ax.set_yscale("log")
    ax.set_xticks(range(len(kinds)), names, fontsize=8.5)
    ax.set_xlim(-0.6, len(kinds) - 0.4)
    ax.plot([-0.5, 3.5], [60, 60], color=INK, lw=1.0, ls="--")
    ax.text(3.45, 80, "R3 limit 60 s", ha="right", fontsize=9, color=INK)
    ax.plot([3.6, 4.4], [3 * 1200 + 60, 3 * 1200 + 60], color=INK, lw=1.0, ls="--")
    ax.text(4.0, 3 * 1200 + 900, "3 dose cycles", ha="center", fontsize=9, color=INK)
    ax.set_ylabel("Detection time (s, log scale)")
    ax.set_ylim(0.5, 20000)
    fig.savefig(os.path.join(F, "fig_faults.png"))
    plt.close(fig)


def fig_a2_lock():
    key = "a2_sensing|2|fern|hot_dry"
    t = T[key + "|t"] / 86400
    w = T[key + "|w"]
    r = get("a2_sensing", "fern", "hot_dry", 2)
    tl = r["locks"][0][0] / 86400
    fig, ax = plt.subplots(figsize=(6.8, 2.6))
    ax.axhspan(55, 90, color=BAND, zorder=0)
    ax.plot(t, w, color=ORANGE, lw=1.4, label="A2 sensing rule (10 s, 5 identical readings)")
    t2 = T["final|0|fern|hot_dry|t"] / 86400
    w2 = T["final|0|fern|hot_dry|w"]
    ax.plot(t2, w2, color=BLUE, lw=1.4, label="Final rule (2 s, 10 identical readings)")
    ax.axvline(tl, color=INK, lw=1.0, ls=":")
    ax.annotate("false 'stuck sensor' lock:\npump disabled, plant dries",
                xy=(tl, 60), xytext=(tl + 1.2, 20), fontsize=9, color=INK,
                arrowprops=dict(arrowstyle="->", color=INK, lw=0.8))
    ax.set_ylim(0, 100)
    ax.set_xlim(0, 14)
    ax.set_ylabel("W (%)")
    ax.set_xlabel("Simulated time (days) - fern, hot-dry room")
    ax.legend(loc="center right", bbox_to_anchor=(1.0, 0.36), fontsize=8.5)
    fig.savefig(os.path.join(F, "fig_a2_falselock.png"))
    plt.close(fig)


if __name__ == "__main__":
    fig_traces()
    fig_inband()
    fig_water()
    fig_faults()
    fig_a2_lock()
    print("ok")
