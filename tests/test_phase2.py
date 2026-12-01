"""Phase 2 tests: Kaggle data adapter, outcome labels (R3), NEWS2 baseline, resilience (R9), leakage-free split,
causal features, the training pipeline end to end, repository hygiene (R7).

Run from the repository root:  pytest -q
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from simulator import generate_cohort
from src.cleaning import clean
from src.data_loader import load_dataset
from src.features import FEATURES, build_features
from src.labelling import label_from_news2, label_from_outcome, news2
from src.schema import LABELS, NON_FEATURE_COLS, PATIENT_META_COLS
from src.split import patient_split

ROOT = Path(__file__).resolve().parents[1]


def _row(**kw):
    base = dict(hr_bpm=78, spo2_pct=98, resp_bpm=16, sbp_mmhg=136, dbp_mmhg=85, temp_c=37.1, on_oxygen=False, avpu="A")
    base.update(kw)
    return pd.DataFrame([base])


@pytest.fixture(scope="module")
def cohort():
    """Minute-level synthetic stream with injected faults (R9 tests)."""
    return generate_cohort(n_patients=40, minutes=90, seed=7)


# ── data adapter (Kaggle layout) ────────────────────────────────────────────
def test_loader_maps_kaggle_layout(sample_dataset):
    df, rep = load_dataset(sample_dataset)
    assert {"hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "dbp_mmhg", "temp_c", "on_oxygen", "hour", "deterioration_hour"} <= set(df)
    assert df["patient_id"].str.fullmatch(r"KAG-\d{5}").all()                     # numbered IDs, never names
    assert (df["avpu"] == "A").all() and df["on_oxygen"].dtype == bool
    assert rep["n_patients"] == df["patient_id"].nunique() and not rep["sha256_matches_published"]   # a sample, not the real file
    assert "nurse_alert" not in df and "baseline_risk_score" not in df                # leaky / latent columns never loaded


def test_loader_explains_how_to_download(tmp_path):
    with pytest.raises(FileNotFoundError, match="download_data"):
        load_dataset(tmp_path)


# ── R3: outcome labels and the NEWS2 baseline ───────────────────────────────
def test_outcome_label_horizons():
    hour = pd.Series([0, 5, 7, 13, 19, 25, 3])
    det = pd.Series([19, 19, 19, 19, 19, 19, -1])
    assert label_from_outcome(hour, det).tolist() == ["Normal", "Normal", "Warning", "Critical", "Critical", "Critical", "Normal"]


@pytest.mark.parametrize("vitals, o2, expected", [
    (dict(), False, 0),
    (dict(hr_bpm=91, spo2_pct=95, resp_bpm=21, sbp_mmhg=110, temp_c=38.1), False, 6),
    (dict(hr_bpm=131, spo2_pct=91, resp_bpm=25, sbp_mmhg=90, temp_c=35.0), True, 17),
    (dict(hr_bpm=40, resp_bpm=8, sbp_mmhg=220, temp_c=39.1), False, 11),
])
def test_news2_known_values(vitals, o2, expected):
    assert news2(_row(on_oxygen=o2, **vitals))["news2"].iloc[0] == expected


def test_news2_rule_thresholds():
    assert label_from_news2(news2(_row())).iloc[0] == "Normal"
    assert label_from_news2(news2(_row(resp_bpm=26))).iloc[0] == "Warning"
    assert label_from_news2(news2(_row(hr_bpm=115, resp_bpm=22, temp_c=38.5))).iloc[0] == "Warning"
    assert label_from_news2(news2(_row(hr_bpm=131, resp_bpm=25, spo2_pct=93))).iloc[0] == "Critical"


def test_missing_parameter_is_a_lower_bound_not_zero():
    s = news2(_row(spo2_pct=np.nan, resp_bpm=26, hr_bpm=131, sbp_mmhg=95))
    assert bool(s["news2_partial"].iloc[0]) and np.isnan(s["s_spo2"].iloc[0])
    assert label_from_news2(s).iloc[0] == "Critical"


# ── R9: data resilience ─────────────────────────────────────────────────────
def _stream(values, **overrides):
    t0 = pd.Timestamp("2026-11-30 10:00")
    n = len(values)
    df = pd.DataFrame({
        "patient_id": "P1", "timestamp": t0 + pd.to_timedelta(np.arange(n), unit="min"),
        "msg_id": [f"m{i}" for i in range(n)], "hr_bpm": values, "spo2_pct": 97.0 + np.arange(n) * 0.01,
        "resp_bpm": 16.0 + np.arange(n) * 0.01, "sbp_mmhg": 125.0 + np.arange(n) * 0.1, "dbp_mmhg": 80.0,
        "temp_c": 37.0 + np.arange(n) * 0.001, "glucose_mmol_l": np.nan, "on_oxygen": False, "avpu": "A", "source": "test",
    })
    df["received_at"] = df["timestamp"]
    for k, v in overrides.items():
        df[k] = v
    return df


def test_duplicates_dropped():
    df = _stream(np.linspace(70, 80, 10))
    out, rep = clean(pd.concat([df, df.iloc[[3]]], ignore_index=True))
    assert rep["duplicates_dropped"] == 1 and len(out) == 10


def test_impossible_values_rejected_not_scored():
    vals = np.linspace(70, 80, 10)
    vals[4] = 450
    out, rep = clean(_stream(vals))
    assert np.isnan(out.loc[4, "hr_bpm"]) and out.loc[4, "flag_impossible"] and rep["impossible_values_rejected"]["hr_bpm"] == 1


def test_late_packet_flagged_and_reordered():
    df = _stream(np.linspace(70, 80, 10))
    df.loc[2, "received_at"] = df.loc[2, "timestamp"] + pd.Timedelta(minutes=5)
    out, rep = clean(df)
    assert rep["late_packets_reordered"] == 1 and out["timestamp"].is_monotonic_increasing and out.loc[2, "flag_late"]


def test_frozen_sensor_detected_causally():
    vals = np.linspace(70, 80, 20)
    vals[5:15] = 74.2
    out, _ = clean(_stream(vals))
    assert out.loc[5:9, "hr_bpm"].notna().all()
    assert out.loc[10:14, "hr_bpm"].isna().all() and out.loc[10:14, "flag_frozen"].all()


def test_spo2_ceiling_is_not_a_frozen_sensor():
    out, rep = clean(_stream(np.linspace(70, 80, 12), spo2_pct=100.0))
    assert out["spo2_pct"].notna().all() and "spo2_pct" not in rep["frozen_values_excluded"]


def test_missing_values_kept_not_zero_filled(cohort):
    out, _ = clean(cohort)
    assert out["flag_missing"].any()
    assert (out[["hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "temp_c"]].fillna(-1) != 0).all().all()


# ── leakage-free evaluation and causal features ─────────────────────────────
def test_patient_split_is_disjoint_and_covers_all(sample_dataset):
    df, _ = load_dataset(sample_dataset)
    df["label"] = label_from_outcome(df["hour"], df["deterioration_hour"])
    sp = patient_split(df, "label", seed=1)
    sets = [set(sp[k]) for k in ("train", "val", "test")]
    assert not (sets[0] & sets[1] or sets[0] & sets[2] or sets[1] & sets[2])
    assert set().union(*sets) == set(df["patient_id"])


def test_identifiers_demographics_and_news2_never_features():
    assert not set(FEATURES) & set(NON_FEATURE_COLS + PATIENT_META_COLS + ["label", "news2", "deterioration_hour", "hour", "sex"])


def test_features_are_causal(sample_dataset):
    """Changing a patient's later readings must not change features at earlier hours."""
    df, _ = load_dataset(sample_dataset)
    pid = df["patient_id"].iloc[0]
    rows = np.flatnonzero(df["patient_id"].eq(pid))
    cut = rows[len(rows) // 2]
    df2 = df.copy()
    df2.loc[rows[rows > cut], ["hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "temp_c"]] *= 1.3
    pd.testing.assert_frame_equal(build_features(df).loc[rows[rows <= cut]], build_features(df2).loc[rows[rows <= cut]])


def test_trend_features_use_the_same_patient_only(sample_dataset):
    df, _ = load_dataset(sample_dataset)
    X = build_features(df)
    first = df.groupby("patient_id").head(1).index
    assert X.loc[first, "hr_bpm_d1h"].isna().all() and X.loc[first, "hr_bpm_d3h"].isna().all()


# ── training pipeline end to end (tiny sample, fast grid) ───────────────────
def test_training_pipeline_end_to_end(sample_dataset, tmp_path):
    from src import export_model
    from src.train import run

    s = run(sample_dataset, out_root=tmp_path, fast=True, verbose=False, export_dashboard=False)
    meta = json.loads((tmp_path / "models" / "model_metadata.json").read_text())
    assert meta["selected_model"] in export_model.EXPORTABLE and meta["feature_columns"] == FEATURES
    assert 0 < meta["critical_threshold_tau"] < 1 and meta["deployment_policy"]["id"] in s["policies"]
    assert (tmp_path / "docs" / "results" / "first_model.md").exists()
    assert (tmp_path / "docs" / "results" / "confusion_deployed_policy.png").exists()
    assert s["export_err"] < 1e-4                                                       # JSON export reproduces scikit-learn
    assert set(s["split_patients"]) == {"train", "val", "test"} and s["results"]["NEWS2 rule"]["test"]["n"] > 0


# ── trained-model contract for the backend ──────────────────────────────────
@pytest.mark.skipif(not (ROOT / "models" / "model_metadata.json").exists(), reason="run python -m src.train first")
def test_saved_model_contract(sample_dataset):
    import joblib

    from src.evaluate import predict_with_threshold

    meta = json.loads((ROOT / "models" / "model_metadata.json").read_text())
    assert meta["data_source"]["dataset"] == "tarekmasryo/hospital-deterioration-dataset"
    model = joblib.load(ROOT / "models" / meta["model_file"])
    df, _ = load_dataset(sample_dataset)
    pred = predict_with_threshold(model.predict_proba(build_features(df)[meta["feature_columns"]]), model.classes_, meta["critical_threshold_tau"])
    assert set(pred) <= set(LABELS) and list(model.classes_) == meta["classes"]


# ── repository hygiene (R7) ─────────────────────────────────────────────────
def test_repository_has_no_claude_folder():
    assert not [p for p in ROOT.rglob(".claude*") if "node_modules" not in p.parts], "remove .claude files before submission"


def test_no_personal_patient_names_in_source():
    """Patients are 'Patient N' everywhere — the old demo names must never come back."""
    old = re.compile(r"Evelyn|Ramirez|Marcus Vance|Daniel Okoro|Grace Whitaker|Ibrahim Haddad")
    files = [p for p in ROOT.rglob("*") if p.suffix in {".py", ".jsx", ".js", ".md", ".json", ".ipynb", ".yml"}
             and not {"node_modules", "dist", "dist-single", ".git"} & set(p.parts) and p.name != "test_phase2.py"]
    hits = [str(p.relative_to(ROOT)) for p in files if old.search(p.read_text(errors="ignore"))]
    assert not hits, f"personal names found in {hits}"
