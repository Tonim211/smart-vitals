"""Real-time ingestion pipeline: the streaming twin of ``src/cleaning.py`` + ``src/features.py``.

Per patient we keep a small in-memory state (recent message IDs, the latest sensor time, frozen-run
counters and a ~3.5-hour buffer of cleaned readings — enough for the model's 3-hour trend features). Every packet goes through the *same* rules,
in the *same* order, as the batch cleaner the model was trained on — ``tests/test_phase3_stream.py``
asserts the two produce identical values and flags (no training/serving skew).
"""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.cleaning import FROZEN_CHANNELS
from src.evaluate import predict_with_threshold
from src.features import STREAM_WINDOW_MIN, TREND_VITALS, stream_features, window_means
from src.labelling import UNAMBIGUOUS_CRITICAL_NEWS2, label_from_news2, news2
from src.schema import FROZEN_RUN, GLUCOSE_COL, LABELS, PLAUSIBLE, VITAL_COLS

log = logging.getLogger("smartvitals.stream")
BUFFER_MINUTES = 200          # 3 h trend + 5-min window + margin
SEEN_IDS = 4000
ALL_VITALS = VITAL_COLS + [GLUCOSE_COL]
SHORT = {"hr_bpm": "hr", "spo2_pct": "spo2", "resp_bpm": "rr", "sbp_mmhg": "sbp", "dbp_mmhg": "dbp", "temp_c": "temp", GLUCOSE_COL: "glu"}
# clinically "normal" reference used for counterfactual attribution (all score 0 in NEWS2)
NORMAL_REF = {"hr_bpm": 75.0, "spo2_pct": 97.0, "resp_bpm": 16.0, "sbp_mmhg": 120.0, "dbp_mmhg": 78.0, "temp_c": 37.0}
ATTR_GROUPS = {"hr": ["hr_bpm"], "spo2": ["spo2_pct"], "rr": ["resp_bpm"], "sbp": ["sbp_mmhg", "dbp_mmhg"],
               "temp": ["temp_c"], "o2": ["on_oxygen"]}


def to_utc_naive(ts) -> datetime:
    """Accept ISO-8601 strings, epoch ms/s or datetimes; store as naive UTC."""
    if isinstance(ts, (int, float)):
        ts = datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts, tz=timezone.utc)
    elif isinstance(ts, str):
        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts


@dataclass
class Cleaned:
    duplicate: bool = False
    values: dict = field(default_factory=dict)
    late: bool = False
    rejected: list = field(default_factory=list)
    frozen: list = field(default_factory=list)
    missing: list = field(default_factory=list)


class PatientStream:
    """Stateful R9 cleaner + recent-history buffer for one patient."""

    def __init__(self, patient_id: str, diabetic: bool = False):
        self.patient_id = patient_id
        self.diabetic = diabetic
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.max_ts: datetime | None = None
        self.runs: dict[str, tuple[float, int]] = {}
        self.buffer: list[dict] = []           # cleaned rows sorted by ts

    def clean(self, pkt: dict) -> Cleaned:
        out = Cleaned()
        # 1 · duplicates (idempotent ingestion)
        if pkt["msg_id"] in self.seen:
            out.duplicate = True
            return out
        self.seen[pkt["msg_id"]] = None
        if len(self.seen) > SEEN_IDS:
            self.seen.popitem(last=False)
        # 2 · physiological plausibility
        v = {}
        for c in ALL_VITALS:
            x = pkt.get(c)
            v[c] = float(x) if isinstance(x, (int, float)) and np.isfinite(x) else None
        for c, (lo, hi) in PLAUSIBLE.items():
            if v.get(c) is not None and not (lo <= v[c] <= hi):
                out.rejected.append({"key": c, "value": v[c]})
                v[c] = None
        if v["sbp_mmhg"] is not None and v["dbp_mmhg"] is not None and v["dbp_mmhg"] >= v["sbp_mmhg"]:
            out.rejected.append({"key": "dbp_mmhg", "value": v["dbp_mmhg"]})
            v["dbp_mmhg"] = None
        # 3 · late / out-of-order
        ts = pkt["ts"]
        out.late = self.max_ts is not None and ts < self.max_ts
        self.max_ts = ts if self.max_ts is None else max(self.max_ts, ts)
        # 4 · frozen sensor (in-order packets only; SpO2 at the 100 % ceiling is exempt)
        if not out.late:
            for c in FROZEN_CHANNELS:
                x = v[c]
                if x is None:
                    self.runs.pop(c, None)
                    continue
                prev = self.runs.get(c)
                n = prev[1] + 1 if prev and prev[0] == x else 1
                self.runs[c] = (x, n)
                if n >= FROZEN_RUN and not (c == "spo2_pct" and x >= 100):
                    out.frozen.append(c)
                    v[c] = None
        # 5 · missing (expected channels that are absent after the steps above)
        expected = VITAL_COLS + ([GLUCOSE_COL] if self.diabetic else [])
        out.missing = [c for c in expected if v[c] is None and c not in {r["key"] for r in out.rejected} and c not in out.frozen]
        out.values = v
        return out

    def add(self, row: dict) -> int:
        """Insert a cleaned row in sensor-time order; trim the buffer; return the row's index."""
        i = len(self.buffer)
        while i > 0 and self.buffer[i - 1]["timestamp"] > row["timestamp"]:
            i -= 1
        self.buffer.insert(i, row)
        cutoff = self.buffer[-1]["timestamp"] - timedelta(minutes=BUFFER_MINUTES)
        drop = 0
        while drop < i and self.buffer[drop]["timestamp"] < cutoff:      # never trims the row just inserted
            drop += 1
        if drop:
            del self.buffer[:drop]
            i -= drop
        return i

    def frame(self) -> pd.DataFrame:
        df = pd.DataFrame(self.buffer)
        df["patient_id"] = self.patient_id
        return df


