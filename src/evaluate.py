"""Evaluation helpers: metrics, safety operating point, slices and figures."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, balanced_accuracy_score, confusion_matrix,
                             precision_recall_fscore_support)

from src.schema import LABELS

CRIT = LABELS.index("Critical")


def metrics(y_true, y_pred, hours: float | None = None) -> dict:
    """Headline + per-class metrics. ``hours`` (patient-hours observed) enables alarm-burden reporting
    (false Critical predictions per patient-hour and per patient-day)."""
    y_true, y_pred = np.asarray(y_true), np.asarray(y_pred)
    p, r, f, s = precision_recall_fscore_support(y_true, y_pred, labels=LABELS, zero_division=0)
    pm, rm, fm, _ = precision_recall_fscore_support(y_true, y_pred, labels=LABELS, average="macro", zero_division=0)
    pw, rw, fw, _ = precision_recall_fscore_support(y_true, y_pred, labels=LABELS, average="weighted", zero_division=0)
    cm = confusion_matrix(y_true, y_pred, labels=LABELS)
    out = {
        "n": int(len(y_true)),
        "accuracy": accuracy_score(y_true, y_pred),
        "balanced_accuracy": balanced_accuracy_score(y_true, y_pred),
        "macro_precision": pm, "macro_recall": rm, "macro_f1": fm,
        "weighted_precision": pw, "weighted_recall": rw, "weighted_f1": fw,
        "critical_recall": r[CRIT], "critical_precision": p[CRIT], "critical_f1": f[CRIT],
        "critical_missed_as_normal": int(cm[CRIT, LABELS.index("Normal")]),
        "per_class": {lab: {"precision": p[i], "recall": r[i], "f1": f[i], "support": int(s[i])} for i, lab in enumerate(LABELS)},
        "confusion_matrix": cm.tolist(),
    }
    if hours:
        false_crit = ((y_pred == "Critical") & (y_true != "Critical")).sum()
        out["false_critical_per_patient_hour"] = float(false_crit / hours)
        out["false_critical_per_patient_day"] = float(24 * false_crit / hours)
    return {k: (round(float(v), 4) if isinstance(v, (float, np.floating)) else v) for k, v in out.items()}


def predict_with_threshold(proba: np.ndarray, classes, tau: float) -> np.ndarray:
    """Safety operating point: predict Critical whenever P(Critical) ≥ tau, else the likelier of the rest."""
    classes = list(classes)
    if "Critical" not in classes or tau is None:          # degenerate data: no Critical class learnt
        return np.array(classes, dtype=object)[proba.argmax(axis=1)]
    ci = classes.index("Critical")
    rest = [i for i in range(len(classes)) if i != ci]
    pred = np.array(classes, dtype=object)[np.array(rest)[proba[:, rest].argmax(axis=1)]]
    pred[proba[:, ci] >= tau] = "Critical"
    return pred


def choose_threshold(proba, classes, y_true, target_recall: float = 0.95) -> dict:
    """Largest tau whose validation Critical recall still meets the target (max precision at that recall)."""
    y_true = np.asarray(y_true)
    if "Critical" not in list(classes) or not (y_true == "Critical").any():
        return {"tau": None, "val_critical_recall": None, "val_critical_precision": None, "target_recall": target_recall,
                "target_not_met": True, "note": "No Critical readings in training/validation data — threshold not tuned"}
    best = None
    for tau in np.round(np.arange(0.05, 0.96, 0.01), 2):
        pred = predict_with_threshold(proba, classes, tau)
        tp = ((pred == "Critical") & (y_true == "Critical")).sum()
        rec = tp / max(1, (y_true == "Critical").sum())
        prec = tp / max(1, (pred == "Critical").sum())
        if rec >= target_recall:
            best = {"tau": float(tau), "val_critical_recall": round(float(rec), 4), "val_critical_precision": round(float(prec), 4)}
    if best is None:   # target unreachable: take the lowest threshold tried (highest recall)
        pred = predict_with_threshold(proba, classes, 0.05)
        tp = ((pred == "Critical") & (y_true == "Critical")).sum()
        best = {"tau": 0.05, "val_critical_recall": round(float(tp / max(1, (y_true == "Critical").sum())), 4),
                "val_critical_precision": round(float(tp / max(1, (pred == "Critical").sum())), 4), "target_not_met": True}
    best["target_recall"] = target_recall
    return best


def _fast_scores(t: np.ndarray, p: np.ndarray) -> tuple[float, float]:
    """(Critical recall, macro-F1) from integer-coded labels — fast enough for bootstrapping."""
    cm = np.bincount(t * 3 + p, minlength=9).reshape(3, 3).astype(float)
    tp = np.diag(cm)
    prec = np.divide(tp, cm.sum(0), out=np.zeros(3), where=cm.sum(0) > 0)
    rec = np.divide(tp, cm.sum(1), out=np.zeros(3), where=cm.sum(1) > 0)
    f1 = np.divide(2 * prec * rec, prec + rec, out=np.zeros(3), where=(prec + rec) > 0)
    return rec[CRIT], f1.mean()


def bootstrap_ci(patient_ids, y_true, preds: dict, n_boot: int = 400, seed: int = 42, reference: str | None = None) -> dict:
    """Patient-level bootstrap 95% CIs for Critical recall and macro-F1 (+ paired difference vs ``reference``).

    Resampling whole patients (not rows) respects the within-patient correlation that a row
    bootstrap would ignore, so the intervals are honest about how few test patients there are.
    """
    code = {lab: i for i, lab in enumerate(LABELS)}
    t = np.array([code[v] for v in y_true])
    P = {k: np.array([code[v] for v in p]) for k, p in preds.items()}
    groups = [np.flatnonzero(patient_ids == pid) for pid in np.unique(patient_ids)]
    rng = np.random.default_rng(seed)
    draws = {k: [] for k in P}
    for _ in range(n_boot):
        ix = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        for k, p in P.items():
            draws[k].append(_fast_scores(t[ix], p[ix]))
    out = {}
    for k, d in draws.items():
        d = np.array(d)
        out[k] = {"critical_recall_ci": np.nanpercentile(d[:, 0], [2.5, 97.5]).round(3).tolist(),
                  "macro_f1_ci": np.nanpercentile(d[:, 1], [2.5, 97.5]).round(3).tolist()}
        if reference and k != reference:
            diff = d - np.array(draws[reference])
            out[k]["vs_reference"] = reference
            out[k]["critical_recall_diff_ci"] = np.nanpercentile(diff[:, 0], [2.5, 97.5]).round(3).tolist()
            out[k]["macro_f1_diff_ci"] = np.nanpercentile(diff[:, 1], [2.5, 97.5]).round(3).tolist()
    return out


def lead_time(frame: pd.DataFrame, pred_col: str, levels=("Critical",), horizon_h: int = 12) -> dict:
    """Hours of warning before each recorded deterioration event (test patients who deteriorate).

    For every patient with an event at hour E, find the first hour h in [E − ``horizon_h``, E] whose prediction is in
    ``levels``; the lead time is E − h. Patients never flagged in that window count as missed. ``frame`` needs
    ``patient_id``, ``hour``, ``deterioration_hour`` and the prediction column.
    """
    ev = frame[frame["deterioration_hour"] >= 0]
    leads, missed = [], 0
    for _, g in ev.groupby("patient_id", sort=False):
        e = int(g["deterioration_hour"].iloc[0])
        win = g[(g["hour"] >= e - horizon_h) & (g["hour"] <= e)]
        hit = win.loc[win[pred_col].isin(levels), "hour"]
        if len(hit):
            leads.append(e - int(hit.min()))
        else:
            missed += 1
    n = len(leads) + missed
    a = np.array(leads, dtype=float)
    return {"events": n, "flagged_by_event_hour": round(len(leads) / max(n, 1), 4),
            "flagged_at_least_1h_before": round(float((a >= 1).sum()) / max(n, 1), 4),
            "flagged_at_least_3h_before": round(float((a >= 3).sum()) / max(n, 1), 4),
            "median_lead_h": float(np.median(a)) if len(a) else None,
            "iqr_lead_h": np.percentile(a, [25, 75]).tolist() if len(a) else None, "missed": missed, "horizon_h": horizon_h}


def slice_metrics(frame: pd.DataFrame, by: str, y_true: str = "y_true", y_pred: str = "y_pred", min_n: int = 30) -> pd.DataFrame:
    """Critical recall / macro-F1 per subgroup (robustness and fairness slices)."""
    rows = []
    for key, g in frame.groupby(by, observed=True):
        if len(g) < min_n:
            continue
        m = metrics(g[y_true], g[y_pred])
        rows.append({by: key, "n": m["n"], "critical_n": m["per_class"]["Critical"]["support"],
                     "critical_recall": m["critical_recall"] if m["per_class"]["Critical"]["support"] else np.nan,
                     "macro_f1": m["macro_f1"], "accuracy": m["accuracy"]})
    return pd.DataFrame(rows)


# ── figures (sequential single-hue ramp; labels in text ink, never the series colour) ──
BLUE_RAMP = ["#f4f8fe", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
INK, INK2, GRID = "#191919", "#666666", "#e7e7e7"


def plot_confusion(cm, title: str, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    cm = np.asarray(cm)
    norm = cm / np.maximum(cm.sum(axis=1, keepdims=True), 1)
    cmap = LinearSegmentedColormap.from_list("sv_blue", BLUE_RAMP)
    fig, ax = plt.subplots(figsize=(4.6, 4.0), dpi=160)
    ax.imshow(norm, cmap=cmap, vmin=0, vmax=1)
    for i in range(3):
        for j in range(3):
            dark = norm[i, j] > 0.55
            ax.text(j, i, f"{norm[i, j]:.0%}\n{cm[i, j]:,}", ha="center", va="center", fontsize=9,
                    color="#ffffff" if dark else INK)
    ax.set_xticks(range(3), LABELS, fontsize=9, color=INK)
    ax.set_yticks(range(3), LABELS, fontsize=9, color=INK)
    ax.set_xlabel("Predicted", fontsize=9, color=INK2)
    ax.set_ylabel("True (row-normalised: recall on diagonal)", fontsize=9, color=INK2)
    ax.set_title(title, fontsize=10, color=INK, loc="left")
    for s in ax.spines.values():
        s.set_visible(False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_comparison(table: pd.DataFrame, path):
    """Two small-multiple bar panels (one scale each): macro-F1 and Critical recall per model."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(8.4, 0.55 * len(table) + 1.3), dpi=160, sharey=True)
    for ax, (col, title) in zip(axes, [("macro_f1", "Macro F1 (test)"), ("critical_recall", "Critical recall (test)")]):
        vals = table[col].to_numpy()
        ax.barh(range(len(table)), vals, color="#338ced", height=0.6)
        for i, v in enumerate(vals):
            inside = v >= 0.8
            ax.text(v - 0.02 if inside else v + 0.02, i, f"{v:.2f}", va="center", ha="right" if inside else "left",
                    fontsize=8.5, color="#ffffff" if inside else INK)
        ax.set_xlim(0, 1)
        ax.set_title(title, fontsize=10, color=INK, loc="left")
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=INK2, labelsize=8.5)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
    axes[0].set_yticks(range(len(table)), table["model"], fontsize=9, color=INK)
    axes[0].invert_yaxis()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_lead_time(leads: dict, path):
    """Share of deterioration events flagged ≥ k hours before they happen, per policy (one line each)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    inks = ["#338ced", "#e76624", "#00a888", "#6a4ce2"]
    fig, ax = plt.subplots(figsize=(5.8, 3.6), dpi=160)
    for i, (name, curve) in enumerate(leads.items()):
        ks = sorted(curve)
        ax.plot(ks, [curve[k] for k in ks], color=inks[i % 4], linewidth=2, marker="o", markersize=4, label=name)
    ax.set_xlabel("Hours before the recorded deterioration event", fontsize=9, color=INK2)
    ax.set_ylabel("Events already flagged Critical", fontsize=9, color=INK2)
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_title("Early warning lead time (test patients who deteriorate)", fontsize=10, color=INK, loc="left")
    ax.grid(color=GRID, linewidth=0.8)
    ax.tick_params(colors=INK2, labelsize=8.5)
    for s_ in ("top", "right"):
        ax.spines[s_].set_visible(False)
    ax.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_importance(imp: pd.DataFrame, path, top: int = 12):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    d = imp.head(top).iloc[::-1]
    fig, ax = plt.subplots(figsize=(6.2, 0.32 * len(d) + 1.0), dpi=160)
    ax.barh(d["feature"], d["importance_mean"], xerr=d["importance_std"], color="#338ced", height=0.6,
            error_kw={"ecolor": INK2, "elinewidth": 0.8})
    ax.set_title("Permutation importance (drop in validation macro-F1)", fontsize=10, color=INK, loc="left")
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=INK2, labelsize=8.5)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_pr_critical(y_true, p_crit, points: dict, path):
    """Precision–recall curve for the Critical class, with fixed rule operating points overlaid."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.metrics import precision_recall_curve

    prec, rec, _ = precision_recall_curve(np.asarray(y_true) == "Critical", p_crit)
    fig, ax = plt.subplots(figsize=(5.6, 4.2), dpi=160)
    ax.plot(rec, prec, color="#338ced", linewidth=2, label="Selected model, every threshold")
    markers = ["o", "s", "D", "^"]
    inks = [INK, "#e76624", "#00a888", "#6a4ce2"]
    for i, (name, (r, p)) in enumerate(points.items()):
        ax.scatter([r], [p], s=46, marker=markers[i % 4], color=inks[i % 4], zorder=3, edgecolor="#ffffff", linewidth=1.2, label=name)
    ax.set_xlim(0.5, 1.0)
    ax.set_ylim(0.3, 1.0)
    ax.set_xlabel("Critical recall", fontsize=9, color=INK2)
    ax.set_ylabel("Critical precision", fontsize=9, color=INK2)
    ax.set_title("Critical class — precision vs recall (test patients)", fontsize=10, color=INK, loc="left")
    ax.grid(color=GRID, linewidth=0.8)
    ax.tick_params(colors=INK2, labelsize=8.5)
    for s_ in ("top", "right"):
        ax.spines[s_].set_visible(False)
    ax.legend(fontsize=8, frameon=False, loc="lower left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
