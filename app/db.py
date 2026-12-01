"""Persistence layer (R6, R10, R5): SQLAlchemy 2 models.

SQLite by default (file in data/, git-ignored); set ``SV_DATABASE_URL`` to a PostgreSQL URL to switch —
the models use only portable column types. All patient and clinician rows are synthetic demo data (R7).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
                        create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Clinician(Base):
    __tablename__ = "clinicians"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)          # e.g. CLN-101
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(String(128), default="")
    ward: Mapped[str] = mapped_column(String(64), default="")
    role: Mapped[str] = mapped_column(String(16), default="clinician")
    password_hash: Mapped[str] = mapped_column(String(128))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)          # e.g. P-001 (synthetic, numbered — no names)
    name: Mapped[str] = mapped_column(String(128))
    age: Mapped[int] = mapped_column(Integer)
    sex: Mapped[str] = mapped_column(String(16))
    room: Mapped[str] = mapped_column(String(16))
    ward: Mapped[str] = mapped_column(String(32))
    diagnosis: Mapped[str] = mapped_column(String(128))
    comorbidities: Mapped[list] = mapped_column(JSON, default=list)
    diabetic: Mapped[bool] = mapped_column(Boolean, default=False)
    on_oxygen: Mapped[bool] = mapped_column(Boolean, default=False)
    clinician_id: Mapped[str] = mapped_column(ForeignKey("clinicians.id"), index=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True)


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (UniqueConstraint("patient_id", "msg_id", name="uq_reading_msg"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    msg_id: Mapped[str] = mapped_column(String(64))
    device_id: Mapped[str] = mapped_column(String(64), default="")
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)             # sensor time (UTC)
    received_at: Mapped[datetime] = mapped_column(DateTime)
    hr_bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    spo2_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    resp_bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    sbp_mmhg: Mapped[float | None] = mapped_column(Float, nullable=True)
    dbp_mmhg: Mapped[float | None] = mapped_column(Float, nullable=True)
    temp_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    glucose_mmol_l: Mapped[float | None] = mapped_column(Float, nullable=True)
    on_oxygen: Mapped[bool] = mapped_column(Boolean, default=False)
    avpu: Mapped[str] = mapped_column(String(1), default="A")
    news2: Mapped[int] = mapped_column(Integer)
    news2_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    news2_sub: Mapped[dict] = mapped_column(JSON, default=dict)
    cls_model: Mapped[str] = mapped_column(String(10))
    cls_rule: Mapped[str] = mapped_column(String(10))
    cls_final: Mapped[str] = mapped_column(String(10), index=True)
    p_critical: Mapped[float | None] = mapped_column(Float, nullable=True)
    attribution: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    flags: Mapped[dict] = mapped_column(JSON, default=dict)               # late / frozen / rejected / missing
    model_version: Mapped[str] = mapped_column(String(64), default="")
    source: Mapped[str] = mapped_column(String(16), default="mqtt")


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)          # ALR-00001
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    clinician_id: Mapped[str] = mapped_column(ForeignKey("clinicians.id"), index=True)
    severity: Mapped[str] = mapped_column(String(10))                      # warning | critical
    source: Mapped[str] = mapped_column(String(12))                        # classifier | threshold
    title: Mapped[str] = mapped_column(String(200))
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)             # sensor time of triggering reading
    raised_at: Mapped[datetime] = mapped_column(DateTime)                  # stream clock when raised
    last_ts: Mapped[datetime] = mapped_column(DateTime)
    count: Mapped[int] = mapped_column(Integer, default=1)
    vitals: Mapped[dict] = mapped_column(JSON)                             # vitals at trigger (R4)
    latest: Mapped[dict] = mapped_column(JSON)
    news2: Mapped[int] = mapped_column(Integer)
    late: Mapped[bool] = mapped_column(Boolean, default=False)
    breaches: Mapped[list] = mapped_column(JSON, default=list)
    explanation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)
    resolved_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(120), nullable=True)
    acked: Mapped[bool] = mapped_column(Boolean, default=False)
    ack_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ack_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalated_to: Mapped[str | None] = mapped_column(String(64), nullable=True)
    escalated_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    auto_escalated: Mapped[bool] = mapped_column(Boolean, default=False)


class Threshold(Base):
    __tablename__ = "thresholds"
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"), primary_key=True)
    vital: Mapped[str] = mapped_column(String(20), primary_key=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_by: Mapped[str] = mapped_column(String(128), default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)              # stream clock
    logged_at: Mapped[datetime] = mapped_column(DateTime)                  # wall clock
    type: Mapped[str] = mapped_column(String(16))                          # alert|ack|escalate|quality|threshold|access|auth|fault|system
    level: Mapped[str] = mapped_column(String(10), default="info")
    patient_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(128))
    text: Mapped[str] = mapped_column(Text)


def make_engine(url: str):
    kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    engine = create_engine(url, future=True, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _):                                       # WAL: readers don't block the ingest writer
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


def make_session_factory(engine):
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False, future=True)