def smoothed_news2(buf: pd.DataFrame, row: int) -> pd.DataFrame:
    """NEWS2 on the 5-minute mean vitals ending at ``row`` — the transparent rule shown next to the model's verdict."""
    ts = buf["timestamp"].to_numpy(dtype="datetime64[ns]")
    m = window_means(ts, buf[TREND_VITALS].to_numpy(dtype=float), ts[row], STREAM_WINDOW_MIN)
    one = pd.DataFrame([dict(zip(TREND_VITALS, m))])
    one["on_oxygen"], one["avpu"] = bool(buf["on_oxygen"].iloc[row]), buf["avpu"].iloc[row]
    return news2(one)


class ModelBundle:
    """Loads the trained model and applies the deployment policy recorded in model_metadata.json."""

    def __init__(self, model_dir: Path):
        self.meta = json.loads((model_dir / "model_metadata.json").read_text())
        self.model = joblib.load(model_dir / self.meta["model_file"])
        self.classes = list(self.model.classes_)
        self.tau = self.meta["critical_threshold_tau"]
        self.features = self.meta["feature_columns"]
        pol = self.meta["deployment_policy"]
        self.use_override, self.use_floor = pol.get("use_override", False), pol.get("use_rule_floor", False)
        self.version = f"{self.meta['selected_model']} τ={self.tau} · {self.meta['created_utc'][:10]}"
        log.info("Loaded model %s with %d features (policy: %s)", self.version, len(self.features), pol["name"])

    def _proba(self, X: pd.DataFrame) -> np.ndarray:
        return self.model.predict_proba(X[self.features])

    def classify(self, df: pd.DataFrame, row: int, explain: bool) -> dict:
        X = stream_features(df, row)
        proba = self._proba(X)
        model_label = predict_with_threshold(proba, self.classes, self.tau)[0]
        rule = label_from_news2(smoothed_news2(df, row)).iloc[0]
        final = model_label
        if self.use_floor and LABELS.index(rule) > LABELS.index(final):
            final = rule
        single = news2(df.iloc[[row]])["news2"].iloc[0]
        override = bool(self.use_override and single >= UNAMBIGUOUS_CRITICAL_NEWS2)
        if override:
            final = "Critical"
        out = {"model": model_label, "rule": rule, "final": final, "override": override,
               "p": {c: round(float(p), 4) for c, p in zip(self.classes, proba[0])}}
        out["p_critical"] = out["p"].get("Critical")
        if explain and final != "Normal":
            out["attribution"] = self._attribute(df, row, final, proba[0])
        return out

    def _attribute(self, df: pd.DataFrame, row: int, final: str, base_p) -> dict:
        """Counterfactual occlusion: how far P(≥ final severity) falls if one vital had been normal for the last 3 hours.

        Setting the vital to a normal reference over the whole feature window removes both its current level and its
        trends. All counterfactuals are scored in a single predict call.
        """
        target = [c for c in self.classes if LABELS.index(c) >= LABELS.index(final)]
        idx = [self.classes.index(c) for c in target]
        base = float(np.sum(base_p[idx]))
        rows, names = [], []
        for name, cols in ATTR_GROUPS.items():
            c = df.copy()
            if cols == ["on_oxygen"]:
                if not bool(c["on_oxygen"].iloc[row]):
                    continue
                c["on_oxygen"] = False
            else:
                for col in cols:
                    c.loc[c[col].notna(), col] = NORMAL_REF[col]
            rows.append(stream_features(c, row))
            names.append(name)
        if not rows:
            return {"method": "counterfactual occlusion", "target": f"P(≥{final})", "base": round(base, 4), "by_vital": {}}
        p = self._proba(pd.concat(rows, ignore_index=True))[:, idx].sum(axis=1)
        by_vital = {nm: round(max(0.0, base - float(pk)), 4) for nm, pk in zip(names, p)}
        return {"method": "counterfactual occlusion", "target": f"P(≥{final})", "base": round(base, 4),
                "by_vital": dict(sorted(by_vital.items(), key=lambda kv: -kv[1]))}
