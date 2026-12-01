"""Synthetic IoT vital-signs simulator with controlled R9 fault injection.

Every value is generated from a seeded random process — no real or identifiable patient data
is used at any stage (R7). The same generator backs:

* the R9 data-resilience tests (duplicates, impossible values, late packets, frozen sensors, gaps), and
* the batch/stream cleaning parity tests.
The model itself is trained on the Kaggle deterioration dataset (``src/data_loader.py``); the live demo ward is
``simulator/ward.py``.

Model of a patient
------------------
``true value(t) = baseline + drift(t) + AR(1) physiological variability``
``observed(t)   = true value(t) + white sensor noise``  → then faults are injected.

Ground-truth labels come from the *true* values (what an accurate chart would show), while the
model only ever sees the noisy, faulty *observed* stream. That keeps the task honest: a reading
next to a NEWS2 boundary can be mis-scored from one noisy observation, and dropouts / frozen
channels hide information that trend features can partly recover.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd
from scipy.signal import lfilter

from src.labelling import label_from_news2, news2
from src.schema import GLUCOSE_COL

# internal short name → standard schema column
COLS = {"hr": "hr_bpm", "spo2": "spo2_pct", "rr": "resp_bpm", "sbp": "sbp_mmhg", "dbp": "dbp_mmhg", "temp": "temp_c", "glu": GLUCOSE_COL}

GROUPS = {
    "Low": dict(p=0.50, age=(20, 70), diabetic=0.10, oxygen=0.00,
                base=dict(hr=(74, 7), spo2=(97.6, 0.9), rr=(15.0, 1.3), sbp=(124, 10), dbp=(78, 7), temp=(36.9, 0.2)),
                traj=dict(stable=0.80, slow=0.15, acute=0.05, recovering=0.00)),
    "Medium": dict(p=0.30, age=(45, 85), diabetic=0.25, oxygen=0.10,
                   base=dict(hr=(86, 8), spo2=(96.0, 1.0), rr=(18.0, 1.5), sbp=(136, 13), dbp=(83, 8), temp=(37.2, 0.3)),
                   traj=dict(stable=0.45, slow=0.35, acute=0.12, recovering=0.08)),
    "High": dict(p=0.20, age=(55, 92), diabetic=0.30, oxygen=0.45,
                 base=dict(hr=(96, 9), spo2=(94.5, 1.4), rr=(20.5, 1.8), sbp=(118, 16), dbp=(72, 9), temp=(37.7, 0.45)),
                 traj=dict(stable=0.20, slow=0.35, acute=0.30, recovering=0.15)),
}
PHYSIO_SD = dict(hr=2.5, spo2=0.6, rr=0.9, sbp=4.0, dbp=3.0, temp=0.06, glu=0.25)   # AR(1) variability
SENSOR_SD = dict(hr=1.5, spo2=0.7, rr=1.0, sbp=3.5, dbp=2.5, temp=0.07, glu=0.20)   # device error
AR_PHI = 0.9
IMPOSSIBLE = dict(hr=(5, 450), spo2=(5, 150), rr=(0, 120), sbp=(10, 400), temp=(10.0, 99.0))


@dataclass
class FaultConfig:
    """Fault-injection rates (R9). Set any value to 0 to disable that fault."""
    dropout_episodes_per_patient: float = 1.5   # Poisson count; each 1–6 min
    frozen_episodes_per_patient: float = 0.4    # Poisson count; each 6–15 min on one channel
    impossible_rate: float = 0.003              # per reading
    delayed_rate: float = 0.01                  # per reading, arrives 2–10 min late
    duplicate_rate: float = 0.01                # per reading, re-sent with the same msg_id


def _drift(rng, traj, T):
    """Return drift-shape f(t) in [0, 1] and the deterioration vector for one patient."""
    t = np.arange(T, dtype=float)
    hypertensive = rng.random() < 0.3
    if traj == "stable":
        return np.zeros(T), {}
    if traj in ("slow", "recovering"):
        vec = dict(hr=rng.uniform(8, 24), spo2=-rng.uniform(1, 4.5), rr=rng.uniform(2, 7),
                   sbp=rng.uniform(8, 25) if hypertensive else -rng.uniform(4, 22), temp=rng.uniform(0.2, 1.4),
                   glu=rng.uniform(0, 5))
        vec["dbp"] = 0.5 * vec["sbp"]
        p = rng.uniform(1.2, 2.5)
        if traj == "slow":
            onset = rng.uniform(0, T / 3)
            f = np.clip((t - onset) / (T - onset), 0, 1) ** p
        else:   # admitted unwell, improving under treatment
            f = 1 - (t / T) ** p
        return f, vec
    # acute: sepsis-like logistic crash, treated (recovering) half of the time
    vec = dict(hr=rng.uniform(25, 45), spo2=-rng.uniform(5, 11), rr=rng.uniform(7, 13), sbp=-rng.uniform(20, 45),
               dbp=-rng.uniform(10, 25), temp=rng.uniform(0.5, 1.8), glu=rng.uniform(2, 8))
    t0, k = rng.uniform(0.25 * T, 0.9 * T), rng.uniform(6, 18)
    f = 1 / (1 + np.exp(-(t - t0) / k))
    if rng.random() < 0.5:
        t1 = t0 + rng.uniform(40, 120)
        f = f * (1 - 1 / (1 + np.exp(-(t - t1) / 12)))
    return f, vec


def _patient(rng, idx, minutes, start, faults: FaultConfig):
    group = rng.choice(list(GROUPS), p=[g["p"] for g in GROUPS.values()])
    g = GROUPS[group]
    traj = rng.choice(list(g["traj"]), p=list(g["traj"].values()))
    diabetic = rng.random() < g["diabetic"]
    on_oxygen = rng.random() < g["oxygen"]
    pid = f"SYN-{idx:04d}"
    T = minutes
    f, vec = _drift(rng, traj, T)

    true, obs = {}, {}
    keys = list(g["base"]) + (["glu"] if diabetic else [])
    for k in keys:
        base = rng.uniform(6, 12) if k == "glu" else rng.normal(*g["base"][k])
        ar = lfilter([PHYSIO_SD[k] * np.sqrt(1 - AR_PHI ** 2)], [1, -AR_PHI], rng.standard_normal(T))
        true[k] = base + vec.get(k, 0.0) * f + ar
    true["spo2"] = np.minimum(true["spo2"], 100.0)
    true["dbp"] = np.minimum(true["dbp"], true["sbp"] - 15)
    for k in keys:
        obs[k] = true[k] + rng.normal(0, SENSOR_SD[k], T)
    obs["spo2"] = np.minimum(obs["spo2"], 100.0)
    # device precision: minute-averaged values to 1 dp (thermistor 2 dp)
    for k in keys:
        obs[k] = np.round(obs[k], 2 if k == "temp" else 1)

    avpu = np.where((true["spo2"] < 86) | (true["sbp"] < 82), "C", "A")   # new confusion in severe hypoxia/shock
    ts = start + pd.to_timedelta(np.arange(T), unit="min")
    fault = np.full(T, "", dtype=object)

    # ── R9 fault injection on the observed stream ──
    for _ in range(rng.poisson(faults.dropout_episodes_per_patient)):
        s, d = rng.integers(0, T), rng.integers(1, 7)
        r = rng.random()
        chans = ["spo2"] if r < 0.6 else keys if r < 0.85 else [rng.choice(["hr", "rr", "sbp", "temp"])]
        for k in chans:
            obs[k][s:s + d] = np.nan
            if k == "sbp":
                obs["dbp"][s:s + d] = np.nan
        fault[s:s + d] += "dropout;"
    for _ in range(rng.poisson(faults.frozen_episodes_per_patient)):
        k = rng.choice(["hr", "spo2", "rr", "sbp", "temp"])
        s, d = rng.integers(0, T - 6), rng.integers(6, 16)
        obs[k][s:s + d] = obs[k][s]
        fault[s:s + d] += f"frozen:{k};"
    for i in np.flatnonzero(rng.random(T) < faults.impossible_rate):
        k = rng.choice(list(IMPOSSIBLE))
        obs[k][i] = IMPOSSIBLE[k][rng.integers(0, 2)]
        fault[i] += f"impossible:{k};"

    df = pd.DataFrame({
        "patient_id": pid, "timestamp": ts, "msg_id": [f"{pid}-{i:06d}" for i in range(T)],
        **{COLS[k]: obs[k] for k in keys},
        **{f"true_{COLS[k]}": true[k] for k in keys},
        "on_oxygen": on_oxygen, "avpu": avpu,
        "age": int(rng.integers(*g["age"])), "sex": rng.choice(["F", "M"]),
        "risk_group": group, "trajectory": traj, "diabetic": diabetic, "fault_type": fault,
    })
    # transport: normal jitter, some packets delayed (out of order), some re-sent (duplicates)
    jitter = pd.to_timedelta(rng.uniform(0.5, 3.0, T), unit="s")
    delayed = rng.random(T) < faults.delayed_rate
    late = pd.to_timedelta(np.where(delayed, rng.uniform(2, 10, T), 0.0), unit="min")
    df["received_at"] = df["timestamp"] + jitter + late
    df.loc[delayed, "fault_type"] += "delayed;"
    dup = df[rng.random(T) < faults.duplicate_rate].copy()
    dup["received_at"] += pd.to_timedelta(rng.uniform(1, 20, len(dup)), unit="s")
    dup["fault_type"] += "duplicate;"
    return pd.concat([df, dup], ignore_index=True)


def generate_cohort(n_patients: int = 320, minutes: int = 360, seed: int = 42,
                    faults: FaultConfig | None = None) -> pd.DataFrame:
    """Generate a synthetic cohort in arrival order, with ground-truth labels.

    Returns the standard schema plus hidden evaluation-only columns (``true_*``, ``news2_true``,
    ``label``, ``fault_type`` and patient metadata). Those are never model features.
    """
    faults = faults or FaultConfig()
    rng = np.random.default_rng(seed)
    day0 = pd.Timestamp("2026-11-30 06:00")
    frames = [
        _patient(rng, i + 1, minutes, day0 + pd.Timedelta(minutes=int(rng.integers(0, 120))), faults)
        for i in range(n_patients)
    ]
    df = pd.concat(frames, ignore_index=True)
    if GLUCOSE_COL not in df:
        df[GLUCOSE_COL] = np.nan
    for c in COLS.values():
        if f"true_{c}" not in df:
            df[f"true_{c}"] = np.nan
    truth = news2(df, prefix="true_")
    df["news2_true"] = truth["news2"]
    df["label"] = label_from_news2(truth)              # ground truth from TRUE physiology
    df["fault_type"] = df["fault_type"].str.rstrip(";").replace("", "none")
    df["source"] = "synthetic"
    df.attrs["generator"] = {"seed": seed, "n_patients": n_patients, "minutes": minutes, "faults": asdict(faults)}
    return df.sort_values("received_at", kind="stable").reset_index(drop=True)   # arrival order
