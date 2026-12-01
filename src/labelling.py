"""Ground-truth labels (R3) and NEWS2 scoring (Royal College of Physicians, 2017).

Ground truth — outcome-based, from the Kaggle dataset
-----------------------------------------------------
Each hourly reading is labelled from the dataset's *recorded* deterioration event (``deterioration_hour``),
not from the vitals themselves, so the model learns to anticipate an outcome rather than re-learn a score:

* **Critical** — deterioration happens within the next ``CRITICAL_HORIZON_H`` (6) hours, or has already happened
  (the patient is in a deteriorated state): page a clinician now.
* **Warning**  — deterioration happens in 6–12 hours (the rest of the dataset's own "next 12 h" window): early warning.
* **Normal**   — no deterioration within 12 hours (including patients who never deteriorate).

The horizons were fixed from the clinical use case before any model was trained (see ADR-001).

NEWS2 — comparison baseline and edge fallback rule
--------------------------------------------------
* SpO2 is scored on Scale 1 only (no hypercapnic Scale 2 patients are modelled).
* A missing parameter is NOT scored as 0. The aggregate becomes a lower bound and the row is
  flagged ``news2_partial``. NEWS2 is monotonic, so a partial total that already reaches a
  threshold is still a valid Warning/Critical — gaps can never make a patient look safer.
* The Kaggle dataset has no consciousness (AVPU) column, so Alert is assumed there (documented in DATA_CARD.md).
* NEWS2 rule: Critical — aggregate ≥ 7; Warning — 5–6 or any single parameter scoring 3; Normal otherwise.
  It is the clinical baseline the model is compared with, and the rule the ward gateway runs when the cloud is down.

Unambiguous-reading override
----------------------------
A single reading whose NEWS2 lower bound is ≥ ``UNAMBIGUOUS_CRITICAL_NEWS2`` (9 = the Critical cut-off + 2) is treated as
Critical by the edge fallback. Whether the cloud policy also uses it is decided on validation data in ``src/train.py``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.schema import CRITICAL_HORIZON_H, WARNING_HORIZON_H

UNAMBIGUOUS_CRITICAL_NEWS2 = 9


def _band(values: pd.Series, conditions, scores) -> pd.Series:
    """Vectorised banding that keeps NaN as NaN (missing ≠ normal)."""
    v = pd.to_numeric(values, errors="coerce")
    out = np.select([c(v) for c in conditions], scores, default=np.nan)
    out = pd.Series(out, index=v.index, dtype="float64")
    out[v.isna()] = np.nan
    return out


def score_rr(v):
    return _band(v, [lambda x: x <= 8, lambda x: x <= 11, lambda x: x <= 20, lambda x: x <= 24, lambda x: x > 24], [3, 1, 0, 2, 3])


def score_spo2(v):
    return _band(v, [lambda x: x <= 91, lambda x: x <= 93, lambda x: x <= 95, lambda x: x > 95], [3, 2, 1, 0])


def score_sbp(v):
    return _band(v, [lambda x: x <= 90, lambda x: x <= 100, lambda x: x <= 110, lambda x: x <= 219, lambda x: x > 219], [3, 2, 1, 0, 3])


def score_hr(v):
    return _band(v, [lambda x: x <= 40, lambda x: x <= 50, lambda x: x <= 90, lambda x: x <= 110, lambda x: x <= 130, lambda x: x > 130], [3, 1, 0, 1, 2, 3])


def score_temp(v):
    return _band(v, [lambda x: x <= 35.0, lambda x: x <= 36.0, lambda x: x <= 38.0, lambda x: x <= 39.0, lambda x: x > 39.0], [3, 1, 0, 1, 2])


def news2(df: pd.DataFrame, prefix: str = "") -> pd.DataFrame:
    """Score NEWS2 from standard-schema columns (values rounded as a nurse would chart them).

    ``prefix`` lets the simulator score its hidden ``true_*`` columns with the same code.
    Returns sub-scores, ``news2`` (aggregate / lower bound), ``news2_any3`` and ``news2_partial``.
    """
    col = lambda c: df[f"{prefix}{c}"]
    sub = pd.DataFrame({
        "s_rr": score_rr(col("resp_bpm").round()),
        "s_spo2": score_spo2(col("spo2_pct").round()),
        "s_o2": np.where(df["on_oxygen"].astype(bool), 2.0, 0.0),
        "s_sbp": score_sbp(col("sbp_mmhg").round()),
        "s_hr": score_hr(col("hr_bpm").round()),
        "s_avpu": np.where(df["avpu"].fillna("A").eq("A"), 0.0, 3.0),
        "s_temp": score_temp(col("temp_c").round(1)),
    }, index=df.index)
    sub["news2"] = sub.sum(axis=1, skipna=True)
    sub["news2_any3"] = (sub[[c for c in sub.columns if c.startswith("s_")]] == 3).any(axis=1)
    sub["news2_partial"] = sub[[c for c in sub.columns if c.startswith("s_")]].isna().any(axis=1)
    return sub


def label_from_news2(scores: pd.DataFrame) -> pd.Series:
    """Apply the Normal / Warning / Critical rule to the output of :func:`news2`."""
    total, any3 = scores["news2"], scores["news2_any3"]
    return pd.Series(
        np.select([total >= 7, (total >= 5) | any3], ["Critical", "Warning"], default="Normal"),
        index=scores.index, name="label",
    )


def label_from_outcome(hour: pd.Series, deterioration_hour: pd.Series) -> pd.Series:
    """Normal / Warning / Critical from hours until the recorded deterioration event (``-1`` = never deteriorates)."""
    det = pd.to_numeric(deterioration_hour, errors="coerce")
    to_event = np.where(det >= 0, det - pd.to_numeric(hour, errors="coerce"), np.inf)
    return pd.Series(np.select([to_event <= CRITICAL_HORIZON_H, to_event <= WARNING_HORIZON_H], ["Critical", "Warning"], "Normal"),
                     index=hour.index, name="label")
