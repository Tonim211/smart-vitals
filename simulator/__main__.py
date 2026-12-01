"""Write a synthetic cohort to CSV:  python -m simulator --patients 320 --minutes 360 --out data/synthetic_vitals.csv"""
import argparse
from pathlib import Path

from simulator.generator import generate_cohort

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--patients", type=int, default=320)
    ap.add_argument("--minutes", type=int, default=360)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=Path("data/synthetic_vitals.csv"))
    a = ap.parse_args()
    df = generate_cohort(a.patients, a.minutes, a.seed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(a.out, index=False)
    print(f"Wrote {len(df):,} rows for {df.patient_id.nunique()} synthetic patients → {a.out}")
    print(df["label"].value_counts(normalize=True).round(3).to_string())
