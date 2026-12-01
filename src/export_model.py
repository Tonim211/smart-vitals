"""Portable export of the deployed model for the browser prototype and edge devices (R11).

The JSON holds everything needed to reproduce ``predict_proba`` without scikit-learn: the feature order, the classes,
the Critical threshold τ and either
  * ``hgb``     gradient-boosted trees — per class, a list of trees in compact pre-order form
                ``[feature, threshold, missing_goes_left, <left subtree>, <right subtree>]`` or ``[leaf_value]``, or
  * ``linear``  logistic regression — imputation medians, scaler mean/scale, coefficients and intercepts.

``predict_proba_json`` is the pure-Python reference evaluator; the dashboard has the JavaScript twin
(``modelProba`` in SmartVitalsDashboard.jsx) and ``tests/test_model_parity.py`` checks all three agree.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

EXPORTABLE = ("HistGradientBoosting", "Logistic Regression")
MAX_FLOAT = 1.7976931348623157e308


def _tree(nodes, i: int = 0):
    n = nodes[i]
    if n["is_leaf"]:
        return [round(float(n["value"]), 6)]
    # thresholds are exported exactly (shortest round-trip repr): split points are often actual data values, so any
    # rounding would flip readings that sit exactly on a threshold. A +inf threshold (all observed values left, only
    # missing values right) becomes the largest finite double: identical routing, and valid JSON.
    thr = float(n["num_threshold"])
    return [int(n["feature_idx"]), thr if math.isfinite(thr) else (MAX_FLOAT if thr > 0 else -MAX_FLOAT),
            int(n["missing_go_to_left"]), _tree(nodes, int(n["left"])), _tree(nodes, int(n["right"]))]


def export(model, family: str, features: list[str], tau: float, meta: dict) -> dict:
    classes = [str(c) for c in model.classes_]
    out = {"format": "smartvitals-model/1", "family": family, "features": list(features), "classes": classes,
           "tau": tau, **meta}
    if family == "HistGradientBoosting":
        if any(t.nodes["is_categorical"].any() for it in model._predictors for t in it):
            raise ValueError("categorical splits are not supported by the exporter")
        out["hgb"] = {
            "baseline": [round(float(b), 8) for b in np.asarray(model._baseline_prediction).ravel()],
            "trees": [[_tree(it[k].nodes) for it in model._predictors] for k in range(model.n_trees_per_iteration_)],
        }
    elif family == "Logistic Regression":
        imp, sc, lr = model.named_steps["impute"], model.named_steps["scale"], model.named_steps["model"]
        out["linear"] = {"median": imp.statistics_.tolist(), "mean": sc.mean_.tolist(), "scale": sc.scale_.tolist(),
                         "coef": lr.coef_.tolist(), "intercept": lr.intercept_.tolist()}
    else:
        raise ValueError(f"{family} cannot be exported (choose one of {EXPORTABLE})")
    return out


def save(doc: dict, *paths: Path) -> int:
    text = json.dumps(doc, separators=(",", ":"), allow_nan=False)      # strict JSON: browsers reject Infinity/NaN
    for p in paths:
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        Path(p).write_text(text)
    return len(text)


def _walk(t, x):
    while len(t) > 1:
        v = x[t[0]]
        t = (t[3] if t[2] else t[4]) if (v is None or (isinstance(v, float) and math.isnan(v))) else (t[3] if v <= t[1] else t[4])
    return t[0]


def predict_proba_json(doc: dict, X) -> np.ndarray:
    """Reference evaluator for the exported JSON (rows of feature values in ``doc['features']`` order)."""
    X = np.asarray(X, dtype=float)
    if "hgb" in doc:
        base = np.array(doc["hgb"]["baseline"])
        raw = np.tile(base, (len(X), 1))
        for k, trees in enumerate(doc["hgb"]["trees"]):
            raw[:, k] += [sum(_walk(t, x) for t in trees) for x in X]
    else:
        L = doc["linear"]
        Z = np.where(np.isnan(X), np.array(L["median"]), X)
        Z = (Z - np.array(L["mean"])) / np.array(L["scale"])
        raw = Z @ np.array(L["coef"]).T + np.array(L["intercept"])
        if raw.shape[1] == 1:
            raw = np.hstack([-raw, raw])
    raw = raw - raw.max(axis=1, keepdims=True)
    p = np.exp(raw)
    return p / p.sum(axis=1, keepdims=True)
