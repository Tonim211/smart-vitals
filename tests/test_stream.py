"""Phase 3 — R9 data resilience in the live pipeline, plus streaming/batch parity (no training/serving skew)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.stream import PatientStream, to_utc_naive
from simulator import generate_cohort
from src.cleaning import clean
from src.schema import VITAL_COLS
from tests.conftest import CRITICAL, NORMAL, packet


def _alerts(api):
    return api.get("/api/alerts").json()


def test_r09_duplicate_is_idempotent(api):
    p = packet("P-001", 0, NORMAL)
    assert api.send(p).json()["status"] == "accepted"
    assert api.send(p).json()["status"] == "duplicate"
    assert len(api.get("/api/patients/P-001/readings").json()) == 1


def test_r09_impossible_values_are_rejected_without_alert(api):
    api.stream("P-001", 8, NORMAL)
    bad = packet("P-001", 8, {**NORMAL, "hr_bpm": 450.0, "temp_c": 99.0})
    assert api.send(bad).json()["class"] == "Normal"
    last = api.get("/api/patients/P-001/readings").json()[-1]
    assert last["hr"] is None and last["temp"] is None
    assert {r["key"] for r in last["flags"]["rejected"]} == {"hr", "temp"}
    assert _alerts(api) == []


def test_r09_dropout_gives_partial_score_and_no_false_alert(api):
    api.stream("P-001", 8, NORMAL)
    api.stream("P-001", 3, {**NORMAL, "spo2_pct": None}, start=8)
    last = api.get("/api/patients/P-001/readings").json()[-1]
    assert last["spo2"] is None and last["news2Partial"] and "spo2" in last["flags"]["missing"]
    assert _alerts(api) == []


def test_r09_genuine_critical_during_dropout_still_alerts(api):
    api.stream("P-003", 8, NORMAL)
    api.stream("P-003", 2, {**CRITICAL, "spo2_pct": None}, start=8)   # probe off while deteriorating
    assert any(a["severity"] == "critical" for a in _alerts(api))


def test_r09_frozen_sensor_flagged_after_six_identical_values(api):
    api.stream("P-001", 5, NORMAL)
    frozen = {**NORMAL, "hr_bpm": 74.3}
    for m in range(5, 13):
        p = packet("P-001", m, NORMAL)
        p["hr_bpm"] = frozen["hr_bpm"]
        api.send(p)
    rows = api.get("/api/patients/P-001/readings").json()
    assert [r["hr"] is None for r in rows[5:13]] == [False] * 5 + [True] * 3
    assert "hr" in rows[-1]["flags"]["frozen"] and _alerts(api) == []


def test_r09_late_packet_reordered_and_stale_ones_never_page(api):
    api.stream("P-003", 40, NORMAL)
    stale = packet("P-003", 10, CRITICAL)                            # 30 min old: stored, must not page
    stale["msgId"] = "stale-critical"
    res = api.send(stale).json()
    assert res["late"] and res["class"] in ("Warning", "Critical")
    assert _alerts(api) == []
    recent = packet("P-003", 37, CRITICAL)                           # 3 min old: still clinically relevant
    recent["msgId"] = "recent-critical"
    api.send(recent)
    alerts = _alerts(api)
    assert alerts and alerts[0]["late"] is True


def test_streaming_cleaner_matches_batch_cleaner_exactly():
    """The model is trained on src/cleaning.py; production uses app/stream.py. Same input → same output."""
    raw = generate_cohort(n_patients=12, minutes=150, seed=11)          # includes every R9 fault type
    batch, _ = clean(raw)
    streams, rows = {}, []
    for rec in raw.to_dict("records"):                                  # arrival order
        pid = rec["patient_id"]
        s = streams.setdefault(pid, PatientStream(pid, bool(rec["diabetic"])))
        pkt = {**{c: (None if pd.isna(rec[c]) else rec[c]) for c in VITAL_COLS + ["glucose_mmol_l"]},
               "msg_id": rec["msg_id"], "ts": to_utc_naive(rec["timestamp"].to_pydatetime())}
        c = s.clean(pkt)
        if not c.duplicate:
            rows.append({"msg_id": rec["msg_id"], "late": c.late, "frozen": bool(c.frozen), **c.values})
    live = pd.DataFrame(rows).set_index("msg_id").loc[batch["msg_id"]]
    assert len(live) == len(batch)
    for col in VITAL_COLS:
        a, b = live[col].to_numpy(dtype=float), batch[col].to_numpy(dtype=float)
        assert np.array_equal(np.isnan(a), np.isnan(b)), f"NaN mask differs for {col}"
        assert np.allclose(a[~np.isnan(a)], b[~np.isnan(b)]), f"values differ for {col}"
    assert (live["late"].to_numpy() == batch["flag_late"].to_numpy()).all()
    assert (live["frozen"].to_numpy() == batch["flag_frozen"].to_numpy()).all()
