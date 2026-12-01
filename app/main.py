"""Smart Vitals API — FastAPI application (R2–R11).

Run locally:   uvicorn app.main:app --reload            (MQTT broker on localhost:1883 optional)
OpenAPI docs:  http://localhost:8000/docs
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Literal

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select

from app.config import Settings
from app.db import Alert, AuditLog, Clinician, Patient, Reading, make_engine, make_session_factory
from app.realtime import ConnectionManager, MqttConsumer
from app.security import create_token, decode_token, device_key_ok, verify_password
from app.seed import seed
from app.service import MonitoringService, alert_dto, audit_dto, reading_dto
from app.stream import ModelBundle

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class RedactTokens(logging.Filter):
    """Browsers cannot set headers on a WebSocket, so the JWT travels in the query string (?token=…).
    Server logs must never contain it: this filter masks it in uvicorn's access and connection logs."""
    PATTERN = re.compile(r"(token=)[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self.PATTERN.sub(r"\1[redacted]", record.msg)
        if record.args:
            record.args = tuple(self.PATTERN.sub(r"\1[redacted]", a) if isinstance(a, str) else a for a in record.args)
        return True


for _name in ("uvicorn.access", "uvicorn.error"):
    logging.getLogger(_name).addFilter(RedactTokens())
log = logging.getLogger("smartvitals.api")
FAULTS = Literal["dropout", "delayed", "frozen", "impossible", "duplicate", "acute"]


class Limits(BaseModel):
    low: float | None = None
    high: float | None = None


class FaultBody(BaseModel):
    patientId: str
    type: FAULTS


class EscalateBody(BaseModel):
    to: str | None = None


class LoginGuard:
    """Brute-force protection: 5 failed logins per username within 5 minutes → 429 for the rest of the window."""

    def __init__(self, limit: int = 5, window_s: int = 300):
        self.limit, self.window = limit, window_s
        self.fails: dict[str, deque] = defaultdict(deque)

    def blocked(self, user: str) -> bool:
        q = self.fails[user]
        while q and q[0] < time.time() - self.window:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, user: str) -> None:
        self.fails[user].append(time.time())

    def reset(self, user: str) -> None:
        self.fails.pop(user, None)


