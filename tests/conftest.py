"""Shared fixtures: an isolated API instance (temp SQLite, MQTT off) and packet helpers. No secrets in code —
test-only values are injected through environment variables, exactly as in deployment."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("SV_NO_AUTOAPP", "1")
PASSWORD = "test-only-password-1"
DEVICE_KEY = "test-only-device-key"
T0 = datetime(2026, 11, 30, 10, 0)

NORMAL = {"hr_bpm": 76.0, "spo2_pct": 97.4, "resp_bpm": 15.2, "sbp_mmhg": 128.0, "dbp_mmhg": 80.0, "temp_c": 36.95}
CRITICAL = {"hr_bpm": 134.0, "spo2_pct": 88.2, "resp_bpm": 28.4, "sbp_mmhg": 88.0, "dbp_mmhg": 54.0, "temp_c": 39.2}


def packet(pid: str, minute: int, vitals: dict, jitter: bool = True, **extra) -> dict:
    """One device reading; tiny deterministic jitter keeps values realistic (never frozen)."""
    j = (minute % 7) * 0.13 if jitter else 0.0
    v = {k: (None if x is None else round(x + (j if k != "temp_c" else j / 20), 2)) for k, x in vitals.items()}
    return {"msgId": f"{pid}-{minute:05d}", "deviceId": f"DEV-{pid}", "patientId": pid,
            "ts": (T0 + timedelta(minutes=minute)).isoformat() + "Z", "on_oxygen": False, "avpu": "A", **v, **extra}


@pytest.fixture
def make_api(tmp_path, monkeypatch):
    """Factory: create_app() on a temp DB (call twice with the same path to test restart-safety)."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SV_DEMO_PASSWORD", PASSWORD)
    monkeypatch.setenv("SV_DEVICE_API_KEY", DEVICE_KEY)
    monkeypatch.setenv("SV_SECRET_KEY", "t" * 48)
    monkeypatch.setenv("SV_MQTT_ENABLED", "0")
    monkeypatch.setenv("SV_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    clients = []

    def _make():
        from app.config import Settings
        from app.main import create_app
        c = TestClient(create_app(Settings(), start_mqtt=False))
        c.__enter__()
        clients.append(c)
        return Api(c)

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def api(make_api):
    return make_api()


class Api:
    def __init__(self, client):
        self.c = client
        self._tokens = {}

    def token(self, user="aisha.rahman"):
        if user not in self._tokens:
            r = self.c.post("/api/auth/token", data={"username": user, "password": PASSWORD})
            assert r.status_code == 200, r.text
            self._tokens[user] = r.json()["access_token"]
        return self._tokens[user]

    def h(self, user="aisha.rahman"):
        return {"Authorization": f"Bearer {self.token(user)}"}

    def send(self, pkt):
        return self.c.post("/api/ingest", json=pkt, headers={"X-Device-Key": DEVICE_KEY})

    def stream(self, pid, minutes, vitals, start=0, **extra):
        for m in range(start, start + minutes):
            r = self.send(packet(pid, m, vitals, **extra))
            assert r.status_code == 200, r.text
        return r.json()

    def get(self, path, user="aisha.rahman", **kw):
        return self.c.get(path, headers=self.h(user), **kw)

    def post(self, path, user="aisha.rahman", **kw):
        return self.c.post(path, headers=self.h(user), **kw)


def write_sample_dataset(folder: Path, n_patients: int = 240, seed: int = 0) -> Path:
    """Tiny dataset in the exact layout of the Kaggle files (patients.csv + vitals_timeseries.csv).

    Lets the training pipeline be tested without the 24 MB download. Vitals drift towards abnormal in the
    hours before a deterioration event, like the real dataset. Patients are numbered, never named.
    """
    rng = np.random.default_rng(seed)
    folder.mkdir(parents=True, exist_ok=True)
    pats, rows = [], []
    for pid in range(1, n_patients + 1):
        los = int(rng.integers(14, 40))
        event = rng.random() < 0.3
        det = int(rng.integers(6, los)) if event else -1
        pats.append({"patient_id": pid, "age": int(rng.integers(20, 90)), "gender": rng.choice(["M", "F"]), "comorbidity_index": int(rng.integers(0, 8)),
                     "admission_type": rng.choice(["ED", "Elective", "Transfer"]), "baseline_risk_score": round(float(rng.random()), 4), "los_hours": los,
                     "deterioration_event": int(event), "deterioration_within_12h_from_admission": int(event and det <= 12), "deterioration_hour": det})
        for h in range(los):
            s = 0.0 if not event else float(np.clip((h - (det - 10)) / 12, 0, 1.6))
            rows.append({"patient_id": pid, "hour_from_admission": h, "heart_rate": round(80 + 35 * s + rng.normal(0, 4), 2),
                         "respiratory_rate": round(16 + 12 * s + rng.normal(0, 1.5), 2), "spo2_pct": round(min(100, 97 - 9 * s + rng.normal(0, 1)), 2),
                         "temperature_c": round(36.9 + 1.2 * s + rng.normal(0, 0.2), 2), "systolic_bp": round(122 - 30 * s + rng.normal(0, 6), 2),
                         "diastolic_bp": round(76 - 14 * s + rng.normal(0, 4), 2), "oxygen_device": "nasal" if s > 0.8 else "none",
                         "oxygen_flow": 2.0 if s > 0.8 else 0.0, "mobility_score": 2, "nurse_alert": int(s > 0.5)})
    pd.DataFrame(pats).to_csv(folder / "patients.csv", index=False)
    pd.DataFrame(rows).to_csv(folder / "vitals_timeseries.csv", index=False)
    return folder


@pytest.fixture(scope="session")
def sample_dataset(tmp_path_factory):
    return write_sample_dataset(tmp_path_factory.mktemp("kaggle_sample"))
