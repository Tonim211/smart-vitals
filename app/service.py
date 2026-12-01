"""MonitoringService — ties the streaming pipeline, model, alert engine, persistence and audit together.

Thread-safe: MQTT callbacks, HTTP device ingest and clinician actions all go through one re-entrant
lock, so per-patient state is never mutated concurrently. Events (readings, alerts, audit entries,
threshold changes) are published to listeners — the WebSocket manager routes each one only to the
clinician assigned to that patient (R4, R5).

Time: the *stream clock* is the latest sensor timestamp seen. Episode closing, late-packet windows and
auto-escalation run on it, so an accelerated demo behaves exactly like real time.
"""
from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db import Alert, AuditLog, Clinician, Patient, Reading, Threshold
from app.stream import SHORT, ModelBundle, PatientStream, smoothed_news2, to_utc_naive
from src.labelling import label_from_news2, news2
from src.schema import GLUCOSE_COL, LABELS, VITAL_COLS

log = logging.getLogger("smartvitals.service")
LONG = {v: k for k, v in SHORT.items()}
EPISODE_CLOSE_RUN = 10
THRESHOLD_CLOSE_RUN = 5
LATE_ALERT_WINDOW = timedelta(minutes=15)
ESCALATION_TEAM = "Critical Care Outreach Team"
THRESHOLD_KEYS = ["hr", "spo2", "rr", "sbp", "temp"]
DEFAULT_THRESHOLDS = {"hr": (50, 110), "spo2": (94, None), "rr": (10, 22), "sbp": (100, 180), "temp": (35.5, 38.5), "glu": (4.0, 14.0)}
PLAUSIBLE_SHORT = {"hr": (20, 250), "spo2": (50, 100), "rr": (3, 70), "sbp": (50, 260), "temp": (30, 43), "glu": (1, 35)}
UNITS = {"hr": "bpm", "spo2": "%", "rr": "br/min", "sbp": "mmHg", "temp": "°C", "glu": "mmol/L"}
LABEL = {"hr": "HR", "spo2": "SpO₂", "rr": "RR", "sbp": "SBP", "temp": "Temp", "glu": "Glucose"}


