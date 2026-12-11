"""Figures for the technical report, drawn from docs/results/metrics.json. Run: python report/make_figures.py . report/figures"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

REPO = Path(sys.argv[1])
OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
m = json.loads((REPO / "docs/results/metrics.json").read_text())

BLUE, ORANGE, MUTED = "#338ced", "#e76624", "#b8bec6"
INK, INK2, GRID = "#191919", "#5f6670", "#e7e7e7"
RAMP = ["#f4f8fe", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
plt.rcParams.update({"font.family": "Inter", "font.size": 9, "axes.titlesize": 10, "savefig.dpi": 200,
                     "axes.edgecolor": INK2, "xtick.color": INK2, "ytick.color": INK2})


def tidy(ax, keep=("bottom",)):
    for s in ("top", "right", "left", "bottom"):
        ax.spines[s].set_visible(s in keep)
    ax.set_axisbelow(True)


def save(fig, name):
    fig.tight_layout()
    fig.savefig(OUT / name, facecolor="white")
    plt.close(fig)


# 1. Architecture: how one reading moves through the four containers (drawn by hand for an A4 page).
from matplotlib.patches import FancyBboxPatch
fig, ax = plt.subplots(figsize=(7.6, 3.0))
ax.set_xlim(0, 11.9); ax.set_ylim(0, 4.3); ax.axis("off")
W, H = 2.2, 0.98
box = {}
def node(key, x, y, text, fill="#ffffff"):
    ax.add_patch(FancyBboxPatch((x - W / 2, y - H / 2), W, H, boxstyle="round,pad=0.02,rounding_size=0.12",
                                linewidth=1.1, edgecolor="#9aa3ad", facecolor=fill, zorder=2))
    ax.text(x, y, text, ha="center", va="center", fontsize=7.0, color=INK, zorder=3, linespacing=1.3)
    box[key] = (x, y)
def arrow(a, b, label="", both=False, lx=0, ly=0.13):
    (x1, y1), (x2, y2) = box[a], box[b]
    if y1 == y2:
        sx = 1 if x2 > x1 else -1
        p1, p2 = (x1 + sx * W / 2, y1), (x2 - sx * W / 2, y2)
    else:
        p1, p2 = (x1, y1 - H / 2), (x2, y2 + H / 2)
    ax.annotate("", xy=p2, xytext=p1, arrowprops=dict(arrowstyle="<|-|>" if both else "-|>", color=INK2, lw=1.1, shrinkA=0, shrinkB=0, mutation_scale=10), zorder=1)
    if label:
        ax.text((p1[0] + p2[0]) / 2 + lx, (p1[1] + p2[1]) / 2 + ly, label, ha="center", va="bottom", fontsize=6.6, color=INK2, linespacing=1.1)
ax.add_patch(FancyBboxPatch((2.95, 0.25), 8.9, 3.75, boxstyle="round,pad=0,rounding_size=0.15", linewidth=1, linestyle=(0, (4, 3)), edgecolor="#9aa3ad", facecolor="none"))
ax.text(3.1, 3.78, "Docker Compose, one private network", fontsize=7.0, color=INK2, va="center")
node("wear", 1.1, 3.0, "Wearables\nsmartwatch +\nchest sensor", "#f4f8fe")
node("gw", 4.3, 3.0, "Ward gateway (edge)\nbuffers offline\nNEWS2 backup")
node("mq", 7.5, 3.0, "Mosquitto\nMQTT broker")
node("doc", 1.1, 1.0, "Clinician", "#fdeee6")
node("dash", 4.3, 1.0, "React dashboard\n(Tailwind)")
node("api", 7.5, 1.0, "FastAPI service\ncleaning (R9), model,\nalerts, sign-in")
node("db", 10.65, 1.0, "SQLite\nreadings, alerts,\naudit log")
arrow("wear", "gw", "every\nminute")
arrow("gw", "mq", "MQTT")
arrow("mq", "api", "", lx=0.0)
arrow("api", "dash", "live\nupdates")
arrow("dash", "doc", "alerts")
arrow("api", "db", "", both=True)
fig.savefig(OUT / "fig1_architecture.png", facecolor="white", bbox_inches="tight", pad_inches=0.05)
plt.close(fig)

# 2. How rare each class is in the test set (why accuracy alone misleads).
dist = m["label_distribution"]["test"]
labels = ["Normal", "Warning", "Critical"]
vals = [dist[k] for k in labels]
total = sum(vals)
fig, ax = plt.subplots(figsize=(6.0, 2.1))
ax.barh(labels, vals, color=BLUE, height=0.55)
for i, v in enumerate(vals):
    ax.text(v + total * 0.01, i, f"{v:,}  ({v / total:.1%})", va="center", color=INK)
ax.set_xlim(0, max(vals) * 1.28)
ax.invert_yaxis()
ax.set_title("Readings in the test set by class (1,500 unseen patients)", loc="left", color=INK)
ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, _: f"{x:,.0f}"))
ax.grid(axis="x", color=GRID)
ax.tick_params(axis="y", colors=INK, length=0)
tidy(ax)
save(fig, "fig2_class_balance.png")

# 3. Model comparison on unseen patients, the chosen model highlighted.
names = ["Majority baseline", "NEWS2 rule", "Logistic Regression", "Random Forest", "Model @ τ"]
shown = ["Majority baseline", "NEWS2 rule", "Logistic Regression", "Random Forest", "Smart Vitals Risk Model"]
res = {n: m["results"][n]["test"] for n in names}
fig, axes = plt.subplots(1, 2, figsize=(7.6, 2.9), sharey=True)
for ax, (col, title) in zip(axes, [("macro_f1", "Macro F1"), ("critical_recall", "Critical recall")]):
    v = [res[n][col] for n in names]
    colors = [BLUE if s == "Smart Vitals Risk Model" else MUTED for s in shown]
    ax.barh(range(len(v)), v, color=colors, height=0.6)
    for i, x in enumerate(v):
        txt = f"{x:.0%}" if col == "critical_recall" else f"{x:.2f}"
        ax.text(x + 0.015, i, txt, va="center", color=INK, fontsize=8.5)
    ax.set_xlim(0, 1.12)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_title(title, loc="left", color=INK)
    ax.grid(axis="x", color=GRID)
    tidy(ax)
axes[0].set_yticks(range(len(shown)), shown, color=INK)
axes[0].tick_params(axis="y", length=0)
axes[0].invert_yaxis()
save(fig, "fig3_model_comparison.png")

# 4. Confusion matrix of the deployed model (the matrix of hits and misses).
cm = np.array(m["metadata"]["test_metrics_deployment_policy"]["confusion_matrix"])
norm = cm / cm.sum(axis=1, keepdims=True)
fig, ax = plt.subplots(figsize=(4.4, 3.7))
ax.imshow(norm, cmap=LinearSegmentedColormap.from_list("sv", RAMP), vmin=0, vmax=1)
for i in range(3):
    for j in range(3):
        ax.text(j, i, f"{norm[i, j]:.0%}\n{cm[i, j]:,}", ha="center", va="center", fontsize=9,
                color="white" if norm[i, j] > 0.55 else INK)
ax.set_xticks(range(3), labels, color=INK)
ax.set_yticks(range(3), labels, color=INK)
ax.tick_params(length=0)
ax.set_xlabel("Predicted class", color=INK2)
ax.set_ylabel("True class (row %)", color=INK2)
ax.set_title("Smart Vitals Risk Model, test patients", loc="left", color=INK)
for s in ax.spines.values():
    s.set_visible(False)
save(fig, "fig4_confusion_matrix.png")

# 5. Lead time: share of deteriorations already flagged Critical k hours before the event.
fig, ax = plt.subplots(figsize=(6.0, 3.2))
for key, label, color, marker in [("Deployed policy", "Smart Vitals Risk Model", BLUE, "o"), ("NEWS2 rule", "NEWS2 rule", ORANGE, "s")]:
    curve = {int(k): v for k, v in m["lead_curves"][key].items()}
    ks = sorted(curve)
    ax.plot(ks, [curve[k] for k in ks], color=color, linewidth=2, marker=marker, markersize=4.5)
    x0, y0 = (5.15, 0.84) if color == BLUE else (1.1, 0.78)
    ax.text(x0, y0, label, color=INK, fontsize=8.5)
ax.set_xlabel("Hours before the deterioration event", color=INK2)
ax.set_ylabel("Events already flagged Critical", color=INK2)
ax.set_ylim(0, 1.02)
ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
ax.set_title("Early warning lead time, 295 events in test patients", loc="left", color=INK)
ax.grid(color=GRID)
tidy(ax, keep=("bottom", "left"))
save(fig, "fig5_lead_time.png")

# 6. Which inputs the model relies on (permutation importance), with readable names.
base = {"hr_bpm": "Heart rate", "spo2_pct": "SpO2", "resp_bpm": "Respiration rate", "sbp_mmhg": "Systolic BP",
        "dbp_mmhg": "Diastolic BP", "temp_c": "Temperature", "on_oxygen": "On oxygen", "pulse_pressure": "Pulse pressure",
        "map_mmhg": "Mean arterial pressure", "shock_index": "Shock index"}
def nice(f):
    for suf, txt in (("_d3h", ", change over 3 h"), ("_d1h", ", change over 1 h")):
        if f.endswith(suf):
            return base[f[: -len(suf)]] + txt
    return base[f]
imp = m["importance"][:10][::-1]
fig, ax = plt.subplots(figsize=(6.2, 3.4))
ax.barh([nice(d["feature"]) for d in imp], [d["importance_mean"] for d in imp], xerr=[d["importance_std"] for d in imp],
        color=BLUE, height=0.6, error_kw={"ecolor": INK2, "elinewidth": 0.8, "capsize": 0})
ax.set_title("Top 10 model inputs (drop in validation F1 when shuffled)", loc="left", color=INK)
ax.grid(axis="x", color=GRID)
ax.tick_params(axis="y", colors=INK, length=0)
tidy(ax)
save(fig, "fig6_feature_importance.png")

# 7. Fairness: Critical recall by age band.
bands = m["slices"]["by_age_band"]
fig, ax = plt.subplots(figsize=(6.0, 2.5))
x = [b["age_band"].replace("–", " to ") for b in bands]
y = [b["critical_recall"] for b in bands]
ax.scatter(x, y, color=BLUE, s=60, zorder=3)
for i, v in enumerate(y):
    ax.text(i, v + 0.008, f"{v:.1%}", ha="center", color=INK, fontsize=8.5)
ax.set_ylim(0.85, 1.0)
ax.set_xlim(-0.5, len(x) - 0.5)
ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
ax.set_title("Critical recall by age band, test patients (axis from 85%)", loc="left", color=INK)
ax.set_xlabel("Patient age", color=INK2)
ax.grid(axis="y", color=GRID)
ax.tick_params(axis="x", colors=INK, length=0)
tidy(ax, keep=("bottom",))
save(fig, "fig7_fairness_age.png")
print("figures written to", OUT)
