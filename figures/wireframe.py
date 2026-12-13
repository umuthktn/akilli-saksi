"""Low-fidelity wireframe of two panel screens (Figure 6). Layout only."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, Circle

plt.rcParams.update({"font.family": "Carlito"})
INK, INK2, LINE, FILL, BLUE = "#191919", "#666666", "#9a9a9a", "#f3f3f3", "#257de0"


def rbox(ax, x, y, w, h, fc="white", ec=LINE, lw=0.9, r=6):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                                fc=fc, ec=ec, lw=lw))


def txt(ax, x, y, s, size=9, color=INK, weight="normal", ha="left", va="center"):
    ax.text(x, y, s, fontsize=size, color=color, fontweight=weight, ha=ha, va=va)


def check(ax, x, y, size=11):
    ax.text(x, y, "\u2713", fontsize=size, color="#008a17", fontweight="bold", ha="left", va="center",
            fontfamily="DejaVu Sans")


def button(ax, x, y, w, label, primary=False):
    rbox(ax, x, y, w, 22, fc=BLUE if primary else "white", ec=BLUE, r=5)
    txt(ax, x + w / 2, y + 11, label, 8.5, "white" if primary else BLUE, "bold", ha="center")


def phone(ax, x0, title):
    rbox(ax, x0, 0, 300, 600, fc="white", ec=INK2, lw=1.4, r=22)
    txt(ax, x0 + 150, 615, title, 10, INK, "bold", ha="center")
    rbox(ax, x0 + 10, 555, 280, 34, fc=FILL, ec=FILL, r=6)
    return x0 + 10


fig, ax = plt.subplots(figsize=(6.8, 6.4))
ax.set_xlim(-5, 645)
ax.set_ylim(-35, 630)
ax.axis("off")

# ---------- screen 1: status ----------
x = phone(ax, 0, "Status screen")
txt(ax, x + 8, 578, "Akıllı Saksı  ·  Pothos", 10, INK, "bold")
ax.add_patch(Circle((x + 12, 563), 3.5, color="#00a888"))
txt(ax, x + 20, 563, "online  ·  last reading 12 s ago", 7.5, INK2)
rbox(ax, x, 455, 280, 92)
txt(ax, x + 10, 532, "Soil moisture", 8.5, INK2)
check(ax, x + 10, 512, 15)
txt(ax, x + 32, 512, "OK  (54 %)", 15, INK, "bold")
ax.add_patch(Rectangle((x + 10, 474), 260, 12, fc=FILL, ec=LINE, lw=0.6))
ax.add_patch(Rectangle((x + 10 + 260 * 0.35, 474), 260 * 0.40, 12, fc="#cce3fd", ec=LINE, lw=0.6))
ax.add_patch(Rectangle((x + 10 + 260 * 0.54 - 1.5, 470), 3, 20, fc=INK, ec=INK))
txt(ax, x + 10, 464, "dry", 7.5, INK2)
txt(ax, x + 140, 464, "OK  35-75 %", 7.5, INK2, ha="center")
txt(ax, x + 270, 464, "wet", 7.5, INK2, ha="right")
for i, (lab, val) in enumerate((("Temperature", "28.6 °C"), ("Air humidity", "27 %"), ("Light", "870 lux"))):
    bx = x + i * 95
    rbox(ax, bx, 395, 88, 50)
    txt(ax, bx + 6, 430, lab, 7.5, INK2)
    txt(ax, bx + 6, 410, val, 11, INK, "bold")
rbox(ax, x, 335, 280, 52)
txt(ax, x + 10, 372, "Reservoir", 7.5, INK2)
txt(ax, x + 10, 352, "≈ 9 days left", 11, INK, "bold")
button(ax, x + 175, 349, 95, "I refilled it")
rbox(ax, x, 290, 280, 38)
txt(ax, x + 10, 316, "Last watering", 7.5, INK2)
txt(ax, x + 10, 300, "today 07:42  ·  4 doses  ·  140 ml", 9, INK)
rbox(ax, x, 195, 280, 88)
txt(ax, x + 10, 270, "14-day history", 7.5, INK2)
xs = [x + 15 + i * 18.5 for i in range(15)]
ys = [228, 222, 236, 230, 224, 238, 232, 226, 240, 233, 227, 237, 231, 225, 236]
ax.plot(xs, ys, color=BLUE, lw=1.2)
ax.add_patch(Rectangle((x + 12, 212), 262, 40, fc="none", ec=LINE, lw=0.5, ls="--"))
rbox(ax, x, 68, 280, 122, fc="#f7fbff", ec=BLUE)
txt(ax, x + 10, 175, "Suggestion (needs your approval)", 8, BLUE, "bold")
txt(ax, x + 10, 150, "Raise the air humidity around the plant,\ne.g. a pebble tray with water.", 8.5, INK)
txt(ax, x + 10, 116, "Why: mean air humidity was 25 % this week;\npothos range is 30-80 %.", 7.8, INK2)
button(ax, x + 10, 78, 120, "Approve", True)
button(ax, x + 150, 78, 120, "Reject")
ax.plot([x, x + 280], [55, 55], color=LINE, lw=0.6)
for i, lab in enumerate(("Status", "History", "Plant", "Setup")):
    txt(ax, x + 35 + i * 70, 35, lab, 8, BLUE if i == 0 else INK2, "bold" if i == 0 else "normal", ha="center")

# ---------- screen 2: calibration wizard ----------
x = phone(ax, 335, "Set-up wizard: probe calibration")
txt(ax, x + 8, 572, "Set-up  ·  step 3 of 5", 10, INK, "bold")
txt(ax, x + 10, 532, "Calibration point 2: in water", 11, INK, "bold")
txt(ax, x + 10, 490, "Put the probe in a glass of water up to\nthe line marked on the probe. Do not\nlet water reach the electronics.", 8.5, INK)
rbox(ax, x + 40, 300, 200, 160, fc=FILL)
ax.add_patch(Rectangle((x + 95, 315), 90, 90, fc="#cce3fd", ec=LINE, lw=0.8))
ax.add_patch(Rectangle((x + 132, 340), 16, 110, fc="white", ec=INK2, lw=0.9))
ax.plot([x + 126, x + 154], [395, 395], color="#ec4647", lw=1.2, ls="--")
txt(ax, x + 158, 395, "line", 7.5, INK2)
txt(ax, x + 140, 290, "drawing: probe in a glass", 7.5, INK2, ha="center")
rbox(ax, x, 200, 280, 70)
txt(ax, x + 10, 256, "Live reading", 7.5, INK2)
txt(ax, x + 10, 234, "1372  ·  stable", 14, INK, "bold")
check(ax, x + 150, 234, 14)
txt(ax, x + 10, 211, "expected range for water: 1200-1600", 7.5, INK2)
txt(ax, x + 10, 176, "If the value is outside the expected range,\nthe step repeats (R7, A2 Section 3).", 8, INK2)
button(ax, x + 10, 120, 120, "Back")
button(ax, x + 150, 120, 120, "OK, next step", True)
ax.plot([x, x + 280], [55, 55], color=LINE, lw=0.6)
txt(ax, x + 140, 35, "progress  ● ● ● ○ ○", 9, INK2, ha="center")

txt(ax, 320, -22, "Wireframe (layout only, example values) - not a screenshot of the built panel", 8.5, INK2, ha="center")
fig.savefig("fig_wireframe.png", dpi=200, bbox_inches="tight")
