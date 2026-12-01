"""Load the Kaggle training dataset and adapt it to the Smart Vitals standard schema.

Dataset: *Hospital Deterioration Dataset — Simulated Early Warning Benchmark* (Tarek Masryo, 2025),
Kaggle ``tarekmasryo/hospital-deterioration-dataset``, CC BY 4.0. Fully simulated: no row corresponds to a
real person (R7). Download it with ``python -m src.download_data`` — see data/DATA_CARD.md.

Only two of its files are used:
  * ``patients.csv``          one row per admission: demographics (reporting only) and the deterioration outcome
  * ``vitals_timeseries.csv`` one row per patient-hour: HR, RR, SpO2, temperature, BP, oxygen device

Labs, latent risk scores and the nurse-alert flag are deliberately NOT loaded: bedside IoT devices cannot measure
labs, the latent scores are simulator internals the real world never shows, and a nurse alert would leak the outcome.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from src.schema import GLUCOSE_COL, VITAL_COLS

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DATASET_DIR = DATA_DIR / "hospital_deterioration"
KAGGLE_SLUG = "tarekmasryo/hospital-deterioration-dataset"
KAGGLE_URL = f"https://www.kaggle.com/datasets/{KAGGLE_SLUG}"
MIRROR_URL = "https://github.com/tarekmasryo/hospital-deterioration-dataset"   # the author's own version-controlled mirror
LICENCE = "CC BY 4.0 (Creative Commons Attribution 4.0 International)"
CITATION = "Masryo, T. (2025) Hospital Deterioration Dataset — Simulated Early Warning Benchmark. Kaggle. CC BY 4.0."
FILES = ("patients.csv", "vitals_timeseries.csv")
# SHA-256 published by the author (checksums.sha256) — verified on download and recorded in the results
SHA256 = {
    "patients.csv": "b8bf8e3161e73cdc2c955ee6ae81a7113e9f8a5b93341bcac1ee6bdcf99d6c2e",
    "vitals_timeseries.csv": "adf1c2253ca43c858a63f2892df3be47159693ad1028ba3b5b0535d20542fb05",
}
ADMISSION_EPOCH = pd.Timestamp("2026-01-01")      # "hour from admission" → a timestamp (synthetic calendar)

COLUMN_MAP = {
    "heart_rate": "hr_bpm", "respiratory_rate": "resp_bpm", "spo2_pct": "spo2_pct",
    "temperature_c": "temp_c", "systolic_bp": "sbp_mmhg", "diastolic_bp": "dbp_mmhg",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_dataset(data_dir: Path | None = None) -> Path | None:
    """Folder that holds both files (searched recursively under data/, so a Kaggle zip layout also works)."""
    base = Path(data_dir) if data_dir else DATA_DIR
    for cand in [base, base / "hospital_deterioration", *sorted(base.rglob("vitals_timeseries.csv"))]:
        folder = cand.parent if cand.name == "vitals_timeseries.csv" else cand
        if all((folder / f).exists() for f in FILES):
            return folder
    return None


def patient_label(n: int) -> tuple[str, str]:
    """Display name and ID for dataset patient ``n`` — no personal names anywhere (R7)."""
    return f"Patient {n}", f"KAG-{n:05d}"


def load_dataset(data_dir: Path | str | None = None) -> tuple[pd.DataFrame, dict]:
    """Return (hourly readings in the standard schema + outcome columns, provenance report)."""
    folder = find_dataset(Path(data_dir) if data_dir else None)
    if folder is None:
        raise FileNotFoundError(
            "Kaggle dataset not found. Download it first:\n    python -m src.download_data\n"
            f"(expects {', '.join(FILES)} under {DATASET_DIR}; see data/DATA_CARD.md)")
    patients = pd.read_csv(folder / "patients.csv")
    vitals = pd.read_csv(folder / "vitals_timeseries.csv")
    need_p = {"patient_id", "age", "gender", "admission_type", "comorbidity_index", "los_hours", "deterioration_hour"}
    need_v = {"patient_id", "hour_from_admission", "oxygen_device", *COLUMN_MAP}
    missing = (need_p - set(patients)) | (need_v - set(vitals))
    if missing:
        raise ValueError(f"Unexpected dataset layout — missing columns: {sorted(missing)}")

    df = vitals[["patient_id", "hour_from_admission", "oxygen_device", *COLUMN_MAP]].rename(columns=COLUMN_MAP)
    df = df.merge(patients[list(need_p)], on="patient_id", how="left", validate="many_to_one")
    n = df["patient_id"].astype(int)
    df["patient_id"] = n.map(lambda i: patient_label(i)[1])
    df["hour"] = df.pop("hour_from_admission").astype(int)
    df["timestamp"] = ADMISSION_EPOCH + pd.to_timedelta(df["hour"], unit="h")
    df["on_oxygen"] = df.pop("oxygen_device").astype(str).str.lower().ne("none")
    df["avpu"] = "A"                                  # not recorded in the dataset → assumed Alert (documented)
    df[GLUCOSE_COL] = np.nan                          # not recorded
    df["sex"] = df.pop("gender")
    df["msg_id"] = df["patient_id"] + "-h" + df["hour"].astype(str).str.zfill(3)
    df["received_at"] = df["timestamp"]
    df["source"] = "kaggle"
    for c in VITAL_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    df = df.sort_values(["patient_id", "hour"]).reset_index(drop=True)

    checks = {f: sha256(folder / f) for f in FILES}
    report = {
        "source": "kaggle", "dataset": KAGGLE_SLUG, "url": KAGGLE_URL, "mirror": MIRROR_URL, "licence": LICENCE,
        "citation": CITATION, "folder": str(folder.relative_to(ROOT) if folder.is_relative_to(ROOT) else folder),
        "sha256": checks, "sha256_matches_published": all(checks[f] == SHA256[f] for f in FILES),
        "n_rows": int(len(df)), "n_patients": int(df["patient_id"].nunique()),
        "readings_per_patient_median": float(df.groupby("patient_id").size().median()),
        "deterioration_event_rate": round(float((patients["deterioration_hour"] >= 0).mean()), 4),
        "columns_used": sorted(set(COLUMN_MAP) | {"oxygen_device", "hour_from_admission", "deterioration_hour"}),
        "columns_dropped": "labs, latent risk scores (baseline_risk_score, sepsis_risk_score), nurse_alert, mobility_score, oxygen_flow",
        "assumptions": [
            "AVPU (consciousness) not recorded — assumed Alert for NEWS2",
            "on_oxygen = oxygen_device != 'none' (nasal, mask, HFNC and NIV all count as supplemental O2)",
            "glucose not recorded — left missing (not a model feature)",
            "hour_from_admission mapped to timestamps from a fixed synthetic date",
        ],
    }
    return df, report
