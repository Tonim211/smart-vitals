"""The same trained model must give the same answer everywhere it runs (no training/serving skew):

  training features (hourly)  ==  live API features (minute stream, 5-min windows)
  scikit-learn predict_proba  ==  portable JSON (pure Python)  ==  dashboard model.js (Node)
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import export_model
from src.features import FEATURES, build_features, stream_features
from src.schema import VITAL_COLS

ROOT = Path(__file__).resolve().parents[1]
MODEL_JSON = ROOT / "models" / "smartvitals_model.json"
needs_model = pytest.mark.skipif(not MODEL_JSON.exists(), reason="run python -m src.train first")


def _hourly(n_hours=8, seed=3):
    rng = np.random.default_rng(seed)
    h = np.arange(n_hours)
    return pd.DataFrame({"patient_id": "KAG-00001", "hour": h, "timestamp": pd.Timestamp("2026-01-01") + pd.to_timedelta(h, unit="h"),
                         "hr_bpm": 80 + 3 * h + rng.normal(0, 1, n_hours), "spo2_pct": 97 - 0.5 * h, "resp_bpm": 16 + 0.8 * h,
                         "sbp_mmhg": 125 - 2 * h, "dbp_mmhg": 78 - h, "temp_c": 37 + 0.05 * h, "on_oxygen": h > 5})


def _minute_buffer_from_hourly(hourly: pd.DataFrame) -> pd.DataFrame:
    """Minute readings whose 5-minute windows reproduce each hourly value exactly (constant over the window)."""
    rows = []
    for _, r in hourly.iterrows():
        for m in range(-4, 1):
            rows.append({"timestamp": r["timestamp"] + pd.Timedelta(minutes=m), **{c: r[c] for c in VITAL_COLS},
                         "on_oxygen": r["on_oxygen"], "avpu": "A"})
    return pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)


def test_stream_features_match_training_features():
    hourly = _hourly()
    X_train = build_features(hourly)
    buf = _minute_buffer_from_hourly(hourly)
    for h in range(len(hourly)):
        row = int(np.flatnonzero(buf["timestamp"] == hourly["timestamp"].iloc[h])[0])
        got = stream_features(buf, row).iloc[0]
        np.testing.assert_allclose(got.to_numpy(dtype=float), X_train.iloc[h].to_numpy(dtype=float), rtol=1e-12, equal_nan=True)


def _minute_stream(n=260, seed=11):
    """Continuous one-reading-per-minute buffer drifting towards deterioration after minute 120."""
    rng = np.random.default_rng(seed)
    ts = pd.Timestamp("2026-11-30 08:00") + pd.to_timedelta(np.arange(n), unit="min")
    drift = np.clip((np.arange(n) - 120) / 120, 0, 1)
    return pd.DataFrame({"timestamp": ts, "hr_bpm": 82 + 40 * drift + rng.normal(0, 2, n), "spo2_pct": 97 - 9 * drift + rng.normal(0, .5, n),
                         "resp_bpm": 16 + 12 * drift + rng.normal(0, 1, n), "sbp_mmhg": 124 - 35 * drift + rng.normal(0, 3, n),
                         "dbp_mmhg": 76 - 18 * drift + rng.normal(0, 2, n), "temp_c": 37 + 1.4 * drift + rng.normal(0, .05, n),
                         "on_oxygen": False, "avpu": "A"})


def test_stream_features_skip_missing_and_future_readings():
    buf = _minute_stream()
    i = 230                                                # a reading with later readings after it
    base = stream_features(buf, i)
    later = buf.copy()
    later.loc[i + 1:, "hr_bpm"] = 300.0                    # the future must not leak into the features
    pd.testing.assert_frame_equal(base, stream_features(later, i))
    gap = buf.copy()
    gap.loc[i, "spo2_pct"] = np.nan                        # dropout now: missing stays missing (never zero, never stale)
    gap.loc[i - 64:i - 60, "hr_bpm"] = np.nan              # a whole 5-min gap an hour ago: no 1-hour HR trend
    f = stream_features(gap, i).iloc[0]
    assert np.isnan(f["spo2_pct"]) and np.isnan(f["spo2_pct_d1h"]) and np.isnan(f["hr_bpm_d1h"])
    assert np.isfinite(f["hr_bpm"]) and np.isfinite(f["hr_bpm_d3h"]) and np.isfinite(f["resp_bpm_d1h"])
    gap.loc[i - 62, "hr_bpm"] = 90.0                       # one valid reading in that window is enough
    assert np.isfinite(stream_features(gap, i)["hr_bpm_d1h"].iloc[0])


@needs_model
def test_json_export_matches_scikit_learn(sample_dataset):
    import joblib

    from src.data_loader import load_dataset

    meta = json.loads((ROOT / "models" / "model_metadata.json").read_text())
    model = joblib.load(ROOT / "models" / meta["model_file"])
    doc = json.loads(MODEL_JSON.read_text())
    df, _ = load_dataset(sample_dataset)
    X = build_features(df)[FEATURES]
    X.iloc[::7, 1] = np.nan                                # include missing values
    np.testing.assert_allclose(export_model.predict_proba_json(doc, X.to_numpy()), model.predict_proba(X), atol=1e-4)
    assert doc["features"] == FEATURES and doc["tau"] == meta["critical_threshold_tau"]


def test_dashboard_imports_the_single_exported_model():
    """No copies to drift out of sync: the dashboard imports models/smartvitals_model.json directly."""
    src = (ROOT / "dashboard" / "src" / "SmartVitalsDashboard.jsx").read_text()
    assert "from '../../models/smartvitals_model.json'" in src
    assert not (ROOT / "dashboard" / "src" / "smartvitals_model.json").exists(), "no copy of the model inside the dashboard"


@needs_model
@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_javascript_model_matches_python(tmp_path):
    """dashboard/src/model.js (what runs in the browser) == Python features + JSON evaluator."""
    doc = json.loads(MODEL_JSON.read_text())
    buf = _minute_stream()
    n = len(buf)
    buf.loc[200:203, "spo2_pct"] = np.nan                  # a dropout
    buf.loc[95:99, "hr_bpm"] = np.nan                      # a full gap one hour before row 160
    rows = list(range(0, n, 13)) + [160, 201, n - 1]
    py_X = pd.concat([stream_features(buf, r) for r in rows])[FEATURES].to_numpy()
    py_p = export_model.predict_proba_json(doc, py_X)
    hist = [{"ts": int(t.value // 1_000_000), "v": {k: (None if pd.isna(r[c]) else float(r[c])) for k, c in
             zip(["hr", "spo2", "rr", "sbp", "dbp", "temp"], VITAL_COLS)}} for t, (_, r) in zip(buf["timestamp"], buf.iterrows())]
    (tmp_path / "in.json").write_text(json.dumps({"hist": hist, "rows": rows}))
    script = f"""