def epoch_ms(dt: datetime | None) -> int | None:
    return None if dt is None else int(pd.Timestamp(dt, tz="UTC").value // 1_000_000)


def fmt(k: str, v) -> str:
    return "—" if v is None else (f"{v:.1f}" if k in ("temp", "glu") else f"{round(v)}")


@dataclass
class PatientState:
    patient: dict
    clinician_id: str
    thresholds: dict
    clinical_id: str | None = None
    run_calm: int = 0
    thr: dict = field(default_factory=dict)
    missing_now: set = field(default_factory=set)
    frozen_now: set = field(default_factory=set)


class MonitoringService:
    def __init__(self, settings, Session, bundle: ModelBundle | None):
        self.settings = settings
        self.Session = Session
        self.bundle = bundle
        self.lock = threading.RLock()
        self.streams: dict[str, PatientStream] = {}
        self.state: dict[str, PatientState] = {}
        self.clock: datetime | None = None
        self.listeners: list[Callable[[dict], None]] = []
        self.stats = Counter()
        self._alert_seq = 0

    # ── lifecycle ────────────────────────────────────────────────────────────
    def warm_start(self) -> None:
        """Rebuild in-memory state from the database (restart-safe)."""
        with self.lock, self.Session() as db:
            self._alert_seq = max([int(i[4:]) for (i,) in db.execute(select(Alert.id))] or [0])
            self.clock = db.scalar(select(func.max(Reading.ts)))
            for p in db.scalars(select(Patient)):
                th = {k: {"low": lo, "high": hi} for k, (lo, hi) in DEFAULT_THRESHOLDS.items()
                      if k != "glu" or p.diabetic}
                for t in db.scalars(select(Threshold).where(Threshold.patient_id == p.id)):
                    th[t.vital] = {"low": t.low, "high": t.high}
                st = PatientState(patient=self._patient_dict(p), clinician_id=p.clinician_id, thresholds=th)
                stream = PatientStream(p.id, p.diabetic)
                since = self.clock - timedelta(minutes=95) if self.clock else datetime(1970, 1, 1)
                rows = db.scalars(select(Reading).where(Reading.patient_id == p.id, Reading.ts >= since).order_by(Reading.ts)).all()
                for r in rows:
                    stream.seen[r.msg_id] = None
                    stream.add({"timestamp": r.ts, **{c: getattr(r, c) for c in VITAL_COLS + [GLUCOSE_COL]},
                                "on_oxygen": r.on_oxygen, "avpu": r.avpu})
                    stream.max_ts = r.ts if stream.max_ts is None else max(stream.max_ts, r.ts)
                for a in db.scalars(select(Alert).where(Alert.patient_id == p.id, Alert.status == "active")):
                    if a.source == "classifier":
                        st.clinical_id = a.id
                    else:
                        key = a.title.split("— ")[-1].split(" ")[0]
                        k = next((s for s, lab in LABEL.items() if lab == key), None)
                        if k:
                            st.thr[k] = {"active": True, "alert_id": a.id, "run": 0}
                self.state[p.id] = st
                self.streams[p.id] = stream
        log.info("Warm start: %d patients, clock=%s", len(self.state), self.clock)

    @staticmethod
    def _patient_dict(p: Patient) -> dict:
        return {"id": p.id, "name": p.name, "age": p.age, "sex": p.sex, "room": p.room, "ward": p.ward,
                "diagnosis": p.diagnosis, "comorbidities": p.comorbidities, "diabetic": p.diabetic,
                "on_oxygen": p.on_oxygen, "clinician_id": p.clinician_id, "synthetic": p.synthetic}

    def _emit(self, events: list[dict]) -> None:
        for ev in events:
            for fn in list(self.listeners):
                try:
                    fn(ev)
                except Exception:                         # a broken listener must never stop ingestion
                    log.exception("listener failed")

    # ── audit ────────────────────────────────────────────────────────────────
    def _audit(self, db, events, type_, text, actor="System", patient_id=None, level="info", ts=None):
        e = AuditLog(ts=ts or self.clock or datetime.utcnow(), logged_at=datetime.utcnow(), type=type_, level=level,
                     patient_id=patient_id, actor=actor, text=text)
        db.add(e)
        db.flush()
        events.append({"type": "audit", "patient_id": patient_id, "data": audit_dto(e)})
        return e

    def audit(self, type_, text, actor="System", patient_id=None, level="info"):
        events = []
        with self.lock, self.Session() as db:
            self._audit(db, events, type_, text, actor, patient_id, level, ts=self.clock or datetime.utcnow())
            db.commit()
        self._emit(events)

    # ── ingestion (R2 → R9 → R3 → R4/R10 → R6) ──────────────────────────────
    def ingest(self, payload: dict, source: str = "mqtt") -> dict:
        try:
            pid = str(payload["patientId"] if "patientId" in payload else payload["patient_id"])
            pkt = {
                "patient_id": pid,
                "msg_id": str(payload.get("msgId") or payload.get("msg_id")),
                "device_id": str(payload.get("deviceId") or payload.get("device_id") or ""),
                "ts": to_utc_naive(payload.get("ts") or payload.get("timestamp")),
                **{c: payload.get(c, payload.get(SHORT[c])) for c in VITAL_COLS + [GLUCOSE_COL]},
                "on_oxygen": bool(payload.get("on_oxygen", payload.get("o2", False))),
                "avpu": str(payload.get("avpu") or "A")[:1].upper(),
            }
            if pkt["msg_id"] in ("None", ""):
                raise KeyError("msgId")
        except (KeyError, TypeError, ValueError) as exc:
            self.stats["malformed"] += 1
            return {"status": "malformed", "error": str(exc)}
        backfill = bool(payload.get("backfill"))
        events: list[dict] = []
        with self.lock:
            st, stream = self.state.get(pid), self.streams.get(pid)
            if st is None:
                self.stats["unknown_patient"] += 1
                return {"status": "unknown_patient"}
            c = stream.clean(pkt)
            self.stats["received"] += 1
            with self.Session() as db:
                if c.duplicate:
                    self.stats["duplicates"] += 1
                    self._audit(db, events, "quality", f"Duplicate {pkt['msg_id']} dropped (idempotent)", "Pipeline", pid, "quality", pkt["ts"])
                    db.commit()
                    self._emit(events)
                    return {"status": "duplicate"}
                if not c.late:
                    self.clock = pkt["ts"] if self.clock is None else max(self.clock, pkt["ts"])
                row = {"timestamp": pkt["ts"], **c.values, "on_oxygen": pkt["on_oxygen"], "avpu": pkt["avpu"]}
                i = stream.add(row)
                df = stream.frame()
                n2 = news2(df.iloc[[i]])
                sub = {k[2:]: (None if pd.isna(v) else int(v)) for k, v in n2.iloc[0].items() if k.startswith("s_")}
                if self.bundle is not None:
                    cls = self.bundle.classify(df, i, explain=self.settings.attribution and not backfill)
                    version = self.bundle.version
                else:                                                 # degraded mode: transparent rule only
                    rule = label_from_news2(smoothed_news2(df, i)).iloc[0]
                    cls = {"model": rule, "rule": rule, "final": rule, "p_critical": None}
                    version = "NEWS2 rule only (model unavailable)"
                r = Reading(patient_id=pid, msg_id=pkt["msg_id"], device_id=pkt["device_id"], ts=pkt["ts"], received_at=datetime.utcnow(),
                            **{k: c.values[k] for k in VITAL_COLS + [GLUCOSE_COL]}, on_oxygen=pkt["on_oxygen"], avpu=pkt["avpu"],
                            news2=int(n2["news2"].iloc[0]), news2_partial=bool(n2["news2_partial"].iloc[0]), news2_sub=sub,
                            cls_model=cls["model"], cls_rule=cls["rule"], cls_final=cls["final"], p_critical=cls.get("p_critical"),
                            attribution=cls.get("attribution"), model_version=version, source=source,
                            flags={"late": c.late, "frozen": c.frozen, "rejected": c.rejected, "missing": c.missing, "backfill": backfill})
                db.add(r)
                try:
                    db.flush()
                except IntegrityError:                               # duplicate across a restart: DB constraint is the backstop
                    db.rollback()
                    del stream.buffer[i]
                    self.stats["duplicates"] += 1
                    return {"status": "duplicate"}
                self._quality_audit(db, events, st, r, c)
                age = (self.clock - r.ts) if self.clock else timedelta(0)
                if not (c.late and age > LATE_ALERT_WINDOW):
                    self._evaluate(db, events, st, r, c, backfill)
                self._check_escalations(db, events)
                db.commit()
                events.insert(0, {"type": "reading", "patient_id": pid, "data": reading_dto(r)})
                self.stats["accepted"] += 1
        self._emit(events)
        return {"status": "accepted", "class": cls["final"], "late": c.late, "news2": r.news2}

    def _quality_audit(self, db, events, st, r, c):
        pid, ts = st.patient["id"], r.ts
        if c.rejected:
            txt = ", ".join(f"{LABEL.get(SHORT[x['key']], x['key'])} {x['value']:g}" for x in c.rejected)
            self._audit(db, events, "quality", f"Implausible value rejected: {txt} — not scored, no clinical alert", "Pipeline", pid, "quality", ts)
        if c.late:
            self._audit(db, events, "quality", f"Late packet {r.msg_id} (sensor time {ts:%H:%M}) re-ordered into history", "Pipeline", pid, "quality", self.clock)
        for k in set(c.missing) - st.missing_now:
            self._audit(db, events, "quality", f"{LABEL.get(SHORT[k], k)} signal lost — parameter excluded, NEWS2 marked partial", "Pipeline", pid, "quality", ts)
        for k in st.missing_now - set(c.missing):
            self._audit(db, events, "quality", f"{LABEL.get(SHORT[k], k)} signal restored", "Pipeline", pid, "info", ts)
        st.missing_now = set(c.missing)
        if not c.late:
            for k in set(c.frozen) - st.frozen_now:
                self._audit(db, events, "quality", f"Possible frozen sensor: {LABEL.get(SHORT[k], k)} unchanged for 6 min — excluded from scoring, check device", "Pipeline", pid, "quality", ts)
            st.frozen_now = set(c.frozen)

    # ── alert engine (R4, R10, alarm-fatigue control) ───────────────────────
    def _evaluate(self, db, events, st, r: Reading, c, backfill: bool):
        rank = {"warning": 1, "critical": 2}
        sev = {"Critical": "critical", "Warning": "warning"}.get(r.cls_final)
        clin = db.get(Alert, st.clinical_id) if st.clinical_id else None
        if clin is not None and clin.status != "active":
            clin = None
        if c.late:                                    # a late packet may raise/extend, never close
            if sev and clin and rank[sev] > rank[clin.severity]:
                self._resolve(db, events, clin, r.ts, "Superseded by Critical")
                clin = None
            if sev and clin and rank[sev] == rank[clin.severity]:
                self._bump(events, clin, r)
            elif sev and not clin:
                clin = self._open_clinical(db, events, st, sev, r, backfill)
            st.clinical_id = clin.id if clin else None
            return
        if sev and clin and rank[sev] > rank[clin.severity]:
            self._resolve(db, events, clin, r.ts, "Superseded by Critical")
            clin = None
        if sev and clin and rank[sev] == rank[clin.severity]:
            self._bump(events, clin, r)
            st.run_calm = 0
        elif sev and not clin:
            clin = self._open_clinical(db, events, st, sev, r, backfill)
            st.run_calm = 0
        elif clin:
            st.run_calm += 1
            if st.run_calm >= EPISODE_CLOSE_RUN:
                self._resolve(db, events, clin, r.ts, "Recovered — episode closed")
                clin = self._open_clinical(db, events, st, sev, r, backfill) if sev else None
                st.run_calm = 0
        st.clinical_id = clin.id if clin else None

        # per-patient thresholds (R10); frozen/rejected values are already None
        vals = {k: getattr(r, LONG[k]) for k in st.thresholds}
        for k, th in st.thresholds.items():
            v = vals.get(k)
            if v is None:
                continue
            v = round(v, 1) if k in ("temp", "glu") else round(v)
            below = th["low"] is not None and v < th["low"]
            above = th["high"] is not None and v > th["high"]
            te = st.thr.setdefault(k, {"active": False, "alert_id": None, "run": 0})
            if below or above:
                te["run"] = 0
                if te["active"]:
                    a = db.get(Alert, te["alert_id"]) if te["alert_id"] else None
                    if a is not None and a.status == "active":
                        self._bump(events, a, r)
                    continue
                te["active"] = True
                text = f"{LABEL[k]} {fmt(k, v)} {'<' if below else '>'} {fmt(k, th['low'] if below else th['high'])} {UNITS[k]}"
                if clin is not None:                  # grouped into the open clinical episode
                    if not any(b["key"] == k for b in clin.breaches):
                        clin.breaches = [*clin.breaches, {"key": k, "text": text, "ts": epoch_ms(r.ts)}]
                        events.append({"type": "alert", "patient_id": clin.patient_id, "data": alert_dto(clin)})
                    te["alert_id"] = None
                else:
                    a = self._open(db, events, st, "warning", "threshold", f"Threshold breach — {text}", r, backfill)
                    te["alert_id"] = a.id
            elif te["active"]:
                te["run"] += 1
                if te["run"] >= THRESHOLD_CLOSE_RUN:
                    te["active"] = False
                    a = db.get(Alert, te["alert_id"]) if te["alert_id"] else None
                    if a is not None and a.status == "active":
                        self._resolve(db, events, a, r.ts, "Back within custom limits")
                    te["alert_id"] = None

    def _open_clinical(self, db, events, st, sev, r, backfill):
        risk = f" · deterioration risk {r.p_critical:.0%}" if r.p_critical is not None else ""
        title = f"{'Critical' if sev == 'critical' else 'Warning'}{risk} · NEWS2 {r.news2}{'+' if r.news2_partial else ''}"
        return self._open(db, events, st, sev, "classifier", title, r, backfill)

    def _open(self, db, events, st, severity, source, title, r: Reading, backfill):
        self._alert_seq += 1
        vit = vitals_short(r)
        expl = r.attribution or {"method": "NEWS2 sub-scores", "by_vital": {k: v for k, v in (r.news2_sub or {}).items() if v}}
        a = Alert(id=f"ALR-{self._alert_seq:05d}", patient_id=r.patient_id, clinician_id=st.clinician_id, severity=severity,
                  source=source, title=title, ts=r.ts, raised_at=self.clock or r.ts, last_ts=r.ts, count=1, vitals=vit, latest=vit,
                  news2=r.news2, late=bool(r.flags.get("late")), breaches=[], explanation=expl, status="active")
        db.add(a)
        db.flush()
        clin = db.get(Clinician, st.clinician_id)
        self._audit(db, events, "alert", f"{title}{' (late packet)' if a.late else ''} · {vitals_line(vit)} → routed to {clin.name if clin else 'unassigned'}",
                    "Alert engine", r.patient_id, severity, r.ts)
        events.append({"type": "alert", "patient_id": r.patient_id, "data": alert_dto(a), "created": True, "backfill": backfill})
        return a

    def _bump(self, events, a: Alert, r: Reading):
        a.count += 1
        a.last_ts = max(a.last_ts, r.ts)
        a.latest = vitals_short(r)
        a.news2 = max(a.news2, r.news2)
        if a.count % 5 == 0:                          # throttle update traffic; counts stay exact in the DB
            events.append({"type": "alert", "patient_id": a.patient_id, "data": alert_dto(a)})

    def _resolve(self, db, events, a: Alert, ts, why):
        a.status, a.resolved_ts, a.resolution = "resolved", ts, why
        self._audit(db, events, "alert", f"{a.id} resolved — {why} ({a.count} readings in episode)", "Alert engine", a.patient_id, "info", ts)
        events.append({"type": "alert", "patient_id": a.patient_id, "data": alert_dto(a)})

    def _check_escalations(self, db, events):
        if self.clock is None:
            return
        limit = self.clock - timedelta(minutes=self.settings.escalate_after_min)
        for a in db.scalars(select(Alert).where(Alert.status == "active", Alert.acked.is_(False), Alert.escalated.is_(False),
                                                Alert.severity == "critical", Alert.raised_at <= limit)):
            a.escalated, a.auto_escalated, a.escalated_to, a.escalated_ts = True, True, ESCALATION_TEAM, self.clock
            self._audit(db, events, "escalate", f"{a.id} unacknowledged for {self.settings.escalate_after_min} min → auto-escalated to {ESCALATION_TEAM}",
                        "Alert engine", a.patient_id, "critical", self.clock)
            events.append({"type": "alert", "patient_id": a.patient_id, "data": alert_dto(a)})

    # ── clinician actions (RBAC is enforced by the API before these are called) ──
    def acknowledge(self, alert_id: str, clinician) -> dict | None:
        events = []
        with self.lock, self.Session() as db:
            a = db.get(Alert, alert_id)
            if a is None:
                return None
            if not a.acked:
                a.acked, a.ack_by, a.ack_ts = True, clinician.name, self.clock or datetime.utcnow()
                self._audit(db, events, "ack", f"{a.id} acknowledged", clinician.name, a.patient_id)
                events.append({"type": "alert", "patient_id": a.patient_id, "data": alert_dto(a)})
            db.commit()
            dto = alert_dto(a)
        self._emit(events)
        return dto

    def escalate(self, alert_id: str, clinician, to: str = ESCALATION_TEAM) -> dict | None:
        events = []
        with self.lock, self.Session() as db:
            a = db.get(Alert, alert_id)
            if a is None:
                return None
            a.escalated, a.auto_escalated, a.escalated_to, a.escalated_ts = True, False, to, self.clock or datetime.utcnow()
            self._audit(db, events, "escalate", f"{a.id} escalated to {to}", clinician.name, a.patient_id, "warning")
            events.append({"type": "alert", "patient_id": a.patient_id, "data": alert_dto(a)})
            db.commit()
            dto = alert_dto(a)
        self._emit(events)
        return dto

    def set_thresholds(self, pid: str, new: dict, clinician) -> dict:
        """Validate and persist per-patient limits (R10). Raises ValueError with a readable message."""
        st = self.state[pid]
        allowed = set(st.thresholds)
        clean = {}
        for k, lim in new.items():
            if k not in allowed:
                raise ValueError(f"Unknown or not applicable vital '{k}'")
            lo, hi = lim.get("low"), lim.get("high")
            plo, phi = PLAUSIBLE_SHORT[k]
            for v in (lo, hi):
                if v is not None and not (plo <= v <= phi):
                    raise ValueError(f"{LABEL[k]}: {v} is outside the plausible range {plo}–{phi}")
            if lo is not None and hi is not None and lo >= hi:
                raise ValueError(f"{LABEL[k]}: low limit must be below high limit")
            clean[k] = {"low": lo, "high": hi}
        events = []
        with self.lock, self.Session() as db:
            changes = []
            for k, lim in clean.items():
                if lim != st.thresholds.get(k):
                    changes.append(f"{LABEL[k]} {lim['low'] if lim['low'] is not None else '–'}–{lim['high'] if lim['high'] is not None else '–'}")
                row = db.get(Threshold, (pid, k)) or Threshold(patient_id=pid, vital=k)
                row.low, row.high, row.updated_by, row.updated_at = lim["low"], lim["high"], clinician.name, datetime.utcnow()
                db.add(row)
                st.thresholds[k] = lim
            st.thr = {}
            self._audit(db, events, "threshold", f"Alert thresholds updated: {', '.join(changes)}" if changes else "Alert thresholds saved (no change)",
                        clinician.name, pid)
            db.commit()
        events.append({"type": "thresholds", "patient_id": pid, "data": {"patientId": pid, "thresholds": dict(st.thresholds)}})
        self._emit(events)
        return dict(st.thresholds)

    # ── derived views ────────────────────────────────────────────────────────
    def risk_tier(self, pid: str) -> dict:
        """R1: median of the last 60 min of classifications, raised immediately by an open episode, +1 for frailty."""
        st = self.state[pid]
        with self.lock, self.Session() as db:
            since = (self.clock or datetime.utcnow()) - timedelta(minutes=60)
            labels = db.scalars(select(Reading.cls_final).where(Reading.patient_id == pid, Reading.ts > since)).all()
        ranks = sorted(LABELS.index(lab) + 1 for lab in labels if lab in LABELS)
        med = ranks[len(ranks) // 2] if ranks else 1
        with self.Session() as db:
            clin = db.get(Alert, st.clinical_id) if st.clinical_id else None
        ep = clin.severity if clin is not None and clin.status == "active" else None
        ep_rank = {"critical": 3, "warning": 2}.get(ep, 1)
        p = st.patient
        frail = p["age"] >= 75 or len(p["comorbidities"]) >= 3
        tier = min(3, max(med, ep_rank) + (1 if frail else 0))
        why = [f"60-min median classification: {LABELS[med - 1]}"]
        if ep_rank > med:
            why.append(f"open {ep} episode")
        if frail:
            why.append("+1 for frailty (age ≥ 75 or ≥ 3 comorbidities)")
        status = {"critical": "Critical", "warning": "Warning"}.get(ep, "Normal")
        return {"tier": ["Low", "Medium", "High"][tier - 1], "reason": " · ".join(why), "status": status}


# ── DTOs (wire format shared with the dashboard) ────────────────────────────
def vitals_short(r: Reading) -> dict:
    return {SHORT[c]: (None if getattr(r, c) is None else round(getattr(r, c), 1)) for c in VITAL_COLS + [GLUCOSE_COL]}


def vitals_line(v: dict) -> str:
    return (f"HR {fmt('hr', v.get('hr'))} · SpO₂ {fmt('spo2', v.get('spo2'))}% · RR {fmt('rr', v.get('rr'))} · "
            f"BP {fmt('sbp', v.get('sbp'))}/{fmt('sbp', v.get('dbp'))} · T {fmt('temp', v.get('temp'))} °C")


def reading_dto(r: Reading) -> dict:
    f = r.flags or {}
    attr = r.attribution or {}
    return {
        "msgId": r.msg_id, "patientId": r.patient_id, "deviceId": r.device_id, "ts": epoch_ms(r.ts), "seq": r.id,
        **vitals_short(r), "o2": r.on_oxygen, "avpu": r.avpu, "news2": r.news2, "news2Partial": r.news2_partial,
        "flags": {"late": bool(f.get("late")), "frozen": [SHORT[c] for c in f.get("frozen", [])],
                  "rejected": [{"key": SHORT.get(x["key"], x["key"]), "value": x["value"]} for x in f.get("rejected", [])],
                  "missing": [SHORT[c] for c in f.get("missing", [])]},
        "prediction": {"label": r.cls_final, "model": r.model_version, "modelLabel": r.cls_model, "ruleLabel": r.cls_rule,
                       "pCritical": r.p_critical, "attribution": attr.get("by_vital"), "method": attr.get("method")},
    }


def alert_dto(a: Alert) -> dict:
    return {
        "id": a.id, "patientId": a.patient_id, "clinicianId": a.clinician_id, "severity": a.severity, "source": a.source,
        "title": a.title, "ts": epoch_ms(a.ts), "raisedAt": epoch_ms(a.raised_at), "lastTs": epoch_ms(a.last_ts), "count": a.count,
        "vitals": a.vitals, "latest": a.latest, "news2": a.news2, "late": a.late, "breaches": a.breaches or [],
        "explanation": a.explanation, "status": a.status, "resolvedTs": epoch_ms(a.resolved_ts), "resolution": a.resolution,
        "acked": a.acked, "ackBy": a.ack_by, "ackTs": epoch_ms(a.ack_ts), "escalated": a.escalated, "escalatedTo": a.escalated_to,
        "escalatedTs": epoch_ms(a.escalated_ts), "autoEscalated": a.auto_escalated,
    }


def audit_dto(e: AuditLog) -> dict:
    return {"id": f"EVT-{e.id}", "ts": epoch_ms(e.ts), "type": e.type, "level": e.level, "patientId": e.patient_id,
            "actor": e.actor, "text": e.text}
