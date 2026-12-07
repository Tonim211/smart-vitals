"""Streaming ward simulator: the five synthetic demo patients, one reading per simulated minute.

Python twin of the dashboard's in-browser simulator (same baselines, drifts and fault semantics), so
the live backend demo tells the same clinical story: Patient 1 stable, Patient 2 slowly deteriorating,
Patient 3 crashing (sepsis-like), Patient 4 improving, Patient 5 persistently unwell. All values are synthetic and
patients are numbered, never named (R7).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

HISTORY_MIN = 360
NOISE_SD = {"hr": 1.7, "spo2": 0.45, "rr": 0.7, "sbp": 2.8, "dbp": 2.0, "temp": 0.035, "glu": 0.12}
AR_PHI = 0.85
ACUTE_TARGET = {"hr": 138, "spo2": 86.5, "rr": 29, "sbp": 87, "dbp": 52, "temp": 38.9}
COLS = {"hr": "hr_bpm", "spo2": "spo2_pct", "rr": "resp_bpm", "sbp": "sbp_mmhg", "dbp": "dbp_mmhg", "temp": "temp_c", "glu": "glucose_mmol_l"}

WARD = [
    {"id": "P-001", "bed": 1, "ward": "ward4", "o2": False, "seed": 415,
     "base": {"hr": 77, "spo2": 97.9, "rr": 15.4, "sbp": 135, "dbp": 84, "temp": 37.05}, "drift": {}, "curve": 1},
    {"id": "P-002", "bed": 2, "ward": "ward4", "o2": False, "seed": 408,
     "base": {"hr": 90, "spo2": 96.2, "rr": 18.6, "sbp": 148, "dbp": 90, "temp": 37.4, "glu": 9.4},
     "drift": {"hr": 14, "spo2": -2.2, "rr": 3.4, "sbp": 18, "dbp": 9, "temp": 0.8, "glu": 2.4}, "curve": 2},
    {"id": "P-003", "bed": 3, "ward": "ward4", "o2": True, "seed": 402,
     "base": {"hr": 88, "spo2": 96.6, "rr": 17.6, "sbp": 126, "dbp": 76, "temp": 37.5},
     "drift": {"hr": 34, "spo2": -6, "rr": 8, "sbp": -30, "dbp": -16, "temp": 1.7}, "logistic": {"t0": 330, "k": 16, "linear": 0.25}},
    {"id": "P-004", "bed": 4, "ward": "ward2", "o2": False, "seed": 210,
     "base": {"hr": 92, "spo2": 95.6, "rr": 19.4, "sbp": 126, "dbp": 78, "temp": 36.9},
     "drift": {"hr": -8, "spo2": 1.2, "rr": -2.6, "sbp": -3}, "curve": 1},
    {"id": "P-005", "bed": 5, "ward": "ward2", "o2": False, "seed": 212,
     "base": {"hr": 101, "spo2": 94.9, "rr": 22.2, "sbp": 106, "dbp": 66, "temp": 37.1, "glu": 8.6},
     "drift": {"hr": 3, "spo2": -0.4, "rr": 0.6, "sbp": -2, "glu": 0.6}, "curve": 1},
]


@dataclass
class WardPatient:
    profile: dict
    rng: np.random.Generator = None
    noise: dict = field(default_factory=dict)
    seq: int = 0
    dropout: int = 0
    frozen: int = 0
    frozen_hr: float | None = None
    impossible: bool = False
    duplicate: bool = False
    delayed: bool = False
    acute_start: int | None = None
    delay_queue: list = field(default_factory=list)
    boot: str = ""          # gateway run ID, so message IDs stay unique after a restart

    def __post_init__(self):
        self.rng = np.random.default_rng(self.profile["seed"])
        self.device_id = f"EDGE-{self.profile['id'].replace('-', '')}"

    def inject(self, fault: str, t: int) -> None:
        if fault == "dropout":
            self.dropout = 3
        elif fault == "frozen":
            self.frozen, self.frozen_hr = 8, None
        elif fault == "impossible":
            self.impossible = True
        elif fault == "duplicate":
            self.duplicate = True
        elif fault == "delayed":
            self.delayed = True
        elif fault == "acute":
            self.acute_start = t
        else:
            raise ValueError(f"unknown fault {fault}")

    def _physiology(self, t: int) -> dict:
        p = self.profile
        lg = p.get("logistic")
        if lg:
            f = lg["linear"] * min(max(t / HISTORY_MIN, 0), 1) + (1 - lg["linear"]) / (1 + math.exp(-(t - lg["t0"]) / lg["k"]))
        else:
            f = min(max(t / HISTORY_MIN, 0), 1) ** p.get("curve", 1)
        v = {}
        for k, base in p["base"].items():
            e = AR_PHI * self.noise.get(k, 0.0) + math.sqrt(1 - AR_PHI ** 2) * NOISE_SD[k] * self.rng.standard_normal()
            self.noise[k] = e
            v[k] = base + p["drift"].get(k, 0.0) * f + e
        if self.acute_start is not None:
            dt = t - self.acute_start
            w = 0 if dt < 0 else (dt + 1) / 3 if dt < 2 else 1 if dt < 15 else 1 - (dt - 15) / 10 if dt < 25 else 0
            if dt >= 25:
                self.acute_start = None
            for k, target in ACUTE_TARGET.items():
                v[k] = v[k] * (1 - w) + (target + 1.4 * self.noise[k]) * w
        out = {k: round(x, 2 if k == "temp" else 1) for k, x in v.items()}
        out["spo2"] = min(100.0, out["spo2"])
        out["dbp"] = min(out["dbp"], round(out["sbp"] - 15, 1))
        return out

    def next(self, ts: datetime, t: int) -> list[dict]:
        """Packets for simulated minute ``t`` (0..n after faults — may include delayed earlier packets)."""
        vit = self._physiology(t)
        self.seq += 1
        pkt = {"msgId": f"{self.device_id}-{self.boot}-{self.seq:06d}" if self.boot else f"{self.device_id}-{self.seq:06d}", "deviceId": self.device_id, "patientId": self.profile["id"],
               "seq": self.seq, "ts": ts.isoformat(timespec="seconds") + "Z", "on_oxygen": self.profile["o2"], "avpu": "A",
               **{COLS[k]: x for k, x in vit.items()}}
        if self.dropout > 0:
            pkt["spo2_pct"] = None
            self.dropout -= 1
        if self.frozen > 0:
            if self.frozen_hr is None:
                self.frozen_hr = pkt["hr_bpm"]
            pkt["hr_bpm"] = self.frozen_hr
            self.frozen -= 1
            if self.frozen == 0:
                self.frozen_hr = None
        if self.impossible:
            pkt["hr_bpm"], pkt["temp_c"], self.impossible = 450.0, 99.0, False
        out = []
        if self.delayed:
            self.delayed = False
            self.delay_queue.append((t + 4, pkt))
        else:
            out.append(pkt)
        if self.duplicate:
            self.duplicate = False
            out.append(dict(pkt))
        ready = [d for d in self.delay_queue if d[0] <= t]
        self.delay_queue = [d for d in self.delay_queue if d[0] > t]
        out.extend(p for _, p in ready)
        return out


class Ward:
    def __init__(self, start: datetime, history_offset: int = 0, boot: str | None = None):
        """``history_offset``: the drift timeline minute that corresponds to ``start`` (0 = start of the 6-h story).

        ``boot`` tags every message ID with this gateway run. Sequence numbers restart at 1 on every run, so without
        it a restarted gateway would reuse IDs already stored by the API and all its readings would be dropped as
        duplicates. Re-sent and buffered packets keep their original ID, so real duplicates are still caught."""
        self.boot = boot if boot is not None else datetime.now().strftime("%y%m%d%H%M%S")
        self.patients = {p["id"]: WardPatient(p, boot=self.boot) for p in WARD}
        self.start = start
        self.t = history_offset - 1
        self.offset = history_offset

    def step(self) -> tuple[datetime, list[dict]]:
        self.t += 1
        ts = self.start + timedelta(minutes=self.t - self.offset)
        pkts = []
        for wp in self.patients.values():
            for p in wp.next(ts, self.t):
                p["ward"] = wp.profile["ward"]
                pkts.append(p)
        return ts, pkts
