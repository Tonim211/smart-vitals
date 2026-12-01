"""R9 data-resilience pipeline — the batch twin of the real-time engine.

Order (identical to the dashboard engine and, in Phase 3, the FastAPI ingestion service):

1. **Duplicates** — drop re-sent messages by ``msg_id`` (idempotent ingestion).
2. **Impossible values** — values outside physiological bounds become NaN (never scored).
3. **Late / out-of-order packets** — flagged against arrival order, then re-ordered by sensor time.
4. **Frozen sensors** — the 6th+ identical full-precision value in a run becomes NaN. This is
   causal: in real time you can only know a sensor is stuck once the run has happened.
5. **Missing values** — kept as NaN (never zero-filled); scoring treats them as unknown.

The function never drops a reading for having gaps: a patient with a dropped SpO2 probe must
still be classified on the vitals that did arrive.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.schema import FROZEN_RUN, GLUCOSE_COL, PLAUSIBLE, VITAL_COLS

FROZEN_CHANNELS = ["hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "temp_c"]


def clean(df: pd.DataFrame, detect_frozen: bool = True) -> tuple[pd.DataFrame, dict]:
    """Return (cleaned frame sorted by patient & sensor time, quality report).

    ``detect_frozen=False`` skips step 4. That rule targets minute-level device streams; in hourly charted data a
    value can legitimately repeat (e.g. a simulator's clamp at a physiological limit) and must not be blanked.
    """
    report = {"rows_in": int(len(df))}
    df = df.copy()

    # 1 · duplicates
    dup = df.duplicated("msg_id", keep="first")
    report["duplicates_dropped"] = int(dup.sum())
    df = df.loc[~dup].copy()

    # 2 · physiological plausibility
    df["flag_impossible"] = False
    rejected = {}
    for col, (lo, hi) in PLAUSIBLE.items():
        if col not in df:
            continue
        bad = df[col].notna() & ((df[col] < lo) | (df[col] > hi))
        rejected[col] = int(bad.sum())
        df.loc[bad, col] = np.nan
        df.loc[bad, "flag_impossible"] = True
    bad_bp = df["sbp_mmhg"].notna() & df["dbp_mmhg"].notna() & (df["dbp_mmhg"] >= df["sbp_mmhg"])
    df.loc[bad_bp, "dbp_mmhg"] = np.nan
    df.loc[bad_bp, "flag_impossible"] = True
    report["impossible_values_rejected"] = {k: v for k, v in rejected.items() if v} | ({"dbp>=sbp": int(bad_bp.sum())} if bad_bp.any() else {})

    # 3 · late packets: sensor time earlier than something this patient already sent
    df = df.sort_values(["received_at"], kind="stable")
    seen_max = df.groupby("patient_id")["timestamp"].cummax()
    prev_max = seen_max.groupby(df["patient_id"]).shift()
    df["flag_late"] = (df["timestamp"] < prev_max).fillna(False).astype(bool)
    report["late_packets_reordered"] = int(df["flag_late"].sum())

    # 4 · frozen sensors — run-length over in-order packets in ARRIVAL order, exactly as the live stream sees
    #     them (late packets neither extend nor break a run). Identical semantics to app/stream.py, so the
    #     model is trained on the same cleaning it gets in production (no training/serving skew).
    df["flag_frozen"] = False
    frozen_counts = {}
    ok = ~df["flag_late"]
    for col in (FROZEN_CHANNELS if detect_frozen else []):
        v = df.loc[ok, col]
        pid = df.loc[ok, "patient_id"]
        new_run = (v != v.groupby(pid).shift()) | v.isna()
        run_id = new_run.groupby(pid).cumsum()
        pos = v.groupby([pid, run_id]).cumcount() + 1
        stuck = v.notna() & (pos >= FROZEN_RUN)
        if col == "spo2_pct":
            stuck &= v < 100          # oximeters legitimately read 100 % for long periods — a ceiling, not a fault
        idx = stuck[stuck].index
        frozen_counts[col] = int(len(idx))
        df.loc[idx, col] = np.nan
        df.loc[idx, "flag_frozen"] = True
    report["frozen_values_excluded"] = {k: v for k, v in frozen_counts.items() if v}
    report["frozen_rule_applied"] = detect_frozen
    df = df.sort_values(["patient_id", "timestamp", "received_at"], kind="stable").reset_index(drop=True)

    # 5 · missing values (after the steps above turned faults into NaN)
    df["n_missing_vitals"] = df[VITAL_COLS].isna().sum(axis=1)
    df["flag_missing"] = df["n_missing_vitals"] > 0
    report["readings_with_missing_vitals"] = int(df["flag_missing"].sum())
    df["flag_any_fault"] = df[["flag_impossible", "flag_late", "flag_frozen", "flag_missing"]].any(axis=1)
    if GLUCOSE_COL not in df:
        df[GLUCOSE_COL] = np.nan
    report["rows_out"] = int(len(df))
    return df, report
