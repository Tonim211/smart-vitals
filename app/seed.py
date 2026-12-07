"""Seed the demo ward (synthetic people only, R7). Patients are numbered, never named; IDs match the dashboard."""
from __future__ import annotations

import logging

from sqlalchemy import select

from app.db import Clinician, Patient
from app.security import hash_password, verify_password

log = logging.getLogger("smartvitals.seed")

CLINICIANS = [
    {"id": "CLN-101", "username": "tonim", "name": "Dr Tonim", "title": "Consultant · Cardiology", "ward": "Ward 4 — Cardiology"},
    {"id": "CLN-102", "username": "tom.whitfield", "name": "Dr Tom Whitfield", "title": "Registrar · Respiratory", "ward": "Ward 2 — Respiratory"},
]
PATIENTS = [
    {"id": "P-001", "name": "Patient 1", "age": 72, "sex": "Female", "room": "Bed 1", "ward": "Ward 4", "diagnosis": "Paroxysmal atrial fibrillation",
     "comorbidities": ["Hypertension"], "diabetic": False, "on_oxygen": False, "clinician_id": "CLN-101"},
    {"id": "P-002", "name": "Patient 2", "age": 64, "sex": "Male", "room": "Bed 2", "ward": "Ward 4", "diagnosis": "Hypertensive heart disease",
     "comorbidities": ["Type 2 diabetes", "Hypertension"], "diabetic": True, "on_oxygen": False, "clinician_id": "CLN-101"},
    {"id": "P-003", "name": "Patient 3", "age": 79, "sex": "Male", "room": "Bed 3", "ward": "Ward 4", "diagnosis": "Community-acquired pneumonia",
     "comorbidities": ["COPD (mild)", "Hypertension"], "diabetic": False, "on_oxygen": True, "clinician_id": "CLN-101"},
    {"id": "P-004", "name": "Patient 4", "age": 58, "sex": "Female", "room": "Bed 4", "ward": "Ward 2", "diagnosis": "Acute asthma (resolving)",
     "comorbidities": ["Asthma"], "diabetic": False, "on_oxygen": False, "clinician_id": "CLN-102"},
    {"id": "P-005", "name": "Patient 5", "age": 71, "sex": "Male", "room": "Bed 5", "ward": "Ward 2", "diagnosis": "Decompensated heart failure",
     "comorbidities": ["Heart failure", "Type 2 diabetes", "CKD stage 3"], "diabetic": True, "on_oxygen": False, "clinician_id": "CLN-102"},
]


def seed(Session, demo_password: str) -> None:
    """Idempotent: inserts the demo clinicians/patients if missing. Existing demo accounts are kept in step with
    this file and with SV_DEMO_PASSWORD, so renaming an account or changing the password in .env works on an
    existing database (e.g. the Docker volume) without wiping its readings, alerts and audit trail."""
    with Session() as db:
        created = 0
        for c in CLINICIANS:
            row = db.get(Clinician, c["id"])
            if row is None:
                db.add(Clinician(**c, role="clinician", password_hash=hash_password(demo_password)))
                created += 1
                continue
            for k, v in c.items():
                if getattr(row, k) != v:
                    setattr(row, k, v)
            if not verify_password(demo_password, row.password_hash):
                row.password_hash = hash_password(demo_password)
                log.info("Demo password updated for %s", c["username"])
        db.flush()
        for p in PATIENTS:
            if db.get(Patient, p["id"]) is None:
                db.add(Patient(**p, synthetic=True))
                created += 1
        db.commit()
        if created:
            log.info("Seeded %d synthetic demo records", created)
        users = db.scalars(select(Clinician.username)).all()
        log.info("Demo clinicians: %s (password from SV_DEMO_PASSWORD)", ", ".join(users))