def create_app(settings: Settings | None = None, start_mqtt: bool | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.database_url)
    Session = make_session_factory(engine)
    if settings.env != "production":
        seed(Session, settings.demo_password)
    try:
        bundle = ModelBundle(settings.model_dir)
    except FileNotFoundError:
        bundle = None
        log.warning("No trained model in %s — running in rule-only mode (run python -m src.train)", settings.model_dir)
    service = MonitoringService(settings, Session, bundle)
    service.warm_start()
    manager = ConnectionManager()
    service.listeners.append(manager.publish)
    mqtt = MqttConsumer(settings, service) if (settings.mqtt_enabled if start_mqtt is None else start_mqtt) else None
    guard = LoginGuard()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        manager.bind(asyncio.get_running_loop())
        if mqtt:
            mqtt.start()
        service.audit("system", f"API started · model: {bundle.version if bundle else 'rule-only'}")
        yield
        if mqtt:
            mqtt.stop()

    app = FastAPI(title="Smart Vitals API", version="1.0.0", lifespan=lifespan,
                  description="MedLink Community Health Trust · CMS22301 · all data synthetic")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"])
    app.state.service, app.state.manager, app.state.mqtt, app.state.settings = service, manager, mqtt, settings

    oauth2 = OAuth2PasswordBearer(tokenUrl="/api/auth/token")

    def patients_of(db, clinician_id: str) -> list[str]:
        return list(db.scalars(select(Patient.id).where(Patient.clinician_id == clinician_id).order_by(Patient.id)))

    def clinician_from_token(token: str) -> Clinician:
        try:
            claims = decode_token(token, settings.secret_key)
        except jwt.PyJWTError:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
        with Session() as db:
            c = db.get(Clinician, claims["sub"])
            if c is None or not c.active:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown clinician", headers={"WWW-Authenticate": "Bearer"})
            c.patient_ids = patients_of(db, c.id)
            return c

    def current(token: str = Depends(oauth2)) -> Clinician:
        return clinician_from_token(token)

    def require_patient(pid: str, clin: Clinician) -> None:
        """R5: a clinician may only read or act on their own assigned patients."""
        if pid not in clin.patient_ids:
            service.audit("access", f"403 Forbidden — {pid} is not assigned to {clin.name}", clin.name, pid, "warning")
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Patient not assigned to you")

    def clinician_dto(c: Clinician) -> dict:
        return {"id": c.id, "name": c.name, "title": c.title, "ward": c.ward, "role": c.role, "patients": c.patient_ids}

    # ── auth ────────────────────────────────────────────────────────────────
    @app.post("/api/auth/token", tags=["auth"])
    def login(form: OAuth2PasswordRequestForm = Depends()):
        user = form.username.strip().lower()
        if guard.blocked(user):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts — try again later")
        with Session() as db:
            c = db.scalar(select(Clinician).where(Clinician.username == user))
            ok = c is not None and c.active and verify_password(form.password, c.password_hash)
            if not ok:
                guard.fail(user)
                service.audit("auth", f"Failed sign-in for '{user[:40]}'", "Auth", None, "warning")
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect username or password", headers={"WWW-Authenticate": "Bearer"})
            guard.reset(user)
            c.patient_ids = patients_of(db, c.id)
            token, exp = create_token(c.id, c.role, settings.secret_key, settings.token_minutes)
        service.audit("auth", f"{c.name} signed in", c.name)
        return {"access_token": token, "token_type": "bearer", "expires_at": exp.isoformat(), "clinician": clinician_dto(c)}

    @app.get("/api/me", tags=["auth"])
    def me(clin: Clinician = Depends(current)):
        return clinician_dto(clin)

    # ── patients, readings, alerts ──────────────────────────────────────────
    @app.get("/api/patients", tags=["patients"])
    def list_patients(clin: Clinician = Depends(current)):
        out = []
        with Session() as db:
            for pid in clin.patient_ids:
                p = db.get(Patient, pid)
                last = db.scalar(select(Reading).where(Reading.patient_id == pid).order_by(Reading.ts.desc()).limit(1))
                out.append({**service.state[pid].patient, **service.risk_tier(pid), "latest": reading_dto(last) if last else None,
                            "thresholds": service.state[pid].thresholds, "name": p.name})
        return out

    @app.get("/api/patients/{pid}", tags=["patients"])
    def get_patient(pid: str, clin: Clinician = Depends(current)):
        require_patient(pid, clin)
        service.audit("access", f"200 OK — record {pid} opened", clin.name, pid)
        return {**service.state[pid].patient, **service.risk_tier(pid), "thresholds": service.state[pid].thresholds}

    @app.get("/api/patients/{pid}/readings", tags=["patients"])
    def readings(pid: str, minutes: int = Query(360, ge=1, le=1440), clin: Clinician = Depends(current)):
        require_patient(pid, clin)
        end = service.clock
        if end is None:
            return []
        with Session() as db:
            rows = db.scalars(select(Reading).where(Reading.patient_id == pid, Reading.ts > end - timedelta(minutes=minutes))
                              .order_by(Reading.ts)).all()
            return [reading_dto(r) for r in rows]

    @app.get("/api/patients/{pid}/thresholds", tags=["thresholds"])
    def get_thresholds(pid: str, clin: Clinician = Depends(current)):
        require_patient(pid, clin)
        return service.state[pid].thresholds

    @app.put("/api/patients/{pid}/thresholds", tags=["thresholds"])
    def put_thresholds(pid: str, body: dict[str, Limits], clin: Clinician = Depends(current)):
        require_patient(pid, clin)
        try:
            return service.set_thresholds(pid, {k: v.model_dump() for k, v in body.items()}, clin)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.get("/api/alerts", tags=["alerts"])
    def list_alerts(state: Literal["active", "all"] = "all", hours: int = Query(24, ge=1, le=168), clin: Clinician = Depends(current)):
        if service.clock is None:
            return []
        with Session() as db:
            q = select(Alert).where(Alert.patient_id.in_(clin.patient_ids), Alert.ts > service.clock - timedelta(hours=hours))
            if state == "active":
                q = q.where(Alert.status == "active")
            return [alert_dto(a) for a in db.scalars(q.order_by(Alert.ts.desc()))]

    def _alert_for(aid: str, clin: Clinician) -> None:
        with Session() as db:
            a = db.get(Alert, aid)
        if a is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
        require_patient(a.patient_id, clin)

    @app.post("/api/alerts/{aid}/ack", tags=["alerts"])
    def ack(aid: str, clin: Clinician = Depends(current)):
        _alert_for(aid, clin)
        return service.acknowledge(aid, clin)

    @app.post("/api/alerts/{aid}/escalate", tags=["alerts"])
    def escalate(aid: str, body: EscalateBody | None = None, clin: Clinician = Depends(current)):
        _alert_for(aid, clin)
        return service.escalate(aid, clin, (body.to if body and body.to else "Critical Care Outreach Team"))

    @app.get("/api/audit", tags=["audit"])
    def audit(hours: int = Query(24, ge=1, le=168), limit: int = Query(300, le=2000), clin: Clinician = Depends(current)):
        if service.clock is None:
            return []
        with Session() as db:
            rows = db.scalars(select(AuditLog).where(AuditLog.patient_id.in_(clin.patient_ids),
                                                     AuditLog.ts > service.clock - timedelta(hours=hours))
                              .order_by(AuditLog.ts.desc()).limit(limit)).all()
            return [audit_dto(e) for e in rows]

    # ── model card (R3 transparency) ────────────────────────────────────────
    @app.get("/api/model", tags=["model"])
    def model_card(clin: Clinician = Depends(current)):
        if bundle is None:
            return {"mode": "rule-only", "deployment_policy": {"name": "NEWS2 rule on 5-min smoothed vitals (model unavailable)"}}
        m = bundle.meta
        keys = ("selected_model", "critical_threshold_tau", "operating_point", "label_rule", "deployment_policy",
                "test_metrics_deployment_policy", "split_patients", "single_reading_latency_ms", "model_sizes_mb",
                "sklearn_version", "created_utc", "data_source", "n_features")
        data = {k: m.get(k) for k in keys}
        return data

    # ── device ingest over HTTP (gateway fallback when MQTT is unavailable) ─
    @app.post("/api/ingest", tags=["devices"])
    def ingest(payload: dict, x_device_key: str | None = Header(default=None)):
        if not device_key_ok(x_device_key, settings.device_api_key):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid device key")
        res = service.ingest(payload, source="http")
        if res["status"] == "malformed":
            raise HTTPException(422, res.get("error", "malformed reading"))
        if res["status"] == "unknown_patient":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown patient")
        return res

    # ── demo control: fault injection travels over MQTT to the simulator ────
    @app.post("/api/sim/faults", tags=["demo"])
    def inject_fault(body: FaultBody, clin: Clinician = Depends(current)):
        if not settings.sim_control_enabled:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Simulator control disabled")
        require_patient(body.patientId, clin)
        if not (mqtt and mqtt.publish_fault(body.patientId, body.type)):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "MQTT broker not connected")
        service.audit("fault", f"Fault injected for demo: {body.type}", clin.name, body.patientId)
        return {"sent": True}

    @app.get("/api/health", tags=["ops"])
    def health():
        return {"status": "ok", "model": bundle.version if bundle else "rule-only", "mqtt": bool(mqtt and mqtt.connected),
                "streamClock": service.clock.isoformat() if service.clock else None, "stats": dict(service.stats),
                "patients": len(service.state)}

    # ── WebSocket: live readings, alerts, audit for the signed-in clinician only ─
    @app.websocket("/ws/vitals")
    async def ws_vitals(ws: WebSocket, token: str = Query(...)):
        try:
            clin = clinician_from_token(token)
        except HTTPException:
            await ws.close(code=4401)
            return
        conn = await manager.connect(ws, clin.id, set(clin.patient_ids))
        try:
            while True:
                msg = await ws.receive_text()          # keep-alive pings from the client
                if msg == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
        except WebSocketDisconnect:
            pass
        finally:
            manager.disconnect(conn)

    return app


app = None if os.getenv("SV_NO_AUTOAPP") else create_app()
