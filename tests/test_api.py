"""Phase 3 — API behaviour mapped to requirements R1, R3–R8, R10, R11. Run: pytest -q"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.conftest import CRITICAL, NORMAL, packet

LABELS = ["Normal", "Warning", "Critical"]
ROOT = Path(__file__).resolve().parents[1]


# ── R1 risk stratification ──────────────────────────────────────────────────
def test_r01_patients_have_risk_tier_and_status(api):
    api.stream("P-001", 20, NORMAL)
    api.stream("P-003", 20, CRITICAL)
    pts = {p["id"]: p for p in api.get("/api/patients").json()}
    assert set(pts) == {"P-003", "P-002", "P-001"}
    assert all(p["tier"] in {"Low", "Medium", "High"} and p["reason"] for p in pts.values())
    assert pts["P-001"]["tier"] == "Low" and pts["P-001"]["status"] == "Normal"
    assert pts["P-003"]["tier"] == "High" and pts["P-003"]["status"] == "Critical"


# ── R3 ML classification (trained Kaggle model) ─────────────────────────────
def test_r03_every_reading_is_classified_by_the_trained_model(api):
    meta = json.loads((ROOT / "models" / "model_metadata.json").read_text())
    api.stream("P-001", 15, NORMAL)
    api.stream("P-001", 10, CRITICAL, start=15)
    rows = api.get("/api/patients/P-001/readings?minutes=120").json()
    assert len(rows) == 25
    for r in rows:
        p = r["prediction"]
        assert p["label"] in LABELS and meta["selected_model"] in p["model"] and p["pCritical"] is not None
        assert LABELS.index(p["label"]) >= LABELS.index(p["modelLabel"])          # policy may only escalate the model
        assert p["ruleLabel"] in LABELS                                          # NEWS2 reference still reported
    assert rows[5]["prediction"]["label"] == "Normal" and rows[-1]["prediction"]["label"] == "Critical"
    assert rows[15]["prediction"]["label"] == "Critical", "a sudden Critical reading must be flagged on the first reading"


def test_r03_non_normal_predictions_carry_an_explanation(api):
    api.stream("P-001", 12, NORMAL)
    api.stream("P-001", 4, CRITICAL, start=12)
    last = api.get("/api/patients/P-001/readings?minutes=60").json()[-1]["prediction"]
    assert last["method"] == "counterfactual occlusion" and last["attribution"]
    assert set(last["attribution"]) <= {"hr", "spo2", "rr", "sbp", "temp", "o2", "avpu"}


# ── R4 real-time critical alerting ──────────────────────────────────────────
def test_r04_critical_alert_has_patient_vitals_timestamp_and_one_per_episode(api):
    api.stream("P-003", 10, NORMAL)
    api.stream("P-003", 8, CRITICAL, start=10)
    alerts = [a for a in api.get("/api/alerts").json() if a["severity"] == "critical"]
    assert len(alerts) == 1, "consecutive Critical readings must be grouped into one episode"
    a = alerts[0]
    assert a["patientId"] == "P-003" and a["clinicianId"] == "CLN-101" and a["ts"]
    assert a["vitals"]["hr"] > 130 and a["vitals"]["spo2"] < 90 and a["count"] >= 6


def test_r04_alert_pushed_only_to_assigned_clinician(api):
    api.stream("P-003", 10, NORMAL)
    with api.c.websocket_connect(f"/ws/vitals?token={api.token('aisha.rahman')}") as wa, \
         api.c.websocket_connect(f"/ws/vitals?token={api.token('tom.whitfield')}") as wt:
        assert sorted(wa.receive_json()["patients"]) == ["P-001", "P-002", "P-003"]
        assert sorted(wt.receive_json()["patients"]) == ["P-004", "P-005"]
        api.send(packet("P-003", 10, CRITICAL))
        got = [wa.receive_json() for _ in range(3)]
        assert got[0]["type"] == "reading" and got[0]["data"]["patientId"] == "P-003"
        new = [m for m in got if m["type"] == "alert" and m.get("created")]
        assert new and new[0]["data"]["severity"] == "critical"
        api.send(packet("P-004", 0, NORMAL))                  # Tom's patient
        m = wt.receive_json()
        assert m["type"] == "reading" and m["data"]["patientId"] == "P-004", "Tom must never receive P-003 traffic"


def test_r04_unacknowledged_critical_auto_escalates(api):
    api.stream("P-003", 10, NORMAL)
    api.stream("P-003", 8, CRITICAL, start=10)
    a = [x for x in api.get("/api/alerts").json() if x["severity"] == "critical"][0]
    assert a["escalated"] and a["autoEscalated"] and a["escalatedTo"] == "Critical Care Outreach Team"


def test_r04_acknowledge_and_escalate(api):
    api.stream("P-003", 10, NORMAL)
    api.stream("P-003", 2, CRITICAL, start=10)
    aid = api.get("/api/alerts?state=active").json()[0]["id"]
    r = api.post(f"/api/alerts/{aid}/ack").json()
    assert r["acked"] and r["ackBy"] == "Dr Aisha Rahman"
    assert api.post(f"/api/alerts/{aid}/escalate", json={"to": "Medical Registrar"}).json()["escalatedTo"] == "Medical Registrar"


# ── R5 authentication + RBAC ────────────────────────────────────────────────
def test_r05_authentication_required(api):
    assert api.c.get("/api/patients").status_code == 401
    assert api.c.get("/api/patients", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    assert api.c.post("/api/auth/token", data={"username": "aisha.rahman", "password": "wrong"}).status_code == 401


def test_r05_tampered_token_rejected(api):
    tok = api.token()
    head, body, sig = tok.split(".")
    forged = ".".join([head, body, sig[::-1]])
    assert api.c.get("/api/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_r05_brute_force_lockout(api):
    for _ in range(5):
        api.c.post("/api/auth/token", data={"username": "tom.whitfield", "password": "nope"})
    assert api.c.post("/api/auth/token", data={"username": "tom.whitfield", "password": "nope"}).status_code == 429


def test_r05_clinician_cannot_access_other_patients(api):
    api.stream("P-004", 3, NORMAL)
    assert api.get("/api/patients/P-004/readings").status_code == 403          # Aisha → Tom's patient
    assert api.get("/api/patients/P-004").status_code == 403
    assert api.c.put("/api/patients/P-004/thresholds", json={"hr": {"low": 40, "high": 120}}, headers=api.h()).status_code == 403
    assert api.get("/api/patients/P-004/readings", user="tom.whitfield").status_code == 200
    assert "P-004" not in {p["id"] for p in api.get("/api/patients").json()}
    denials = [e for e in api.get("/api/audit", user="tom.whitfield").json() if e["text"].startswith("403")]
    assert denials, "denied access must be written to the audit log"


def test_r05_cannot_acknowledge_another_clinicians_alert(api):
    api.stream("P-004", 10, NORMAL)
    api.stream("P-004", 2, CRITICAL, start=10)
    aid = api.get("/api/alerts", user="tom.whitfield").json()[0]["id"]
    assert api.post(f"/api/alerts/{aid}/ack").status_code == 403


def test_r05_devices_need_a_key_and_websocket_needs_a_token(api):
    assert api.c.post("/api/ingest", json=packet("P-001", 0, NORMAL), headers={"X-Device-Key": "wrong"}).status_code == 401
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with api.c.websocket_connect("/ws/vitals?token=bad") as ws:
            ws.receive_json()


# ── R6 persistence and audit ────────────────────────────────────────────────
def test_r06_history_and_audit_survive_restart(make_api):
    a1 = make_api()
    a1.stream("P-003", 10, NORMAL)
    a1.stream("P-003", 3, CRITICAL, start=10)
    a2 = make_api()                                                   # new process, same database
    assert len(a2.get("/api/patients/P-003/readings").json()) == 13
    assert a2.get("/api/alerts").json()[0]["patientId"] == "P-003"
    assert a2.send(packet("P-003", 12, CRITICAL)).json()["status"] == "duplicate"
    texts = [e["text"] for e in a2.get("/api/audit").json()]
    assert any("routed to Dr Aisha Rahman" in t for t in texts)


# ── R7 data protection ──────────────────────────────────────────────────────
def test_r07_production_refuses_missing_secrets(monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("SV_ENV", "production")
    monkeypatch.delenv("SV_SECRET_KEY", raising=False)
    monkeypatch.setenv("SV_DEVICE_API_KEY", "x" * 32)
    with pytest.raises(RuntimeError):
        Settings()


def test_r07_only_synthetic_patients_and_secrets_ignored(api):
    pts = api.get("/api/patients").json()
    assert all(p["synthetic"] for p in pts)
    assert all(re.fullmatch(r"Patient \d+", p["name"]) for p in pts), "patients are numbered, never named"
    gi = (ROOT / ".gitignore").read_text()
    assert ".env" in gi and "data/**/*.csv" in gi and "*.db" in gi


# ── R8 trend data for the dashboard ─────────────────────────────────────────
def test_r08_readings_are_time_ordered_even_with_late_packets(api):
    api.stream("P-001", 10, NORMAL)
    late = packet("P-001", 4, NORMAL)
    late["msgId"] = "late-one"
    assert api.send(late).json()["late"] is True
    ts = [r["ts"] for r in api.get("/api/patients/P-001/readings").json()]
    assert ts == sorted(ts) and len(ts) == 11


# ── R10 per-patient thresholds ──────────────────────────────────────────────
def test_r10_thresholds_validate_persist_and_alert(make_api):
    api = make_api()
    bad = api.c.put("/api/patients/P-001/thresholds", json={"hr": {"low": 120, "high": 90}}, headers=api.h())
    assert bad.status_code == 422
    out_of_range = api.c.put("/api/patients/P-001/thresholds", json={"spo2": {"low": 30, "high": None}}, headers=api.h())
    assert out_of_range.status_code == 422
    ok = api.c.put("/api/patients/P-001/thresholds", json={"hr": {"low": 50, "high": 70}}, headers=api.h())
    assert ok.status_code == 200 and ok.json()["hr"] == {"low": 50, "high": 70}
    api.stream("P-001", 3, NORMAL)                                    # HR ~76 > custom 70, NEWS2 still 0
    alerts = api.get("/api/alerts").json()
    assert alerts and alerts[0]["source"] == "threshold" and "HR" in alerts[0]["title"]
    assert any("Alert thresholds updated" in e["text"] for e in api.get("/api/audit").json())
    assert make_api().get("/api/patients/P-001/thresholds").json()["hr"] == {"low": 50, "high": 70}


# ── R11 architecture: model card and health ─────────────────────────────────
def test_r11_model_card_and_health(api):
    card = api.get("/api/model").json()
    assert card["deployment_policy"]["name"] and card["critical_threshold_tau"] is not None
    assert card["data_source"]["dataset"] == "tarekmasryo/hospital-deterioration-dataset"
    h = api.c.get("/api/health").json()
    assert h["status"] == "ok" and h["patients"] == 5 and card["selected_model"] in h["model"]


def test_r05_jwt_never_written_to_server_logs():
    import logging

    from app.main import RedactTokens
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" [accepted]',
                            ("127.0.0.1:5000", "/ws/vitals?token=eyJhbGciOi.payload.sig"), None)
    RedactTokens().filter(rec)
    assert "eyJ" not in rec.getMessage() and "token=[redacted]" in rec.getMessage()