import {{ readFileSync }} from 'node:fs';
import {{ featureVector, modelProba }} from '{(ROOT / "dashboard" / "src" / "model.js").as_uri()}';
const doc = JSON.parse(readFileSync('{MODEL_JSON.as_posix()}', 'utf8'));
const {{ hist, rows }} = JSON.parse(readFileSync('{(tmp_path / "in.json").as_posix()}', 'utf8'));
const out = rows.map((i) => {{ const x = featureVector(doc, hist, i, false); return {{ x: x.map((v) => (Number.isNaN(v) ? null : v)), p: modelProba(doc, x) }}; }});
console.log(JSON.stringify(out));
"""
    (tmp_path / "run.mjs").write_text(script)
    res = subprocess.run(["node", str(tmp_path / "run.mjs")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-2000:]
    js = json.loads(res.stdout)
    js_X = np.array([[np.nan if v is None else v for v in r["x"]] for r in js], dtype=float)
    np.testing.assert_array_equal(np.isnan(js_X), np.isnan(py_X))
    np.testing.assert_allclose(js_X, py_X, rtol=1e-12, equal_nan=True)
    js_p = np.array([[r["p"][c] for c in doc["classes"]] for r in js])
    np.testing.assert_allclose(js_p, py_p, atol=1e-12)
