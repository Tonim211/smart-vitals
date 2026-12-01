"""Smart Vitals standard schema — every data source is mapped into these column names.

Kept deliberately small and shared by the simulator, the data loader, the cleaning
pipeline, the feature builder and the FastAPI backend.
"""

# Vital signs used for scoring and as model inputs (units in the name, per the project spec)
VITAL_COLS = ["hr_bpm", "spo2_pct", "resp_bpm", "sbp_mmhg", "dbp_mmhg", "temp_c"]

# Optional channel: only present for diabetic patients; NOT a NEWS2 parameter and NOT a model feature
GLUCOSE_COL = "glucose_mmol_l"

# Columns every adapted dataset must have after loading
STANDARD_COLS = [
    "patient_id", "timestamp", *VITAL_COLS, GLUCOSE_COL,
    "on_oxygen", "avpu", "msg_id", "received_at", "source",
]

# Identifiers / transport metadata: never used as model features (prevents leakage and re-identification)
NON_FEATURE_COLS = ["patient_id", "timestamp", "msg_id", "received_at", "source"]

# Patient-level metadata used only for subgroup (fairness) reporting, never as features
PATIENT_META_COLS = ["age", "sex", "admission_type", "comorbidity_index"]

LABELS = ["Normal", "Warning", "Critical"]          # ordered by severity
LABEL_RANK = {label: i for i, label in enumerate(LABELS)}

# Physiological plausibility bounds (R9). Values outside are sensor faults, not patients.
PLAUSIBLE = {
    "hr_bpm": (20, 250),
    "spo2_pct": (50, 100),
    "resp_bpm": (3, 70),
    "sbp_mmhg": (50, 260),
    "dbp_mmhg": (20, 160),
    "temp_c": (30, 43),
    GLUCOSE_COL: (1, 35),
}

FROZEN_RUN = 6           # identical full-precision values in a row ⇒ suspected frozen sensor (causal)

# Outcome-based label horizons (hours before the dataset's recorded deterioration event) — see src/labelling.py.
# Fixed from the clinical use case before any model was trained, not tuned on data.
CRITICAL_HORIZON_H = 6   # event within 6 h, or already happened → Critical (page now)
WARNING_HORIZON_H = 12   # event in 6–12 h → Warning (early warning; the dataset's own "next 12 h" window)
