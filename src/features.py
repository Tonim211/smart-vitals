"""Model features — causal (only the current and earlier readings of the same patient), defined once for
training (hourly Kaggle data), the live API (minute-level IoT stream) and the browser/edge (JavaScript twin
in the dashboard). ``tests/test_model_parity.py`` checks the three agree.

Feature set (20):
  current vitals      hr_bpm, spo2_pct, resp_bpm, sbp_mmhg, dbp_mmhg, temp_c, on_oxygen
  derived             pulse_pressure, map_mmhg, shock_index (HR / SBP)
  1-hour trend        <v>_d1h = current − value 1 h earlier   (v = HR, SpO2, RR, SBP, temperature)
  3-hour trend        <v>_d3h = current − value 3 h earlier   — slow deterioration is what the outcome label rewards

"Current" is a single point measurement in both places: the charted hourly value in the training data, and the
latest cleaned reading in the live minute-level stream — so a sudden deterioration is scored on the first reading
that shows it. The earlier values used for trends are 5-minute means ending 60 and 180 minutes before the reading
(valid values only), which keeps one noisy minute from distorting a trend. A missing vital stays missing (NaN —
the model was trained with simulated dropouts), and a trend is missing until 1 h / 3 h of history exists, exactly
as in the first hours of each training admission.

Never used as features: identifiers, timestamps, transport metadata, demographics (age, sex, admission type and
comorbidities are kept for fairness reporting only), and NEWS2 itself (it is the baseline the model is compared to).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.schema import VITAL_COLS

TREND_VITALS = ["hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "temp_c"]
LAGS_H = (1, 3)
STREAM_WINDOW_MIN = 5
CURRENT_FEATURES = [*VITAL_COLS, "on_oxygen", "pulse_pressure", "map_mmhg", "shock_index"]
TREND_FEATURES = [f"{v}_d{h}h" for h in LAGS_H for v in TREND_VITALS]
FEATURES = CURRENT_FEATURES + TREND_FEATURES


def compose(current: pd.DataFrame, lags: dict[int, pd.DataFrame], on_oxygen) -> pd.DataFrame:
    """Feature matrix from current vitals, lagged vitals ({hours: frame}) and the oxygen flag (shared by all paths)."""
    X = pd.DataFrame(index=current.index)
    for c in VITAL_COLS:
        X[c] = current[c].astype(float)
    X["on_oxygen"] = np.asarray(on_oxygen, dtype=float)
    X["pulse_pressure"] = X["sbp_mmhg"] - X["dbp_mmhg"]
    X["map_mmhg"] = (X["sbp_mmhg"] + 2 * X["dbp_mmhg"]) / 3
    X["shock_index"] = X["hr_bpm"] / X["sbp_mmhg"]
    for h in LAGS_H:
        for v in TREND_VITALS:
            X[f"{v}_d{h}h"] = X[v] - lags[h][v].to_numpy(dtype=float)
    return X[FEATURES]


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Training path: hourly rows (``patient_id``, ``hour``) → features; lags join the same patient's earlier hours."""
    key = df[["patient_id", "hour"]]
    lags = {}
    for h in LAGS_H:
        earlier = df[["patient_id", "hour", *TREND_VITALS]].assign(hour=df["hour"] + h)
        lags[h] = key.merge(earlier, on=["patient_id", "hour"], how="left")[TREND_VITALS].set_index(df.index)
    return compose(df[VITAL_COLS], lags, df["on_oxygen"])


def window_means(ts: np.ndarray, values: np.ndarray, end: np.datetime64, minutes: int = STREAM_WINDOW_MIN) -> np.ndarray:
    """Mean of each column over readings with end − ``minutes`` < ts ≤ end (NaN where nothing valid)."""
    sel = (ts > end - np.timedelta64(minutes, "m")) & (ts <= end)
    if not sel.any():
        return np.full(values.shape[1], np.nan)
    block = values[sel]
    n = (~np.isnan(block)).sum(axis=0)
    with np.errstate(invalid="ignore"):
        return np.where(n > 0, np.nansum(block, axis=0) / np.maximum(n, 1), np.nan)


def stream_features(buf: pd.DataFrame, row: int) -> pd.DataFrame:
    """Live path: features for buffer row ``row`` from a minute-level, cleaned, time-sorted single-patient buffer."""
    ts = buf["timestamp"].to_numpy(dtype="datetime64[ns]")
    vals = buf[VITAL_COLS].to_numpy(dtype=float)
    end = ts[row]
    cur = vals[row]                                   # the reading itself (point measurement, as in training)
    lags = {h: window_means(ts, vals, end - np.timedelta64(60 * h, "m")) for h in LAGS_H}
    idx = pd.Index([row])
    current = pd.DataFrame([cur], columns=VITAL_COLS, index=idx)
    lagged = {h: pd.DataFrame([v], columns=VITAL_COLS, index=idx) for h, v in lags.items()}
    return compose(current, lagged, [bool(buf["on_oxygen"].iloc[row])])
