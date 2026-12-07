/**
 * SmartVitalsDashboard.jsx
 * ---------------------------------------------------------------------------
 * Smart Vitals — Intelligent Patient Monitoring System
 * MedLink Community Health Trust · CMS22301 prototype
 *
 * Single-file React + Tailwind CSS (v4) + lucide-react dashboard. Minimal by design:
 * one monitor screen with status, five vital signs, ECG, trends and the model's reasoning,
 * plus Ward, Alerts, Records and Settings views.
 *
 * DATA PROTECTION (R7): every patient, reading and alert is SYNTHETIC. Patients are numbered
 * (Patient 1–5), never named. No secrets in code: the API URL comes from VITE_SV_API_URL, the
 * offline demo sign-in only knows a salted hash (VITE_SV_DEMO_AUTH), and the JWT is held in memory.
 *
 * Sign-in (R5): the app opens on a clinician sign-in page. Live API = real authentication on the server
 * (bcrypt, JWT, lockout, audit). Offline demo = for the stand-alone prototype, checked against the hash.
 *
 * Classification (R3) uses the TRAINED model in both modes:
 *   • Local (default) — the HistGradientBoosting model trained on simulated patient data (provenance: data/DATA_CARD.md)
 *     runs in the browser from models/smartvitals_model.json (model.js = JavaScript twin of the Python
 *     pipeline; tests/test_model_parity.py checks they agree). Readings come from a seeded simulator.
 *   • Live API — sign in to the FastAPI service. History/alerts/audit over REST, live readings over
 *     ws://<host>/ws/vitals?token=<JWT>; the server runs the same model and is the source of truth.
 *
 *   §1 constants & synthetic ward · §2 NEWS2 · §3 simulator (R2, R9) · §4 engine (R4–R6, R9, R10)
 *   §5 backend session (R5, R11) · §6 UI
 * ---------------------------------------------------------------------------
 */
import React, { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  Activity, ArrowUpRight, Bell, BellRing, Check, CheckCheck, ChevronDown, CircleAlert, CircleCheck, Copy, CopyX, Cpu,
  Database, Download, Droplets, Eye, EyeOff, Gauge, HeartPulse, Info, KeyRound, LayoutGrid, Lock, LogIn, LogOut, MonitorDot, Pause,
  Play, RotateCcw, Save, Settings2, ShieldCheck, Siren, SlidersHorizontal, Snowflake, Thermometer, TimerReset, TriangleAlert, Watch, Wind, WifiOff, X,
} from 'lucide-react';
import MODEL from '../../models/smartvitals_model.json';   // the one exported model (python -m src.train)
import { attribution as modelAttribution, classify as modelClassify } from './model.js';
import { createLoginGuard, verifyDemoPassword } from './auth.js';

/* ════════════════════════════════════════════════════════════════════════
   §1  CONSTANTS & SYNTHETIC WARD
   ════════════════════════════════════════════════════════════════════════ */

const MIN = 60_000;
const HISTORY_MIN = 360;                                   // 6 h of back-filled history
const START_NOW = new Date(2026, 11, 1, 15, 42, 0).getTime();
const EPISODE_CLOSE_RUN = 10;      // consecutive calmer readings that close a clinical episode
const THRESHOLD_CLOSE_RUN = 5;     // in-range readings that close a threshold breach
const DEMO_FIRST_MS = 30_000;                       // demo alerts: first one 30 s after sign-in…
const DEMO_GAP_MS = [120_000, 180_000];            // …then one every 2–3 minutes (real time)
const AUTO_ESCALATE_MIN = 5;       // unacknowledged Critical → auto-escalate (simulated minutes)
const LATE_ALERT_WINDOW_MIN = 15;  // late packets older than this are stored but never page
const FROZEN_RUN = 6;              // identical full-precision values in a row ⇒ suspected frozen sensor
const SCORED = ['hr', 'spo2', 'rr', 'sbp', 'temp'];
const ESCALATION_TEAM = 'Critical Care Outreach Team';
const LS_THRESHOLDS = 'smartvitals.thresholds.v2';
const ENV = (import.meta && import.meta.env) || {};
const DEFAULT_API_URL = ENV.VITE_SV_API_URL || 'http://localhost:8000';
const DEMO_AUTH = ENV.VITE_SV_DEMO_AUTH || '';                  // salted PBKDF2 hash only (python -m app.make_env)
const DEFAULT_USERNAME = 'tonim';                               // pre-filled on the sign-in page; the password never is
const loginGuard = createLoginGuard();
const wsUrlFor = (api) => `${api.replace(/^http/, 'ws').replace(/\/$/, '')}/ws/vitals`;
const RANK = { Normal: 0, Warning: 1, Critical: 2 };
const MODEL_NAME = `${MODEL.family} @ τ ${MODEL.tau}`;

const VITALS = {
  hr:   { label: 'Heart rate',   short: 'HR',      unit: 'bpm',    icon: HeartPulse,  dp: 0, plausible: [20, 250], step: 8 },
  spo2: { label: 'SpO₂',         short: 'SpO₂',    unit: '%',      icon: Droplets,    dp: 0, plausible: [50, 100], step: 2 },
  rr:   { label: 'Respiration',  short: 'RR',      unit: '/min',   icon: Wind,        dp: 0, plausible: [3, 70],   step: 3 },
  sbp:  { label: 'Systolic BP',  short: 'SBP',     unit: 'mmHg',   icon: Gauge,       dp: 0, plausible: [50, 260], step: 10 },
  dbp:  { label: 'Diastolic BP', short: 'DBP',     unit: 'mmHg',   icon: Gauge,       dp: 0, plausible: [20, 160], step: 8 },
  temp: { label: 'Temperature',  short: 'Temp',    unit: '°C',     icon: Thermometer, dp: 1, plausible: [30, 43],  step: 0.5 },
  glu:  { label: 'Glucose',      short: 'Glucose', unit: 'mmol/L', icon: Droplets,    dp: 1, plausible: [1, 35],   step: 2 },
};

const CLINICIANS = [
  { id: 'CLN-101', username: 'tonim', name: 'Dr Tonim', initials: 'DT', title: 'Consultant · Cardiology', ward: 'Ward 4', patients: ['P-001', 'P-002', 'P-003'] },
  { id: 'CLN-102', username: 'tom.whitfield', name: 'Dr Tom Whitfield', initials: 'TW', title: 'Registrar · Respiratory', ward: 'Ward 2', patients: ['P-004', 'P-005'] },
];

/** Synthetic ward — numbered, never named. `sim`: value(t) = base + drift·f(t) + AR(1) noise. */
const PATIENTS = [
  { id: 'P-001', name: 'Patient 1', bed: 'Bed 1', ward: 'Ward 4', age: 72, sex: 'F', note: 'AF, rate-controlled',
    comorbidities: ['Hypertension'], diabetic: false, rhythm: 'sinus', o2: false,
    sim: { seed: 415, base: { hr: 77, spo2: 97.9, rr: 15.4, sbp: 135, dbp: 84, temp: 37.05 }, drift: {}, curve: 1 } },
  { id: 'P-002', name: 'Patient 2', bed: 'Bed 2', ward: 'Ward 4', age: 64, sex: 'M', note: 'Post-angiography, diabetic',
    comorbidities: ['Type 2 diabetes', 'Hypertension'], diabetic: true, rhythm: 'sinus', o2: false,
    sim: { seed: 408, base: { hr: 90, spo2: 96.2, rr: 18.6, sbp: 148, dbp: 90, temp: 37.4, glu: 9.4 },
      drift: { hr: 14, spo2: -2.2, rr: 3.4, sbp: 18, dbp: 9, temp: 0.8, glu: 2.4 }, curve: 2 } },
  { id: 'P-003', name: 'Patient 3', bed: 'Bed 3', ward: 'Ward 4', age: 79, sex: 'M', note: 'Pneumonia, suspected sepsis',
    comorbidities: ['COPD', 'Hypertension'], diabetic: false, rhythm: 'af', o2: true,
    sim: { seed: 402, base: { hr: 88, spo2: 96.6, rr: 17.6, sbp: 126, dbp: 76, temp: 37.5 },
      drift: { hr: 34, spo2: -6, rr: 8, sbp: -30, dbp: -16, temp: 1.7 }, logistic: { t0: 330, k: 16, linear: 0.25 } } },
  { id: 'P-004', name: 'Patient 4', bed: 'Bed 4', ward: 'Ward 2', age: 58, sex: 'F', note: 'Asthma, resolving',
    comorbidities: ['Asthma'], diabetic: false, rhythm: 'sinus', o2: false,
    sim: { seed: 210, base: { hr: 92, spo2: 95.6, rr: 19.4, sbp: 126, dbp: 78, temp: 36.9 }, drift: { hr: -8, spo2: 1.2, rr: -2.6, sbp: -3 }, curve: 1 } },
  { id: 'P-005', name: 'Patient 5', bed: 'Bed 5', ward: 'Ward 2', age: 71, sex: 'M', note: 'Heart failure, diabetic',
    comorbidities: ['Heart failure', 'Type 2 diabetes', 'CKD'], diabetic: true, rhythm: 'sinus', o2: false,
    sim: { seed: 212, base: { hr: 101, spo2: 94.9, rr: 22.2, sbp: 106, dbp: 66, temp: 37.1, glu: 8.6 }, drift: { hr: 3, spo2: -0.4, rr: 0.6, sbp: -2, glu: 0.6 }, curve: 1 } },
];
const PATIENT_BY_ID = Object.fromEntries(PATIENTS.map((p) => [p.id, p]));
const clinicianFor = (pid) => CLINICIANS.find((c) => c.patients.includes(pid));

const DEFAULT_THRESHOLDS = {
  hr: { low: 50, high: 110 }, spo2: { low: 94, high: null }, rr: { low: 10, high: 22 },
  sbp: { low: 100, high: 180 }, temp: { low: 35.5, high: 38.5 }, glu: { low: 4.0, high: 14.0 },
};
const thresholdKeys = (p) => ['hr', 'spo2', 'rr', 'sbp', 'temp', ...(p.diabetic ? ['glu'] : [])];
const defaultThresholdsFor = (p) => Object.fromEntries(thresholdKeys(p).map((k) => [k, { ...DEFAULT_THRESHOLDS[k] }]));

/* ── small utilities ── */
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const round = (x, dp = 0) => (x == null ? null : Math.round(x * 10 ** dp) / 10 ** dp);
const cx = (...a) => a.filter(Boolean).join(' ');
const fmtTime = (ts) => new Date(ts).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
const fmtV = (k, v) => (v == null ? '—' : VITALS[k].dp ? Number(v).toFixed(VITALS[k].dp) : String(Math.round(v)));
const pct = (x) => (x == null ? '—' : x < 0.005 ? '<1%' : `${Math.round(100 * x)}%`);
const vitalsLine = (d) =>
  `HR ${fmtV('hr', d.hr)} · SpO₂ ${fmtV('spo2', d.spo2)}% · RR ${fmtV('rr', d.rr)} · BP ${fmtV('sbp', d.sbp)}/${fmtV('dbp', d.dbp)} · T ${fmtV('temp', d.temp)} °C`;

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function gauss(rng) {
  let u = 0, v = 0;
  while (u === 0) u = rng();
  while (v === 0) v = rng();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}
function loadSavedThresholds() {
  try { return JSON.parse(window.localStorage.getItem(LS_THRESHOLDS) || '{}'); } catch { return {}; }
}
function persistThresholds(map) {
  try { window.localStorage.setItem(LS_THRESHOLDS, JSON.stringify(map)); } catch { /* storage unavailable — kept in memory */ }
}

/* ════════════════════════════════════════════════════════════════════════
   §2  NEWS2 (Royal College of Physicians, 2017) — shown beside the model, SpO₂ Scale 1
   ════════════════════════════════════════════════════════════════════════ */

const scoreRR = (v) => (v == null ? null : v <= 8 ? 3 : v <= 11 ? 1 : v <= 20 ? 0 : v <= 24 ? 2 : 3);
const scoreSpO2 = (v) => (v == null ? null : v <= 91 ? 3 : v <= 93 ? 2 : v <= 95 ? 1 : 0);
const scoreSBP = (v) => (v == null ? null : v <= 90 ? 3 : v <= 100 ? 2 : v <= 110 ? 1 : v <= 219 ? 0 : 3);
const scoreHR = (v) => (v == null ? null : v <= 40 ? 3 : v <= 50 ? 1 : v <= 90 ? 0 : v <= 110 ? 1 : v <= 130 ? 2 : 3);
const scoreTemp = (v) => (v == null ? null : v <= 35.0 ? 3 : v <= 36.0 ? 1 : v <= 38.0 ? 0 : v <= 39.0 ? 1 : 2);

/** Missing parameters are NOT scored as 0: the total becomes a lower bound and `partial` is set. */
function computeNEWS2(s, o2 = false, avpu = 'A') {
  const sub = { rr: scoreRR(s.rr), spo2: scoreSpO2(s.spo2), o2: o2 ? 2 : 0, sbp: scoreSBP(s.sbp), hr: scoreHR(s.hr), avpu: avpu === 'A' ? 0 : 3, temp: scoreTemp(s.temp) };
  const vals = Object.values(sub);
  const missing = Object.keys(sub).filter((k) => sub[k] == null);
  const total = vals.reduce((a, v) => a + (v ?? 0), 0);
  const anyThree = vals.some((v) => v === 3);
  return { sub, total, anyThree, missing, partial: missing.length > 0, params: 7 - missing.length };
}
/** NEWS2 rule (the clinical baseline the model is compared with; also the ward gateway's offline rule). */
const classifyReading = (n) => (n.total >= 7 ? 'Critical' : n.total >= 5 || n.anyThree ? 'Warning' : 'Normal');

/* Plain-language "what triggered this alert": vitals outside the NEWS2 normal band (sub-score > 0),
   plus any per-patient limit breaches (R10). Used by the emergency pop-up and the activity log. */
const SUBSCORE = { hr: scoreHR, spo2: scoreSpO2, rr: scoreRR, sbp: scoreSBP, temp: scoreTemp };
const NORMAL_HIGH = { hr: 90, spo2: 100, rr: 20, sbp: 219, temp: 38.0 };
const PLAIN = { hr: 'HR', spo2: 'SpO₂', rr: 'RR', sbp: 'BP', dbp: 'BP', temp: 'temp', glu: 'glucose' };
function triggeredVitals(a) {
  const v = a?.vitals ?? {};
  const out = [];
  for (const k of SCORED) {
    const s = SUBSCORE[k](v[k]);
    if (s) out.push({ k, value: v[k], score: s, dir: v[k] > NORMAL_HIGH[k] ? 'high' : 'low' });
  }
  // a snapshot of the reading that raised the alert: later breaches grouped into the same episode are left out
  const limitKeys = [...(a?.breaches ?? []).filter((x) => x.ts == null || x.ts <= a.ts).map((x) => [x.key, x.text]),
    ...(a?.source === 'threshold' ? Object.keys(VITALS).filter((k) => a.title?.includes(`— ${VITALS[k].short} `)).map((k) => [k, a.title]) : [])];
  for (const [k, text] of limitKeys) {
    if (!VITALS[k] || out.some((o) => o.k === k)) continue;
    out.push({ k, value: v[k], score: 0, dir: text?.includes('<') ? 'low' : 'high', limit: true });
  }
  return out.sort((x, y) => y.score - x.score);
}
function triggerSummary(a) {
  const t = triggeredVitals(a);
  if (!t.length) return 'Rising deterioration risk';
  const names = (dir) => [...new Set(t.filter((x) => x.dir === dir).map((x) => PLAIN[x.k]))];
  const join = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} & ${xs.at(-1)}` : xs[0]);
  const hi = names('high'), lo = names('low');
  return [hi.length && `Elevated ${join(hi)}`, lo.length && `${hi.length ? 'low' : 'Low'} ${join(lo)}`].filter(Boolean).join(', ');
}
const riskOf = (a) => a?.title?.match(/risk (\S+%)/)?.[1] ?? null;
const news2Of = (a) => a?.title?.match(/NEWS2 (\d+\+?)/)?.[1] ?? (a?.news2 != null ? String(a.news2) : '—');

/** Deployment policy chosen on validation data (models/model_metadata.json → MODEL.policy). */
function applyPolicy(modelLabel, n, ruleLabel) {
  let f = modelLabel;
  if (MODEL.policy === 'model+floor+override' && RANK[ruleLabel] > RANK[f]) f = ruleLabel;
  if (MODEL.policy !== 'model' && n.total >= MODEL.unambiguous_critical_news2) f = 'Critical';
  return f;
}

/* ════════════════════════════════════════════════════════════════════════
   §3  SYNTHETIC IoT SIMULATOR + FAULT INJECTION (R2, R9)
   ════════════════════════════════════════════════════════════════════════ */

const NOISE_SD = { hr: 1.7, spo2: 0.45, rr: 0.7, sbp: 2.8, dbp: 2.0, temp: 0.035, glu: 0.12 };
const AR_PHI = 0.85;
const ACUTE_TARGET = { hr: 138, spo2: 86.5, rr: 29, sbp: 87, dbp: 52, temp: 38.9 };

const FAULTS = {
  acute:      { label: 'Acute deterioration', icon: Siren,       hint: 'Genuine Critical event → paged' },
  dropout:    { label: 'Watch disconnected',  icon: WifiOff,     hint: 'SpO₂ signal lost for 3 min' },
  delayed:    { label: 'Delayed reading',     icon: TimerReset,  hint: 'Arrives 4 min late → re-ordered' },
  frozen:     { label: 'Frozen sensor',       icon: Snowflake,   hint: 'HR stuck 8 min → excluded' },
  impossible: { label: 'Faulty reading',      icon: CircleAlert, hint: 'HR 450, Temp 99 °C → rejected' },
  duplicate:  { label: 'Duplicate reading',   icon: CopyX,       hint: 'Same reading resent → dropped' },
};

class PatientSimulator {
  constructor(patient) {
    this.p = patient;
    this.rng = mulberry32(patient.sim.seed);
    this.noise = {};
    this.seq = 0;
    this.deviceId = `EDGE-${patient.id.replace('-', '')}`;
    this.f = { dropout: 0, frozen: 0, frozenHr: null, impossible: false, duplicate: false, delayed: false, acute: null };
    this.delayQueue = [];
  }

  inject(type, t) {
    if (type === 'dropout') this.f.dropout = 3;
    if (type === 'frozen') { this.f.frozen = 8; this.f.frozenHr = null; }
    if (type === 'impossible') this.f.impossible = true;
    if (type === 'duplicate') this.f.duplicate = true;
    if (type === 'delayed') this.f.delayed = true;
    if (type === 'acute') this.f.acute = { start: t };
  }

  physiology(t) {
    const { base, drift = {}, curve = 1, logistic } = this.p.sim;
    const f = logistic
      ? logistic.linear * clamp(t / HISTORY_MIN, 0, 1) + (1 - logistic.linear) / (1 + Math.exp(-(t - logistic.t0) / logistic.k))
      : clamp(t / HISTORY_MIN, 0, 1) ** curve;
    const v = {};
    for (const k of Object.keys(base)) {
      const e = AR_PHI * (this.noise[k] ?? 0) + Math.sqrt(1 - AR_PHI ** 2) * NOISE_SD[k] * gauss(this.rng);
      this.noise[k] = e;
      v[k] = base[k] + (drift[k] ?? 0) * f + e;
    }
    if (this.f.acute) {
      const dt = t - this.f.acute.start;
      const w = dt < 0 ? 0 : dt < 2 ? (dt + 1) / 3 : dt < 15 ? 1 : dt < 25 ? 1 - (dt - 15) / 10 : 0;
      if (dt >= 25) this.f.acute = null;
      for (const k of Object.keys(ACUTE_TARGET)) v[k] = v[k] * (1 - w) + (ACUTE_TARGET[k] + 1.4 * this.noise[k]) * w;
    }
    const out = {};
    for (const k of Object.keys(v)) out[k] = round(v[k], k === 'temp' ? 2 : 1);
    out.spo2 = Math.min(100, out.spo2);
    if (out.dbp > out.sbp - 15) out.dbp = round(out.sbp - 15, 1);
    return out;
  }

  /** Returns 0..n packets for minute `t` (faults may suppress, duplicate or delay packets). */
  next(ts, t) {
    const vit = this.physiology(t);
    this.seq += 1;
    const pkt = { msgId: `${this.deviceId}-${String(this.seq).padStart(6, '0')}`, deviceId: this.deviceId, patientId: this.p.id, seq: this.seq, ts, glu: null, ...vit, o2: this.p.o2, avpu: 'A' };
    if (this.f.dropout > 0) { pkt.spo2 = null; this.f.dropout -= 1; }
    if (this.f.frozen > 0) {
      if (this.f.frozenHr == null) this.f.frozenHr = pkt.hr;
      pkt.hr = this.f.frozenHr;
      this.f.frozen -= 1;
      if (this.f.frozen === 0) this.f.frozenHr = null;
    }
    if (this.f.impossible) { pkt.hr = 450; pkt.temp = 99.0; this.f.impossible = false; }
    const out = [];
    if (this.f.delayed) { this.f.delayed = false; this.delayQueue.push({ releaseAt: t + 4, pkt }); } else out.push(pkt);
    if (this.f.duplicate) { this.f.duplicate = false; out.push({ ...pkt }); }
    this.delayQueue = this.delayQueue.filter((d) => {
      if (d.releaseAt <= t) { out.push(d.pkt); return false; }
      return true;
    });
    return out;
  }
}

/* ════════════════════════════════════════════════════════════════════════
   §4  MONITORING ENGINE — clean → classify (trained model) → alert → persist
   ════════════════════════════════════════════════════════════════════════ */

class MonitoringEngine {
  constructor({ remote = false } = {}) {
    this.remote = remote;          // true → data, alerts and audit come from the FastAPI service
    this.api = null;
    this.modelCard = null;
    this.notice = null;
    this.version = 0;
    this.listeners = new Set();
    this.alertListeners = new Set();
    this.alerts = [];
    this.audit = [];
    this.alertSeq = 0;
    this.auditSeq = 0;
    this.historyStart = START_NOW - HISTORY_MIN * MIN;
    this.simNow = remote ? 0 : this.historyStart;
    this.minute = 0;
    this.sims = {};
    this.patients = {};
    const saved = loadSavedThresholds();
    for (const p of PATIENTS) {
      this.sims[p.id] = new PatientSimulator(p);
      this.patients[p.id] = {
        meta: p, clinicianId: clinicianFor(p.id)?.id, history: [], seen: new Map(), lastTs: null,
        frz: {}, missingNow: new Set(), frozenNow: new Set(),
        thresholds: { ...defaultThresholdsFor(p), ...(saved[p.id] || {}) },
        ep: { clinical: null, runCalm: 0 }, thr: {},
        counters: { received: 0, accepted: 0, duplicates: 0, late: 0, rejected: 0, gaps: 0, frozen: 0, grouped: 0 },
      };
    }
    if (remote) return;
    this._log({ type: 'system', level: 'info', actor: 'System', ts: this.historyStart, text: 'Wearable monitoring started' });
    for (let m = 0; m <= HISTORY_MIN; m += 1) this._step(m, true);   // silent 6 h back-fill through the same pipeline
    for (const a of this.alerts) a.read = a.status !== 'active' || a.acked;
  }

  /* ── remote mode: the server is the source of truth ── */
  notify(kind, text) { this.notice = { kind, text, at: Date.now() }; this._emit(); }
  _fail = (what) => (err) => this.notify('error', `${what} failed: ${err.status ? `${err.status} ` : ''}${err.message}`);
  upsertAlert(dto, { created = false, backfill = false } = {}) {
    const i = this.alerts.findIndex((a) => a.id === dto.id);
    const a = { ...dto, read: i >= 0 ? this.alerts[i].read : backfill || dto.status !== 'active' };
    if (i >= 0) this.alerts[i] = { ...this.alerts[i], ...a };
    else { this.alerts.push(a); this.alerts.sort((x, y) => y.ts - x.ts); }
    const st = this.patients[dto.patientId];
    if (st && dto.source === 'classifier') st.ep.clinical = dto.status === 'active' ? this.alerts.find((x) => x.id === dto.id) : (st.ep.clinical?.id === dto.id ? null : st.ep.clinical);
    if (created && !backfill) this.alertListeners.forEach((fn) => fn(a));
  }
  loadAlerts(list) { for (const a of [...list].reverse()) this.upsertAlert(a, { backfill: true }); for (const a of this.alerts) a.read = a.status !== 'active' || a.acked; }
  addAudit(e) { if (!this.audit.some((x) => x.id === e.id)) { this.audit.unshift(e); if (this.audit.length > 3000) this.audit.length = 3000; } }
  loadAudit(list) { for (const e of [...list].reverse()) this.addAudit(e); }
  setServerThresholds(pid, th) { if (this.patients[pid]) { this.patients[pid].thresholds = { ...th }; this.patients[pid].thr = {}; } }

  /** Back-fill only: alerts raised more than an hour before "now" were acknowledged by the ward team 2–4 min later. */
  _historicAcks() {
    for (const a of this.alerts) {
      if (a.acked || a.status !== 'active' || a.raisedAt > START_NOW - 60 * MIN) continue;
      if (this.simNow - a.raisedAt >= (2 + (Number(a.id.slice(4)) % 3)) * MIN) {
        const who = CLINICIANS.find((c) => c.id === a.clinicianId)?.name;
        Object.assign(a, { acked: true, ackBy: who, ackTs: this.simNow, read: true });
        this._log({ type: 'ack', level: 'info', patientId: a.patientId, actor: who, text: `${a.id} acknowledged` });
      }
    }
  }

  /* ── store plumbing (useSyncExternalStore) ── */
  subscribe = (fn) => { this.listeners.add(fn); return () => this.listeners.delete(fn); };
  getVersion = () => this.version;
  onAlert = (fn) => { this.alertListeners.add(fn); return () => this.alertListeners.delete(fn); };
  _emit() { this.version += 1; this.listeners.forEach((fn) => fn()); }

  _log(e) {
    this.audit.unshift({ id: `LOC-${++this.auditSeq}`, ts: e.ts ?? this.simNow, ...e });   // server entries use EVT-<n>
    if (this.audit.length > 3000) this.audit.length = 3000;
  }

  /* ── clock ── */
  _step(m, silent) {
    this.minute = m;
    this.simNow = this.historyStart + m * MIN;
    for (const p of PATIENTS) for (const pkt of this.sims[p.id].next(this.simNow, m)) this.ingest(pkt, { silent });
    if (silent) this._historicAcks();
    this._checkEscalations();
  }
  tick = () => { this._step(this.minute + 1, false); this._emit(); };

  injectFault(pid, type, actor) {
    if (this.remote) {
      this.api.fault(pid, type).then(() => this.notify('info', `${FAULTS[type].label} sent to the ward gateway over MQTT`), this._fail('Fault injection'));
      return;
    }
    this.sims[pid].inject(type, this.minute + 1);
    this._log({ type: 'fault', level: 'info', patientId: pid, actor, text: `Device test: ${FAULTS[type].label}` });
    this._emit();
  }

  _qlog(e) { if (!this.remote) this._log(e); }

  /** Mean of the last 5 minutes of usable values (current reading included) — input to the NEWS2 reference rule. */
  _smoothed(st, ts, s) {
    const sum = {}, cnt = {};
    for (const k of SCORED) if (s[k] != null) { sum[k] = s[k]; cnt[k] = 1; }
    for (let i = st.history.length - 1; i >= 0; i -= 1) {
      const h = st.history[i];
      if (h.ts > ts) continue;
      if (h.ts <= ts - 5 * MIN) break;
      for (const k of SCORED) if (h.s[k] != null) { sum[k] = (sum[k] ?? 0) + h.s[k]; cnt[k] = (cnt[k] ?? 0) + 1; }
    }
    const m = {};
    for (const k of SCORED) m[k] = cnt[k] ? (k === 'temp' ? round(sum[k] / cnt[k], 1) : Math.round(sum[k] / cnt[k])) : null;
    return m;
  }

  /* ── R9 pipeline: dedupe → validate → gaps → frozen → order → classify → alert ── */
  ingest(raw, { silent = false, source = 'sim' } = {}) {
    const remote = this.remote;
    const st = this.patients[raw.patientId];
    if (!st) { this._log({ type: 'quality', level: 'warning', actor: 'Pipeline', text: `Unknown patient ${raw.patientId} — packet ignored` }); return 'unknown'; }
    const ts = typeof raw.ts === 'string' ? Date.parse(raw.ts) : raw.ts;
    if (source === 'backend') this.simNow = Math.max(this.simNow, ts);
    const c = st.counters;
    const pid = st.meta.id;
    c.received += 1;

    // 1 · duplicates (idempotent on msgId)
    if (st.seen.has(raw.msgId)) {
      c.duplicates += 1;
      this._qlog({ type: 'quality', level: 'quality', patientId: pid, actor: 'Pipeline', text: `Duplicate ${raw.msgId} dropped (idempotent)` });
      return 'duplicate';
    }
    st.seen.set(raw.msgId, true);
    if (st.seen.size > 2000) st.seen.delete(st.seen.keys().next().value);

    // 2 · physiological plausibility
    const v = {};
    for (const k of Object.keys(VITALS)) v[k] = Number.isFinite(raw[k]) ? raw[k] : null;
    const rejected = [];
    for (const k of Object.keys(VITALS)) {
      const [lo, hi] = VITALS[k].plausible;
      if (v[k] != null && (v[k] < lo || v[k] > hi)) { rejected.push({ key: k, value: v[k] }); v[k] = null; }
    }
    if (v.sbp != null && v.dbp != null && v.dbp >= v.sbp) { rejected.push({ key: 'dbp', value: v.dbp }); v.dbp = null; }
    if (remote && raw.flags?.rejected?.length) rejected.push(...raw.flags.rejected);
    if (rejected.length) {
      c.rejected += 1;
      this._qlog({ type: 'quality', level: 'quality', patientId: pid, actor: 'Pipeline', ts,
        text: `Implausible value rejected: ${rejected.map((r) => `${VITALS[r.key].short} ${r.value}`).join(', ')} — not scored` });
    }

    // 3 · missing values (log transitions only)
    const expected = ['hr', 'spo2', 'rr', 'sbp', 'dbp', 'temp', ...(st.meta.diabetic ? ['glu'] : [])];
    const missing = expected.filter((k) => v[k] == null && !rejected.some((r) => r.key === k));
    if (missing.length) c.gaps += 1;
    for (const k of missing) if (!st.missingNow.has(k)) {
      st.missingNow.add(k);
      this._qlog({ type: 'quality', level: 'quality', patientId: pid, actor: 'Pipeline', ts, text: `${VITALS[k].short} signal lost — excluded, never zero-filled` });
    }
    for (const k of [...st.missingNow]) if (!missing.includes(k)) {
      st.missingNow.delete(k);
      this._qlog({ type: 'quality', level: 'info', patientId: pid, actor: 'Pipeline', ts, text: `${VITALS[k].short} signal restored` });
    }
    const late = (st.lastTs != null && ts < st.lastTs) || !!raw.flags?.late;

    // 4 · frozen sensors (identical full-precision values; in-order packets only)
    const frozen = remote ? [...(raw.flags?.frozen || [])] : [];
    if (remote && frozen.length) c.frozen += 1;
    if (!late && !remote) {
      for (const k of SCORED) {
        if (v[k] == null) continue;
        if (k === 'spo2' && v[k] >= 100) { st.frz[k] = null; continue; }   // 100 % is a sensor ceiling
        const f = st.frz[k];
        st.frz[k] = f && f.v === v[k] ? { v: v[k], n: f.n + 1 } : { v: v[k], n: 1 };
        if (st.frz[k].n >= FROZEN_RUN) frozen.push(k);
      }
      for (const k of frozen) if (!st.frozenNow.has(k)) {
        st.frozenNow.add(k); c.frozen += 1;
        this._qlog({ type: 'quality', level: 'quality', patientId: pid, actor: 'Pipeline', ts, text: `Possible frozen sensor: ${VITALS[k].short} unchanged for ${FROZEN_RUN} min — excluded` });
      }
      for (const k of [...st.frozenNow]) if (!frozen.includes(k) && v[k] != null) {
        st.frozenNow.delete(k);
        this._qlog({ type: 'quality', level: 'info', patientId: pid, actor: 'Pipeline', ts, text: `${VITALS[k].short} sensor varying again` });
      }
    }

    // 5 · cleaned values: d = display (rounded), s = scored (frozen removed), v = model input (full precision)
    const d = {}, s = {}, clean = {};
    for (const k of Object.keys(VITALS)) {
      d[k] = v[k] == null ? null : round(v[k], VITALS[k].dp);
      s[k] = frozen.includes(k) ? null : d[k];
      clean[k] = frozen.includes(k) ? null : v[k];
    }
    const o2 = !!raw.o2;
    const n = computeNEWS2(s, o2, raw.avpu || 'A');
    const n5 = computeNEWS2(this._smoothed(st, ts, s), o2, raw.avpu || 'A');
    const r = {
      msgId: raw.msgId, ts, seq: raw.seq, d, s, v: clean, news2: n.total, sub: n.sub, anyThree: n.anyThree, partial: n.partial,
      params: n.params, o2, news2Smoothed: n5.total, flags: { late, missing, frozen, rejected }, source,
    };

    // 6 · ordered, persistent history (R6) — late packets are inserted in timestamp order
    let i;
    if (late) {
      c.late += 1;
      i = st.history.length;
      while (i > 0 && st.history[i - 1].ts > ts) i -= 1;
      st.history.splice(i, 0, r);
      this._qlog({ type: 'quality', level: 'quality', patientId: pid, actor: 'Pipeline', ts: this.simNow, text: `Late packet ${raw.msgId} (sensor time ${fmtTime(ts)}) re-ordered into history` });
    } else {
      st.history.push(r);
      i = st.history.length - 1;
      st.lastTs = ts;
    }
    if (st.history.length > 1440) { st.history.shift(); i -= 1; }
    c.accepted += 1;

    // 7 · classify: the server's verdict (API mode) or the trained model in the browser (local mode)
    const pred = raw.prediction;
    if (pred) {
      Object.assign(r, { cls: pred.label, pCritical: pred.pCritical, modelLabel: pred.modelLabel, ruleLabel: pred.ruleLabel, attr: pred.attribution ?? null, model: pred.model });
    } else {
      const m = modelClassify(MODEL, st.history, i, o2);
      const rule = classifyReading(n5);
      Object.assign(r, { cls: applyPolicy(m.label, n, rule), pCritical: m.pCritical, modelLabel: m.label, ruleLabel: rule, attr: null, model: MODEL_NAME });
    }

    // 8 · alerting (R4, R10). Stale late packets are stored but never page.
    const ageMin = (this.simNow - ts) / MIN;
    if (!remote && !(late && ageMin > LATE_ALERT_WINDOW_MIN)) this._evaluate(st, r, silent);
    return 'accepted';
  }

  _evaluate(st, r, silent) {
    const ep = st.ep;
    const rank = { warning: 1, critical: 2 };
    const sev = r.cls === 'Critical' ? 'critical' : r.cls === 'Warning' ? 'warning' : null;
    let clin = ep.clinical && ep.clinical.status === 'active' ? ep.clinical : null;
    if (r.flags.late) {
      if (sev && clin && rank[sev] > rank[clin.severity]) { this._resolve(clin, r.ts, 'Superseded by Critical'); clin = null; }
      if (sev && clin && rank[sev] === rank[clin.severity]) this._bump(clin, r);
      else if (sev && !clin) clin = this._openClinical(st, sev, r, silent);
      ep.clinical = clin;
      return;
    }
    if (sev && clin && rank[sev] > rank[clin.severity]) { this._resolve(clin, r.ts, 'Superseded by Critical'); clin = null; }
    if (sev && clin && rank[sev] === rank[clin.severity]) { this._bump(clin, r); ep.runCalm = 0; }
    else if (sev && !clin) { clin = this._openClinical(st, sev, r, silent); ep.runCalm = 0; }
    else if (clin) {
      ep.runCalm += 1;
      if (ep.runCalm >= EPISODE_CLOSE_RUN) {
        this._resolve(clin, r.ts, 'Recovered — episode closed');
        clin = sev ? this._openClinical(st, sev, r, silent) : null;
        ep.runCalm = 0;
      }
    }
    ep.clinical = clin;

    // per-patient thresholds (R10); breaches during an open clinical episode are grouped into it
    for (const k of thresholdKeys(st.meta)) {
      const th = st.thresholds[k];
      const val = k === 'glu' ? r.d.glu : r.s[k];
      if (!th || val == null) continue;
      const below = th.low != null && val < th.low;
      const above = th.high != null && val > th.high;
      const te = (st.thr[k] ??= { active: false, alert: null, run: 0 });
      if (below || above) {
        te.run = 0;
        if (te.active) { if (te.alert && te.alert.status === 'active') this._bump(te.alert, r); continue; }
        te.active = true;
        const text = `${VITALS[k].short} ${fmtV(k, val)} ${below ? '<' : '>'} ${fmtV(k, below ? th.low : th.high)} ${VITALS[k].unit}`;
        if (clin) {
          if (!clin.breaches.some((b) => b.key === k)) clin.breaches.push({ key: k, text, ts: r.ts });
          st.counters.grouped += 1;
          te.alert = null;
        } else te.alert = this._open(st, { severity: 'warning', source: 'threshold', title: `Threshold breach — ${text}`, r, silent });
      } else if (te.active) {
        te.run += 1;
        if (te.run >= THRESHOLD_CLOSE_RUN) {
          te.active = false;
          if (te.alert && te.alert.status === 'active') this._resolve(te.alert, r.ts, 'Back within custom limits');
          te.alert = null;
        }
      }
    }
  }

  _openClinical(st, severity, r, silent) {
    return this._open(st, { severity, source: 'classifier', silent, r,
      title: `${severity === 'critical' ? 'Critical' : 'Warning'} · deterioration risk ${pct(r.pCritical)} · NEWS2 ${r.news2}${r.partial ? '+' : ''}` });
  }

  _open(st, { severity, source, title, r, silent }) {
    const clin = CLINICIANS.find((c) => c.id === st.clinicianId);
    const a = {
      id: `ALR-${String(++this.alertSeq).padStart(5, '0')}`, patientId: st.meta.id, clinicianId: st.clinicianId,
      severity, source, title, ts: r.ts, raisedAt: this.simNow, lastTs: r.ts, count: 1,
      vitals: { ...r.d }, latest: { ...r.d }, news2: r.news2, late: r.flags.late, breaches: [],
      status: 'active', resolvedTs: null, resolution: null, acked: false, ackBy: null, ackTs: null,
      escalated: false, escalatedTo: null, escalatedTs: null, autoEscalated: false, read: false,
    };
    this.alerts.unshift(a);
    if (this.alerts.length > 600) this.alerts.length = 600;
    this._log({ type: 'alert', level: severity, patientId: st.meta.id, actor: 'Alert engine', ts: r.ts,
      text: `${title}${r.flags.late ? ' (late packet)' : ''} · ${vitalsLine(r.d)} → routed to ${clin?.name ?? 'unassigned'}` });
    if (!silent) this.alertListeners.forEach((fn) => fn(a));
    return a;
  }

  _bump(a, r) { a.count += 1; a.lastTs = Math.max(a.lastTs, r.ts); a.latest = { ...r.d }; a.news2 = Math.max(a.news2, r.news2); }

  _resolve(a, ts, why) {
    a.status = 'resolved'; a.resolvedTs = ts; a.resolution = why;
    this._log({ type: 'alert', level: 'info', patientId: a.patientId, actor: 'Alert engine', ts, text: `${a.id} resolved — ${why} (${a.count} readings)` });
  }

  _checkEscalations() {
    for (const a of this.alerts) {
      if (a.status !== 'active' || a.acked || a.escalated || a.severity !== 'critical') continue;
      if (this.simNow - a.raisedAt >= AUTO_ESCALATE_MIN * MIN) {
        Object.assign(a, { escalated: true, autoEscalated: true, escalatedTo: ESCALATION_TEAM, escalatedTs: this.simNow });
        this._log({ type: 'escalate', level: 'critical', patientId: a.patientId, actor: 'Alert engine', text: `${a.id} unacknowledged for ${AUTO_ESCALATE_MIN} min → auto-escalated to ${ESCALATION_TEAM}` });
      }
    }
  }

  /* ── R5 RBAC: every read/write goes through canAccess ── */
  canAccess(clinicianId, pid) { return !!CLINICIANS.find((c) => c.id === clinicianId)?.patients.includes(pid); }
  requestPatient(clinicianId, pid) {
    const ok = this.canAccess(clinicianId, pid);
    if (this.remote) {
      this.api.patient(pid).catch((e) => { if (e.status !== 403) this._fail('Open patient')(e); });   // the server audits 200/403
      return ok;
    }
    const who = CLINICIANS.find((c) => c.id === clinicianId)?.name;
    this._log({ type: 'access', level: ok ? 'info' : 'warning', patientId: pid, actor: who,
      text: ok ? `200 OK — record ${pid} opened` : `403 Forbidden — ${pid} is not assigned to ${who}` });
    this._emit();
    return ok;
  }

  acknowledge(alertIds, clinicianId) {
    if (this.remote) {
      for (const id of alertIds) this.api.ack(id).then((a) => { this.upsertAlert(a); this._emit(); }, this._fail('Acknowledge'));
      return alertIds.length;
    }
    const who = CLINICIANS.find((c) => c.id === clinicianId)?.name;
    let n = 0;
    for (const id of alertIds) {
      const a = this.alerts.find((x) => x.id === id);
      if (!a || a.acked) continue;
      if (!this.canAccess(clinicianId, a.patientId)) { this.requestPatient(clinicianId, a.patientId); continue; }
      Object.assign(a, { acked: true, ackBy: who, ackTs: this.simNow, read: true });
      n += 1;
      this._log({ type: 'ack', level: 'info', patientId: a.patientId, actor: who, text: `${a.id} acknowledged` });
    }
    this._emit();
    return n;
  }

  escalate(alertIds, clinicianId, to = ESCALATION_TEAM) {
    if (this.remote) {
      for (const id of alertIds) this.api.escalate(id, to).then((a) => { this.upsertAlert(a); this._emit(); }, this._fail('Escalate'));
      return;
    }
    const who = CLINICIANS.find((c) => c.id === clinicianId)?.name;
    for (const id of alertIds) {
      const a = this.alerts.find((x) => x.id === id);
      if (!a || !this.canAccess(clinicianId, a.patientId)) continue;
      Object.assign(a, { escalated: true, autoEscalated: false, escalatedTo: to, escalatedTs: this.simNow, read: true });
      this._log({ type: 'escalate', level: 'warning', patientId: a.patientId, actor: who, text: `${a.id} escalated to ${to}` });
    }
    this._emit();
  }

  /** Pop-up "Escalate": acknowledge, then escalate — chained on the API so the two replies can't arrive out of order. */
  acknowledgeAndEscalate(alertIds, clinicianId, to = ESCALATION_TEAM) {
    if (this.remote) {
      for (const id of alertIds) {
        this.api.ack(id).then((a) => { this.upsertAlert(a); this._emit(); return this.api.escalate(id, to); })
          .then((a) => { this.upsertAlert(a); this._emit(); }, this._fail('Escalate'));
      }
      return;
    }
    this.acknowledge(alertIds, clinicianId);
    this.escalate(alertIds, clinicianId, to);
  }

  markRead(pids) { for (const a of this.alerts) if (pids.includes(a.patientId)) a.read = true; this._emit(); }

  setThresholds(pid, next, clinicianId) {
    if (!this.canAccess(clinicianId, pid)) { this.requestPatient(clinicianId, pid); return false; }
    if (this.remote) {
      return this.api.thresholds(pid, next).then((th) => { this.setServerThresholds(pid, th); this._emit(); return true; },
        (e) => { this._fail('Save thresholds')(e); return false; });
    }
    const st = this.patients[pid];
    const changes = Object.keys(next).filter((k) => JSON.stringify(next[k]) !== JSON.stringify(st.thresholds[k]))
      .map((k) => `${VITALS[k].short} ${next[k].low ?? '–'}–${next[k].high ?? '–'}`);
    st.thresholds = JSON.parse(JSON.stringify(next));
    st.thr = {};
    const saved = loadSavedThresholds();
    saved[pid] = st.thresholds;
    persistThresholds(saved);
    this._log({ type: 'threshold', level: 'info', patientId: pid, actor: CLINICIANS.find((c) => c.id === clinicianId)?.name,
      text: changes.length ? `Alert thresholds updated: ${changes.join(', ')}` : 'Alert thresholds saved (no change)' });
    this._emit();
    return true;
  }

  /* ── derived views for the UI ── */
  _windowMean(h, k, from, to) {
    let s = 0, n = 0;
    for (let i = h.length - 1; i >= 0; i -= 1) {
      const r = h[i];
      if (r.ts < from) break;
      if (r.ts <= to && r.d[k] != null && !r.flags.frozen.includes(k)) { s += r.d[k]; n += 1; }
    }
    return n ? s / n : null;
  }

  _trend(h, k, now) {
    const recent = this._windowMean(h, k, now - 15 * MIN, now);
    const base = this._windowMean(h, k, now - 195 * MIN, now - 165 * MIN);
    if (recent == null || base == null) return { delta: null, label: 'No data' };
    const delta = recent - base;
    return { delta, label: Math.abs(delta) < VITALS[k].step ? 'Stable' : delta > 0 ? 'Rising' : 'Falling' };
  }

  /** R1 risk tier: median of the last 60 min of classifications, raised by an open episode, +1 for frailty. */
  _tier(st, now) {
    const ranks = [];
    for (let i = st.history.length - 1; i >= 0 && st.history[i].ts > now - 60 * MIN; i -= 1) ranks.push(RANK[st.history[i].cls] + 1);
    ranks.sort((a, b) => a - b);
    const med = ranks.length ? ranks[Math.floor(ranks.length / 2)] : 1;
    const ep = st.ep.clinical?.status === 'active' ? st.ep.clinical.severity : null;
    const epRank = ep === 'critical' ? 3 : ep === 'warning' ? 2 : 1;
    const frail = st.meta.age >= 75 || st.meta.comorbidities.length >= 3;
    const t = Math.min(3, Math.max(med, epRank) + (frail ? 1 : 0));
    const why = [`60-min median: ${['Normal', 'Warning', 'Critical'][med - 1]}`];
    if (epRank > med) why.push(`open ${ep} episode`);
    if (frail) why.push('+1 frailty (age ≥ 75 or ≥ 3 conditions)');
    return { tier: ['Low', 'Medium', 'High'][t - 1], reason: why.join(' · ') };
  }

  derive(pid) {
    const st = this.patients[pid];
    const h = st.history;
    const now = this.simNow;
    let li = h.length - 1;
    for (let i = h.length - 1; i >= 0; i -= 1) if (h[i].ts === st.lastTs) { li = i; break; }
    const latest = h[li];
    // explanation on demand for the reading on screen (local mode; the server attaches its own)
    if (latest && !this.remote && latest.cls !== 'Normal' && !latest.attr) {
      latest.attr = modelAttribution(MODEL, h, li, latest.o2, latest.modelLabel === 'Normal' ? latest.cls : latest.modelLabel).byVital;
    }
    const trends = {};
    for (const k of Object.keys(VITALS)) trends[k] = this._trend(h, k, now);
    const clinical = st.ep.clinical?.status === 'active' ? st.ep.clinical : null;
    const alerts = this.alerts.filter((a) => a.patientId === pid);
    return {
      st, meta: st.meta, latest, trends, clinical,
      status: clinical ? (clinical.severity === 'critical' ? 'Critical' : 'Warning') : 'Normal',
      tier: this._tier(st, now), alerts, active: alerts.filter((a) => a.status === 'active'),
      events: this.audit.filter((e) => e.patientId === pid && e.ts >= now - 24 * 60 * MIN && e.ts <= now).sort((a, b) => b.ts - a.ts),
    };
  }

  statusOf(pid) {
    const ep = this.patients[pid].ep.clinical;
    return ep?.status === 'active' ? (ep.severity === 'critical' ? 'Critical' : 'Warning') : 'Normal';
  }

  historyCsv(pid) {
    const head = 'timestamp,msg_id,hr,spo2,rr,sbp,dbp,temp,glucose,news2,p_critical,class,late,frozen,rejected';
    const rows = this.patients[pid].history.map((r) => [
      new Date(r.ts).toISOString(), r.msgId, ...['hr', 'spo2', 'rr', 'sbp', 'dbp', 'temp', 'glu'].map((k) => r.d[k] ?? ''),
      r.news2, r.pCritical == null ? '' : r.pCritical.toFixed(4), r.cls, r.flags.late, r.flags.frozen.join('|'), r.flags.rejected.map((x) => x.key).join('|'),
    ].join(','));
    return [head, ...rows].join('\n');
  }
}

/* ════════════════════════════════════════════════════════════════════════
   §5  BACKEND SESSION — FastAPI REST + WebSocket (R5, R11)
   ════════════════════════════════════════════════════════════════════════ */

function createApi(base, token) {
  const root = base.replace(/\/$/, '');
  const req = async (method, path, body) => {
    const res = await fetch(root + path, {
      method, headers: { Authorization: `Bearer ${token}`, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const detail = (await res.json().catch(() => ({}))).detail;
      throw Object.assign(new Error(typeof detail === 'string' ? detail : res.statusText), { status: res.status });
    }
    return res.json();
  };
  return {
    patients: () => req('GET', '/api/patients'),
    patient: (pid) => req('GET', `/api/patients/${pid}`),
    readings: (pid, minutes = 360) => req('GET', `/api/patients/${pid}/readings?minutes=${minutes}`),
    alerts: () => req('GET', '/api/alerts?hours=24'),
    audit: () => req('GET', '/api/audit?hours=24&limit=1500'),
    model: () => req('GET', '/api/model'),
    ack: (id) => req('POST', `/api/alerts/${id}/ack`),
    escalate: (id, to) => req('POST', `/api/alerts/${id}/escalate`, { to }),
    thresholds: (pid, th) => req('PUT', `/api/patients/${pid}/thresholds`, th),
    fault: (pid, type) => req('POST', '/api/sim/faults', { patientId: pid, type }),
  };
}

async function signIn(base, username, password) {
  const res = await fetch(`${base.replace(/\/$/, '')}/api/auth/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams({ username, password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.detail || res.statusText), { status: res.status });
  return body;
}

/** Build a remote engine from the API: history (REST) first, then the caller opens the WebSocket. */
async function loadRemoteEngine(base, session) {
  const api = createApi(base, session.access_token);
  const engine = new MonitoringEngine({ remote: true });
  engine.api = api;
  const [patients, alerts, audit, model] = await Promise.all([api.patients(), api.alerts(), api.audit(), api.model().catch(() => null)]);
  for (const p of patients) {
    engine.setServerThresholds(p.id, p.thresholds);
    for (const r of await api.readings(p.id, 360)) engine.ingest(r, { silent: true, source: 'backend' });
  }
  engine.loadAlerts(alerts);
  engine.loadAudit(audit);
  engine.modelCard = model;
  return engine;
}

/** Live WebSocket with auto-reconnect; server events update the remote engine. */
function useLiveSocket({ engine, apiUrl, token, onStatus }) {
  useEffect(() => {
    if (!engine?.remote || !token) return undefined;
    let ws, timer, stopped = false, attempt = 0;
    const open = () => {
      onStatus('connecting');
      ws = new WebSocket(`${wsUrlFor(apiUrl)}?token=${encodeURIComponent(token)}`);
      ws.onopen = () => { attempt = 0; onStatus('connected'); };
      ws.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.type === 'reading') engine.ingest(msg.data, { source: 'backend' });
        else if (msg.type === 'alert') engine.upsertAlert(msg.data, { created: !!msg.created, backfill: !!msg.backfill });
        else if (msg.type === 'audit') engine.addAudit(msg.data);
        else if (msg.type === 'thresholds') engine.setServerThresholds(msg.data.patientId, msg.data.thresholds);
        else return;
        engine._emit();
      };
      ws.onclose = (ev) => {
        if (stopped) return;
        if (ev.code === 4401) { onStatus('unauthorised'); return; }
        onStatus('reconnecting');
        timer = setTimeout(open, Math.min(15000, 1000 * 2 ** attempt++));
      };
    };
    open();
    return () => { stopped = true; clearTimeout(timer); ws?.close(); };
  }, [engine, apiUrl, token, onStatus]);
}

/* ════════════════════════════════════════════════════════════════════════
   §6  UI — black & crimson theme, minimal layout
   ════════════════════════════════════════════════════════════════════════ */

const T = {
  text: 'text-zinc-100', sub: 'text-zinc-400', faint: 'text-zinc-500',
  card: 'rounded-2xl border border-white/[0.07] bg-[#0F0A0C]/90 shadow-[0_20px_60px_-30px_rgba(0,0,0,0.9)]',   // no backdrop blur: cheap to paint
  tile: 'rounded-xl border border-white/[0.06] bg-white/[0.025]',
  hover: 'hover:bg-white/[0.06]',
  divide: 'border-white/[0.07]',
  chip: 'border border-white/10 bg-white/[0.04] text-zinc-200',
  input: 'border border-white/15 bg-black/50 text-zinc-100 placeholder:text-zinc-500',
  menu: 'border border-white/10 bg-[#130A0E]/[0.97] shadow-2xl',
  focus: 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-400',
  brand: 'bg-gradient-to-br from-[#DC2626] via-[#991B1B] to-[#7F1D1D]',
  chart: { grid: 'rgba(255,255,255,0.06)', axis: 'rgba(255,255,255,0.22)', ink: '#f4f4f5', ink2: '#a1a1aa', line: '#e4e4e7', limit: 'rgba(161,161,170,0.55)', risk: '#fb7185' },
  ecg: '#fb7185',
};

/* Status colours are reserved for state and always ship with an icon + label (never colour alone). */
const STATUS = {
  Normal:   { label: 'Stable',   icon: ShieldCheck,   pill: 'bg-emerald-400/10 text-emerald-300 ring-1 ring-emerald-400/30', text: 'text-emerald-300', dot: 'bg-emerald-400' },
  Warning:  { label: 'Warning',  icon: TriangleAlert, pill: 'bg-amber-400/10 text-amber-300 ring-1 ring-amber-400/30',       text: 'text-amber-300',   dot: 'bg-amber-400' },
  Critical: { label: 'Critical', icon: Siren,         pill: 'bg-[#DC2626] text-white ring-1 ring-red-300/40',                 text: 'text-red-300',     dot: 'bg-red-500' },
};
const SEV = { critical: 'Critical', warning: 'Warning' };
const TIER = { Low: 'text-emerald-300', Medium: 'text-amber-300', High: 'text-red-300' };

function GlobalStyles() {
  return (
    <style>{`
      @keyframes sv-ring { 0%{box-shadow:0 0 0 0 rgba(220,38,38,.6)} 70%{box-shadow:0 0 0 10px rgba(220,38,38,0)} 100%{box-shadow:0 0 0 0 rgba(220,38,38,0)} }
      @keyframes sv-in { from{opacity:0; transform:translateY(6px)} to{opacity:1; transform:none} }
      @keyframes sv-beat { 0%{transform:scale(1)} 15%{transform:scale(1.25)} 40%{transform:scale(1)} }
      .sv-ring{animation:sv-ring 1.8s ease-out infinite}
      .sv-in{animation:sv-in .3s ease-out both}
      .sv-beat{animation:sv-beat .45s ease-out}
      @keyframes sv-pulse { from{opacity:.45} to{opacity:1} }
      @keyframes sv-pop { from{opacity:0; transform:translateY(10px) scale(.96)} to{opacity:1; transform:none} }
      @keyframes sv-fade { from{opacity:0} to{opacity:1} }
      .sv-pulse{animation:sv-pulse 1.1s ease-in-out infinite alternate}
      .sv-pulse-slow{animation:sv-pulse 2.6s ease-in-out infinite alternate}
      .sv-pop{animation:sv-pop .35s cubic-bezier(.2,.9,.3,1.2) both}
      .sv-fade{animation:sv-fade .3s ease-out both}
      .sv-scroll{scrollbar-width:thin; scrollbar-color:rgba(161,161,170,.35) transparent}
      @media (prefers-reduced-motion: reduce){ .sv-ring,.sv-in,.sv-beat,.sv-pulse,.sv-pulse-slow,.sv-pop,.sv-fade{animation:none!important} }
    `}</style>
  );
}

/** Black → crimson gradient backdrop; static (no motion) to keep attention on the data.
 *  `emergency` ('alert' while the pop-up is open, 'pending' while a dismissed alert is still unacknowledged)
 *  cross-fades the whole page to emergency red and adds a pulsing red glow around the screen edges. */
function Backdrop({ status, emergency = null }) {
  const glow = status === 'Critical' ? 0.5 : 0.32;
  return (
    <>
      <div aria-hidden className="fixed inset-0 -z-10" style={{ background: 'linear-gradient(160deg, #070709 0%, #0F0A0C 48%, #18080C 100%)' }}>
        <div className="absolute inset-0 transition-opacity duration-1000" style={{
          opacity: glow,
          background: 'radial-gradient(70% 55% at 100% 0%, #7F1D1D 0%, transparent 70%), radial-gradient(55% 45% at 0% 100%, #991B1B 0%, transparent 70%)',
        }} />
        <div className="absolute inset-0 transition-opacity duration-700" style={{
          opacity: emergency ? 1 : 0,
          background: 'radial-gradient(80% 60% at 50% 0%, rgba(239,68,68,.55) 0%, transparent 70%), radial-gradient(70% 55% at 50% 100%, rgba(185,28,28,.6) 0%, transparent 70%), linear-gradient(160deg, #2A0508 0%, #5C0B12 50%, #7F1D1D 100%)',
        }} />
      </div>
      {emergency && (
        <div aria-hidden className={cx('pointer-events-none fixed inset-0 z-40', emergency === 'alert' ? 'sv-pulse' : 'sv-pulse-slow')}
          style={{ boxShadow: 'inset 0 0 140px 30px rgba(220,38,38,.55), inset 0 0 0 3px rgba(248,113,113,.65)' }} />
      )}
    </>
  );
}

/* ── primitives ── */
function Card({ title, icon: Icon, right, className = '', children, bodyClass = '' }) {
  return (
    <section className={cx('sv-in flex min-w-0 flex-col', T.card, className)}>
      {title && (
        <header className="flex items-center gap-2 px-5 pt-4 pb-2">
          {Icon && <Icon size={15} className="text-red-400" aria-hidden />}
          <h2 className={cx('min-w-0 truncate text-sm font-semibold tracking-tight', T.text)}>{title}</h2>
          <div className="ml-auto flex shrink-0 items-center gap-2">{right}</div>
        </header>
      )}
      <div className={cx('flex min-h-0 flex-1 flex-col px-5 pb-5', !title && 'pt-5', bodyClass)}>{children}</div>
    </section>
  );
}

function StatusPill({ status, big = false }) {
  const s = STATUS[status];
  const I = s.icon;
  return (
    <span className={cx('inline-flex items-center gap-1.5 rounded-full font-bold', s.pill, big ? 'px-4 py-2 text-base' : 'px-2.5 py-0.5 text-xs', status === 'Critical' && 'sv-ring')}>
      <I size={big ? 18 : 13} aria-hidden />{s.label}
    </span>
  );
}

function SevPill({ severity }) {
  return <StatusPill status={SEV[severity]} />;
}

function Btn({ onClick, children, variant = 'ghost', disabled, className = '', title, type = 'button', ariaPressed }) {
  const styles = {
    ghost: cx(T.chip, T.hover),
    primary: 'bg-zinc-100 text-zinc-950 hover:bg-white',
    danger: 'bg-[#DC2626] text-white hover:bg-[#B91C1C]',
  };
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title} aria-pressed={ariaPressed}
      className={cx('inline-flex min-h-9 items-center justify-center gap-1.5 rounded-full px-3.5 text-sm font-semibold transition', styles[variant], T.focus,
        disabled && 'cursor-not-allowed opacity-40', className)}>
      {children}
    </button>
  );
}

function useOutside(ref, onClose, open) {
  useEffect(() => {
    if (!open) return undefined;
    const down = (e) => { if (ref.current && !ref.current.contains(e.target)) onClose(); };
    const key = (e) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('mousedown', down);
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('mousedown', down); document.removeEventListener('keydown', key); };
  }, [ref, onClose, open]);
}

function useWidth(ref) {
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!ref.current) return undefined;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

/* ── header & navigation ── */
const NAV = [
  { id: 'monitor', label: 'Monitor', icon: MonitorDot },
  { id: 'ward', label: 'Ward', icon: LayoutGrid },
  { id: 'alerts', label: 'Alerts', icon: BellRing },
  { id: 'records', label: 'Records', icon: Database },
  { id: 'settings', label: 'Settings', icon: Settings2 },
];

function Header({ engine, myPatients, selectedId, onSelect, clinician, unread, onBell, view, setView, wsStatus, running, onSignOut }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useOutside(ref, () => setOpen(false), open);
  const sel = PATIENT_BY_ID[selectedId];
  const status = engine.statusOf(selectedId);
  const live = engine.remote ? wsStatus === 'connected' : running;
  return (
    <header className="flex flex-wrap items-center gap-2 px-3 pt-3 sm:px-5 sm:pt-4">
      <div className="flex items-center gap-2.5 pr-2">
        <span className={cx('grid h-9 w-9 place-items-center rounded-xl shadow-[0_8px_24px_-8px_rgba(220,38,38,0.7)]', T.brand)}>
          <Activity size={18} className="text-white" strokeWidth={2.5} aria-hidden />
        </span>
        <div className="leading-tight">
          <p className={cx('text-[15px] font-bold tracking-tight', T.text)}>Smart Vitals</p>
          <p className={cx('text-[11px]', T.faint)}>MedLink · wearable monitoring</p>
        </div>
      </div>

      <div ref={ref} className="relative">
        <button type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
          className={cx('flex h-10 items-center gap-2.5 rounded-full pr-3 pl-1.5', T.chip, T.focus)}>
          <span className={cx('grid h-7 w-7 place-items-center rounded-full text-[11px] font-bold text-white', T.brand)}>{sel.name.split(' ')[1]}</span>
          <span className={cx('text-sm font-semibold', T.text)}>{sel.name}</span>
          <span className={cx('hidden text-xs sm:inline', T.sub)}>{sel.bed}</span>
          <span className={cx('h-2 w-2 rounded-full', STATUS[status].dot)} aria-label={STATUS[status].label} />
          <ChevronDown size={15} className={T.sub} aria-hidden />
        </button>
        {open && (
          <div role="listbox" className={cx('sv-in absolute left-0 z-50 mt-2 w-72 rounded-2xl p-1.5', T.menu)}>
            <p className={cx('px-2.5 pt-1.5 pb-2 text-[11px] font-semibold', T.faint)}><Lock size={11} className="mr-1 inline" aria-hidden />Assigned to {clinician.name}</p>
            {myPatients.map((pid) => {
              const p = PATIENT_BY_ID[pid];
              const s = engine.statusOf(pid);
              const last = engine.patients[pid].history.at(-1);
              return (
                <button key={pid} role="option" aria-selected={pid === selectedId} type="button" onClick={() => { onSelect(pid); setOpen(false); }}
                  className={cx('flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left', T.hover, pid === selectedId && 'bg-white/[0.05]')}>
                  <span className="min-w-0 flex-1">
                    <span className={cx('block text-sm font-semibold', T.text)}>{p.name} <span className={cx('font-normal', T.sub)}>· {p.bed}</span></span>
                    <span className={cx('block text-[11px] tabular-nums', T.faint)}>{p.id} · risk {pct(last?.pCritical)}</span>
                  </span>
                  <StatusPill status={s} />
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="ml-auto flex items-center gap-2">
        <span className={cx('hidden h-10 items-center gap-2 rounded-full px-3.5 text-xs font-semibold tabular-nums sm:flex', T.chip)}
          title={engine.remote ? `Wearable stream via the API · WebSocket ${wsStatus}` : 'Wearable stream and risk model running in this browser'}>
          <span className={cx('h-2 w-2 rounded-full', live ? 'bg-emerald-400' : 'bg-zinc-500')} />
          {engine.remote ? (wsStatus === 'connected' ? 'Wearables · live' : 'Wearables · offline') : running ? 'Wearables · live' : 'Wearables · paused'}
          <span className={T.faint}>{engine.simNow ? fmtTime(engine.simNow) : '—'}</span>
        </span>
        <button type="button" onClick={onBell} aria-label={`Alerts, ${unread} unread`} className={cx('relative grid h-10 w-10 place-items-center rounded-full', T.chip, T.focus)}>
          {unread > 0 ? <BellRing size={17} className={T.text} aria-hidden /> : <Bell size={17} className={T.text} aria-hidden />}
          {unread > 0 && <span className="absolute -top-0.5 -right-0.5 grid h-5 min-w-5 place-items-center rounded-full bg-[#DC2626] px-1 text-[11px] font-bold text-white tabular-nums">{unread}</span>}
        </button>
        <UserMenu clinician={clinician} mode={engine.remote ? 'Live API' : 'Offline demo'} setView={setView} onSignOut={onSignOut} />
      </div>

      <nav aria-label="Sections" className={cx('flex w-full gap-1 overflow-x-auto rounded-full p-1 md:hidden', T.chip)}>
        {NAV.map((n) => (
          <button key={n.id} type="button" onClick={() => setView(n.id)} aria-current={view === n.id ? 'page' : undefined}
            className={cx('flex h-8 shrink-0 items-center gap-1.5 rounded-full px-3 text-xs font-semibold', view === n.id ? 'bg-zinc-100 text-zinc-950' : cx(T.sub, T.hover))}>
            <n.icon size={14} aria-hidden />{n.label}
          </button>
        ))}
      </nav>
    </header>
  );
}

function UserMenu({ clinician, mode, setView, onSignOut }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useOutside(ref, () => setOpen(false), open);
  return (
    <div ref={ref} className="relative">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="menu" aria-expanded={open} title={clinician.name} aria-label={`${clinician.name} — account menu`}
        className={cx('grid h-10 w-10 place-items-center rounded-full text-xs font-bold', T.chip, T.text, T.focus)}>{clinician.initials}</button>
      {open && (
        <div role="menu" className={cx('sv-in absolute right-0 z-50 mt-2 w-64 rounded-2xl p-1.5', T.menu)}>
          <div className="px-3 py-2">
            <p className={cx('text-sm font-semibold', T.text)}>{clinician.name}</p>
            <p className={cx('text-xs', T.sub)}>{clinician.title} · {clinician.ward}</p>
            <p className={cx('mt-1 text-[11px]', T.faint)}>Signed in · {mode}</p>
          </div>
          <button type="button" role="menuitem" onClick={() => { setView('settings'); setOpen(false); }} className={cx('flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm', T.text, T.hover)}><Settings2 size={15} />Settings</button>
          <button type="button" role="menuitem" onClick={onSignOut} className={cx('flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm text-red-300', T.hover)}><LogOut size={15} />Sign out</button>
        </div>
      )}
    </div>
  );
}

function Rail({ view, setView, activeCount }) {
  return (
    <nav aria-label="Sections" className={cx('fixed top-1/2 left-4 z-30 hidden -translate-y-1/2 flex-col gap-1 rounded-2xl p-1.5 md:flex', T.menu)}>
      {NAV.map((n) => (
        <div key={n.id} className="group relative">
          <button type="button" onClick={() => setView(n.id)} aria-label={n.label} aria-current={view === n.id ? 'page' : undefined}
            className={cx('relative grid h-11 w-11 place-items-center rounded-xl transition', T.focus, view === n.id ? cx(T.brand, 'text-white') : cx(T.sub, T.hover))}>
            <n.icon size={19} aria-hidden />
            {n.id === 'alerts' && activeCount > 0 && <span className="absolute top-1.5 right-1.5 h-2 w-2 rounded-full bg-red-500" />}
          </button>
          <span className={cx('pointer-events-none absolute top-1/2 left-full ml-3 -translate-y-1/2 rounded-lg px-2.5 py-1 text-xs font-semibold whitespace-nowrap opacity-0 transition group-hover:opacity-100', T.menu, T.text)}>{n.label}</span>
        </div>
      ))}
    </nav>
  );
}

/**
 * Emergency pop-up (R4): a new Warning or Critical alert for the signed-in clinician's patient blurs the
 * dashboard behind frosted "liquid glass" and centres one alert card. Acknowledge = I've seen it;
 * Escalate = acknowledge + call the outreach team; Dismiss = hide it (still unacknowledged, so the page
 * stays red and a Critical still auto-escalates). Several alerts queue, Critical first.
 */
function EmergencyAlert({ alert: a, position, total, onAck, onEscalate, onDismiss }) {
  const ackRef = useRef(null);
  useEffect(() => { ackRef.current?.focus(); }, [a.id]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onDismiss(a); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [a, onDismiss]);
  const p = PATIENT_BY_ID[a.patientId];
  const crit = a.severity === 'critical';
  const trig = triggeredVitals(a);
  const risk = riskOf(a);
  const when = new Date(a.ts).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  return (
    <div className="sv-fade fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-2xl backdrop-saturate-150"
      style={{ background: 'radial-gradient(60% 50% at 50% 50%, rgba(127,29,29,.35) 0%, rgba(42,5,8,.72) 100%)' }}>
      <div role="alertdialog" aria-modal="true" aria-labelledby="sv-alert-title" aria-describedby="sv-alert-desc"
        key={a.id}
        className="sv-pop relative w-[min(30rem,100%)] overflow-hidden rounded-[28px] border border-white/20 bg-gradient-to-b from-white/[0.16] via-white/[0.07] to-white/[0.03] p-6 text-zinc-50 ring-1 ring-red-400/30 backdrop-blur-2xl sm:p-7"
        style={{ boxShadow: '0 30px 120px -20px rgba(220,38,38,.7), inset 0 1px 0 rgba(255,255,255,.35), inset 0 -1px 0 rgba(255,255,255,.06)' }}>
        <div aria-hidden className="pointer-events-none absolute -top-28 left-1/2 h-48 w-[140%] -translate-x-1/2 rounded-[100%] bg-white/10 blur-2xl" />
        <div className="relative">
          <div className="flex items-center gap-2">
            <span className={cx('inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-extrabold tracking-wider',
              crit ? 'sv-ring bg-[#DC2626] text-white' : 'bg-amber-400 text-amber-950')}>
              {crit ? <Siren size={14} aria-hidden /> : <TriangleAlert size={14} aria-hidden />}{crit ? 'CRITICAL' : 'WARNING'}
            </span>
            {total > 1 && <span className="rounded-full bg-white/10 px-2.5 py-1 text-xs font-semibold text-zinc-200">{position} of {total}</span>}
            <span className="ml-auto text-xs font-medium tabular-nums text-zinc-300">{when}</span>
          </div>

          <h2 id="sv-alert-title" className="mt-5 text-3xl font-extrabold tracking-tight">{p?.name ?? a.patientId}</h2>
          <p className="mt-1 text-sm text-zinc-300">{p ? `${p.ward} · ${p.bed}` : ''}</p>

          <p id="sv-alert-desc" className="mt-5 text-base font-semibold">{triggerSummary(a)}</p>
          {trig.length > 0 ? (
            <ul className="mt-3 flex flex-wrap gap-2">
              {trig.map((t) => (
                <li key={t.k} className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-black/25 px-3 py-1.5 text-sm tabular-nums">
                  <span className="text-zinc-300">{VITALS[t.k].short}</span>
                  <span className="font-bold">{fmtV(t.k, t.value)}</span>
                  <span className="text-xs text-zinc-400">{VITALS[t.k].unit}</span>
                  <span aria-label={t.dir === 'high' ? 'high' : 'low'} className={crit ? 'text-red-300' : 'text-amber-300'}>{t.dir === 'high' ? '▲' : '▼'}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-zinc-300">No single vital is out of range — the model sees a deteriorating trend.</p>
          )}
          <p className="mt-3 text-xs text-zinc-400">
            {risk && <>Deterioration risk <span className="font-semibold text-zinc-200">{risk}</span> · </>}NEWS2 <span className="font-semibold text-zinc-200">{news2Of(a)}</span>
            {crit && !a.escalated && <> · auto-escalates after {AUTO_ESCALATE_MIN} min if not acknowledged</>}
          </p>

          <div className="mt-6 grid grid-cols-1 gap-2 sm:grid-cols-3">
            <button ref={ackRef} type="button" onClick={() => onAck(a)}
              className={cx('inline-flex h-11 items-center justify-center gap-1.5 rounded-full bg-white text-sm font-bold text-zinc-950 transition hover:bg-zinc-200', T.focus)}>
              <CheckCheck size={16} aria-hidden />Acknowledge
            </button>
            <button type="button" onClick={() => onEscalate(a)}
              className={cx('inline-flex h-11 items-center justify-center gap-1.5 rounded-full bg-[#DC2626] text-sm font-bold text-white transition hover:bg-[#B91C1C]', T.focus)}>
              <ArrowUpRight size={16} aria-hidden />Escalate
            </button>
            <button type="button" onClick={() => onDismiss(a)}
              className={cx('inline-flex h-11 items-center justify-center gap-1.5 rounded-full border border-white/20 bg-white/[0.06] text-sm font-semibold text-zinc-100 transition hover:bg-white/[0.12]', T.focus)}>
              <X size={16} aria-hidden />Dismiss
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function Notice({ engine }) {
  const n = engine.notice;
  const [hidden, setHidden] = useState(null);
  useEffect(() => {
    if (!n) return undefined;
    const id = setTimeout(() => setHidden(n.at), 8000);
    return () => clearTimeout(id);
  }, [n]);
  if (!n || hidden === n.at) return null;
  return (
    <div role="status" className={cx('sv-in mx-3 mt-2 flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold sm:mx-5 md:ml-24', T.menu, n.kind === 'error' ? 'text-red-300' : T.text)}>
      {n.kind === 'error' ? <CircleAlert size={16} aria-hidden /> : <Info size={16} aria-hidden />}{n.text}
      <button type="button" onClick={() => setHidden(n.at)} aria-label="Dismiss" className={cx('ml-auto rounded-full p-1', T.hover)}><X size={14} /></button>
    </div>
  );
}

/* ════════════════════════════════════════════════════════════════════════
   MONITOR
   ════════════════════════════════════════════════════════════════════════ */

function StatusPanel({ D, engine, clinician }) {
  const r = D.latest;
  const unacked = D.active.filter((a) => !a.acked);
  const ring = D.status === 'Critical' ? 'ring-1 ring-red-500/60 shadow-[0_0_60px_-20px_rgba(220,38,38,0.8)]' : D.status === 'Warning' ? 'ring-1 ring-amber-400/40' : '';
  const top = D.active[0];
  const live = engine.simNow - r.ts <= 3 * MIN;   // a reading from the wearable in the last 3 minutes
  return (
    <section className={cx('sv-in grid grid-cols-2 gap-4 p-5 lg:grid-cols-[minmax(0,1.4fr)_repeat(3,minmax(0,1fr))_auto] lg:items-center', T.card, ring)}>
      <div className="col-span-2 min-w-0 lg:col-span-1">
        <p className={cx('text-xs', T.sub)}>{D.meta.bed} · {D.meta.age} {D.meta.sex} · {D.meta.note}</p>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className={cx('text-2xl font-bold tracking-tight', T.text)}>{D.meta.name}</h1>
          <StatusPill status={D.status} big />
        </div>
        <p className={cx('mt-2 flex items-center gap-1.5 text-xs', T.sub)}>
          <Watch size={13} aria-hidden className="shrink-0 text-red-400" />
          <span className="truncate">Smartwatch SW-{D.meta.id.slice(2)} + chest sensor</span>
          <span className={cx('ml-1 inline-flex shrink-0 items-center gap-1 font-semibold', live ? 'text-emerald-300' : T.faint)}>
            <span aria-hidden className={cx('h-1.5 w-1.5 rounded-full', live ? 'bg-emerald-400' : 'bg-zinc-500')} />{live ? 'Streaming' : 'No signal'}
          </span>
        </p>
        {top && (
          <p className={cx('mt-1 truncate text-xs', T.sub)} title={top.title}>
            {top.id} · {top.title}{top.acked ? ` · acknowledged by ${top.ackBy}` : ' · unacknowledged'}{top.escalated ? ` · escalated to ${top.escalatedTo}` : ''}
          </p>
        )}
      </div>
      <Metric label="Deterioration risk" value={pct(r.pCritical)} sub={`P(Critical) · page at ≥ ${Math.round(MODEL.tau * 100)}%`} tone={r.pCritical >= MODEL.tau ? 'text-red-300' : T.text} />
      <Metric label="NEWS2" value={`${r.news2}${r.partial ? '+' : ''}`} sub={r.partial ? `${r.params}/7 parameters` : 'reference score'} tone={r.news2 >= 7 ? 'text-red-300' : r.news2 >= 5 ? 'text-amber-300' : T.text} />
      <Metric label="Risk tier" value={D.tier.tier} sub={D.tier.reason} tone={TIER[D.tier.tier]} />
      <div className="col-span-2 flex gap-2 lg:col-span-1 lg:flex-col">
        <Btn variant="primary" disabled={!unacked.length} onClick={() => engine.acknowledge(unacked.map((a) => a.id), clinician.id)} className="flex-1">
          <CheckCheck size={16} aria-hidden />Acknowledge
        </Btn>
        <Btn variant={D.status === 'Critical' ? 'danger' : 'ghost'} disabled={!D.active.length || D.active.every((a) => a.escalated)}
          onClick={() => engine.escalate(D.active.map((a) => a.id), clinician.id)} className="flex-1">
          <ArrowUpRight size={16} aria-hidden />Escalate
        </Btn>
      </div>
    </section>
  );
}

function Metric({ label, value, sub, tone }) {
  return (
    <div className="min-w-0">
      <p className={cx('text-xs font-medium', T.sub)}>{label}</p>
      <p className={cx('mt-1 text-3xl leading-none font-bold tracking-tight tabular-nums', tone)}>{value}</p>
      <p className={cx('mt-1.5 truncate text-[11px]', T.faint)} title={sub}>{sub}</p>
    </div>
  );
}

function VitalTile({ D, k, label, value, unit }) {
  const r = D.latest;
  const keys = k === 'bp' ? ['sbp', 'dbp'] : [k];
  const tk = k === 'bp' ? 'sbp' : k;
  const frozen = keys.some((x) => r.flags.frozen.includes(x));
  const rejected = r.flags.rejected.some((x) => keys.includes(x.key));
  const missing = keys.some((x) => r.flags.missing.includes(x));
  const th = D.st.thresholds[tk];
  const val = r.s[tk];
  const out = th && val != null && ((th.low != null && val < th.low) || (th.high != null && val > th.high));
  const tr = D.trends[tk];
  const I = VITALS[tk].icon;
  const note = missing ? 'No signal' : rejected ? 'Rejected value' : frozen ? 'Frozen — excluded' : tr.label === 'No data' ? '' : `${tr.label}${tr.label !== 'Stable' ? ` ${tr.delta > 0 ? '+' : '−'}${Math.abs(tr.delta).toFixed(VITALS[tk].dp)}` : ''} · 3 h`;
  return (
    <div className={cx('sv-in flex min-w-0 flex-col p-4', T.card, out && 'ring-1 ring-amber-400/40')}>
      <div className="flex items-center gap-1.5">
        <I size={14} className={T.faint} aria-hidden />
        <span className={cx('truncate text-xs font-medium', T.sub)}>{label}</span>
        {out && <span className="ml-auto flex shrink-0 items-center gap-1 text-[11px] font-semibold text-amber-300" title="Outside this patient’s alert limit">
          <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden /><span className="hidden sm:inline">outside limit</span><span className="sr-only sm:hidden">outside limit</span></span>}
      </div>
      <p className={cx('mt-2 flex items-baseline gap-1 tabular-nums', T.text, (frozen || missing || rejected) && 'opacity-50')}>
        <span className="text-[34px] leading-none font-bold tracking-tight">{value}</span>
        <span className={cx('text-xs font-medium', T.faint)}>{unit}</span>
      </p>
      <p className={cx('mt-2 min-h-4 text-[11px]', missing || rejected || frozen ? 'font-semibold text-amber-300' : T.faint)}>{note}</p>
    </div>
  );
}

/* ── ECG (illustrative waveform driven by the HR feed) ── */
function EcgCanvas({ hr, rhythm, signal, color, onBeat }) {
  const wrapRef = useRef(null);
  const canvasRef = useRef(null);
  const live = useRef({ hr, rhythm, signal, color, onBeat });
  live.current = { hr, rhythm, signal, color, onBeat };
  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas.getContext('2d');
    const rand = mulberry32(7);
    const PX_PER_SEC = 110;
    const g = (d, mu, sd) => Math.exp(-((d - mu) ** 2) / (2 * sd * sd));
    let w = 0, h = 0, x = 0, prevY = null, simT = 0, last = performance.now(), raf = 0;
    let beats = [], nextBeat = 0.25, lastBeatFired = -1;
    const resize = () => {
      const rc = wrapRef.current.getBoundingClientRect();
      const nw = Math.max(1, Math.round(rc.width)), nh = Math.max(1, Math.round(rc.height));
      if (nw === w && nh === h) return;
      const dpr = window.devicePixelRatio || 1;
      w = nw; h = nh;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`; canvas.style.height = `${h}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      x = 0; prevY = null;
    };
    const ro = new ResizeObserver(resize);
    ro.observe(wrapRef.current);
    resize();
    const sample = (t) => {
      const s = live.current;
      if (s.signal === 'lost') return (rand() - 0.5) * 0.01;
      const bpm = clamp(s.hr || 70, 30, 220);
      while (nextBeat < t + 1.5) {
        beats.push(nextBeat);
        const rr = 60 / bpm;
        nextBeat += s.rhythm === 'af' ? rr * (0.62 + rand() * 0.76) : rr * (1 + (rand() - 0.5) * 0.04);
      }
      beats = beats.filter((b) => b > t - 1.2);
      const k = Math.sqrt(60 / bpm);
      let y = 0;
      for (const b of beats) {
        const d = t - b;
        if (d < -0.35 || d > 0.7) continue;
        if (s.rhythm !== 'af') y += 0.13 * g(d, -0.17 * k, 0.022);
        y += -0.1 * g(d, -0.028, 0.008) + 1.0 * g(d, 0, 0.011) - 0.25 * g(d, 0.03, 0.01) + 0.28 * g(d, 0.24 * k, 0.045 * k);
        if (d >= 0 && d < 0.02 && b !== lastBeatFired) { lastBeatFired = b; s.onBeat?.(); }
      }
      if (s.rhythm === 'af') y += 0.035 * Math.sin(t * 2 * Math.PI * 6.3) + 0.025 * Math.sin(t * 2 * Math.PI * 8.7 + 1);
      return y + 0.025 * Math.sin(t * 2 * Math.PI * 0.22) + (rand() - 0.5) * 0.014;
    };
    const frame = (now) => {
      const dt = Math.min(0.25, (now - last) / 1000);
      last = now;
      const steps = Math.max(1, Math.round(dt * PX_PER_SEC));
      const c = live.current.color;
      const mid = h * 0.6, amp = h * 0.42;
      ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      for (let i = 0; i < steps; i += 1) {
        simT += 1 / PX_PER_SEC;
        const nx = x + 1;
        const y = mid - sample(simT) * amp;
        ctx.clearRect(nx, 0, 16, h);
        if (prevY != null) {
          // soft glow from a wide translucent stroke under the trace (canvas shadowBlur is costly to repaint each frame)
          ctx.beginPath(); ctx.moveTo(x, prevY); ctx.lineTo(nx, y);
          ctx.strokeStyle = 'rgba(251,113,133,0.22)'; ctx.lineWidth = 6; ctx.stroke();
          ctx.strokeStyle = c; ctx.lineWidth = 2; ctx.stroke();
        }
        x = nx; prevY = y;
        if (x >= w) { x = 0; prevY = null; }
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, []);
  return (
    <div ref={wrapRef} className="absolute inset-0">
      <canvas ref={canvasRef} aria-hidden className="absolute inset-0" />
    </div>
  );
}

function EcgPanel({ D, className }) {
  const r = D.latest;
  const hr = r.d.hr;
  const signal = hr == null ? 'lost' : 'ok';
  const rhythm = D.meta.rhythm;
  const label = rhythm === 'af' ? 'Atrial fibrillation' : hr == null ? 'No signal' : hr > 100 ? 'Sinus tachycardia' : hr < 50 ? 'Sinus bradycardia' : 'Sinus rhythm';
  const heartRef = useRef(null);
  const onBeat = () => {
    const el = heartRef.current;
    if (!el) return;
    el.classList.remove('sv-beat');
    void el.offsetWidth;
    el.classList.add('sv-beat');
  };
  return (
    <Card title="ECG · Lead I" icon={HeartPulse} className={className} right={<span className={cx('text-[11px]', T.faint)}>chest sensor</span>}>
      <div className="flex items-end justify-between gap-3">
        <p className={cx('text-sm font-medium', T.sub)}>{label}</p>
        <div className="flex items-center gap-2">
          <span ref={heartRef} className="inline-flex"><HeartPulse size={22} className="text-red-400" aria-hidden /></span>
          <span className={cx('text-4xl leading-none font-bold tabular-nums', T.text)}>{fmtV('hr', hr)}</span>
          <span className={cx('text-xs', T.faint)}>bpm</span>
        </div>
      </div>
      <div className="relative mt-3 min-h-[170px] flex-1 overflow-hidden rounded-xl border border-white/[0.05] bg-black/40"
        style={{ backgroundImage: 'linear-gradient(rgba(251,113,133,0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(251,113,133,0.06) 1px, transparent 1px)', backgroundSize: '18px 18px' }}>
        <EcgCanvas hr={hr} rhythm={rhythm} signal={signal} color={T.ecg} onBeat={onBeat} />
        {signal === 'lost' && <span className="absolute top-3 left-3 inline-flex items-center gap-1.5 rounded-full bg-amber-400 px-2.5 py-1 text-xs font-bold text-amber-950"><WifiOff size={13} aria-hidden />Signal lost</span>}
      </div>
    </Card>
  );
}

/* ── Trends: small multiples on a shared time axis (one y-scale per panel; no dual axes) ── */
function TrendsChart({ history, rangeH, thresholds, now, alerts }) {
  const wrapRef = useRef(null);
  const W = useWidth(wrapRef);
  const [hover, setHover] = useState(null);
  const start = now - rangeH * 60 * MIN;
  const data = useMemo(() => history.filter((r) => r.ts >= start && r.ts <= now), [history, start, now]);
  const L = 38, R = 10, PH = 58, GAP = 26, TOP = 18, AX = 24;
  const val = (r, k) => (k === 'risk' ? (r.pCritical == null ? null : 100 * r.pCritical) : r.d[k]);
  const panels = [
    { id: 'risk', title: 'Deterioration risk', unit: '%', lines: [{ k: 'risk' }], color: T.chart.risk, fixed: [0, 100], th: { high: 100 * MODEL.tau } },
    { id: 'hr', title: 'Heart rate', unit: 'bpm', lines: [{ k: 'hr' }], color: T.chart.line, th: thresholds.hr },
    { id: 'spo2', title: 'SpO₂', unit: '%', lines: [{ k: 'spo2' }], color: T.chart.line, th: thresholds.spo2 },
    { id: 'bp', title: 'Blood pressure', unit: 'mmHg', lines: [{ k: 'sbp' }, { k: 'dbp', dash: '4 3' }], color: T.chart.line, th: thresholds.sbp },
  ];
  const H = TOP + panels.length * PH + (panels.length - 1) * GAP + AX;
  const innerW = Math.max(10, W - L - R);
  const x = (ts) => L + ((ts - start) / (now - start)) * innerW;
  const scales = panels.map((p, i) => {
    let lo = Infinity, hi = -Infinity;
    if (p.fixed) [lo, hi] = p.fixed;
    else for (const r of data) for (const ln of p.lines) { const v = val(r, ln.k); if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }
    if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
    if (p.id === 'spo2') { hi = 100; lo = Math.min(lo, 92); }
    if (!p.fixed) {
      const pad = Math.max((hi - lo) * 0.12, p.id === 'spo2' ? 1 : 3);
      lo -= pad; hi += p.id === 'spo2' ? 0 : pad;
    }
    const raw = (hi - lo) / 2;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const n = raw / mag;
    const step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * mag;
    lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
    const y0 = TOP + i * (PH + GAP);
    const y = (v) => y0 + PH - ((v - lo) / (hi - lo)) * PH;
    const ticks = [];
    for (let v = lo; v <= hi + 1e-9; v += step) ticks.push(round(v, 1));
    return { lo, hi, y0, y, ticks };
  });
  const path = (k, sc) => {
    let d = '', prevTs = null;
    for (const r of data) {
      const v = val(r, k);
      if (v == null) { prevTs = null; continue; }
      d += `${prevTs == null || r.ts - prevTs > 3 * MIN ? 'M' : 'L'}${x(r.ts).toFixed(1)},${sc.y(v).toFixed(1)}`;
      prevTs = r.ts;
    }
    return d;
  };
  const tickEvery = rangeH <= 1 ? 15 : rangeH <= 3 ? 30 : 60;
  const xTicks = [];
  for (let ts = Math.ceil(start / (tickEvery * MIN)) * tickEvery * MIN; ts <= now; ts += tickEvery * MIN) xTicks.push(ts);
  const onMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    if (px < L || px > L + innerW || !data.length) { setHover(null); return; }
    const ts = start + ((px - L) / innerW) * (now - start);
    let lo = 0, hi = data.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (data[m].ts < ts) lo = m + 1; else hi = m; }
    setHover(data[lo > 0 && Math.abs(data[lo - 1].ts - ts) < Math.abs(data[lo].ts - ts) ? lo - 1 : lo]);
  };
  const hx = hover ? x(hover.ts) : 0;
  return (
    <div ref={wrapRef} className="relative w-full">
      {W > 0 && (
        <svg width={W} height={H} role="img" aria-label={`Deterioration risk, heart rate, SpO2 and blood pressure over the last ${rangeH} hours`}
          onPointerMove={onMove} onPointerLeave={() => setHover(null)} className="block touch-none">
          {panels.map((p, i) => {
            const sc = scales[i];
            const last = [...data].reverse().find((r) => val(r, p.lines[0].k) != null);
            const limits = [p.th?.low, p.th?.high].filter((v) => v != null && v >= sc.lo && v <= sc.hi);
            const lastText = !last ? '—' : p.id === 'bp' ? `${fmtV('sbp', last.d.sbp)}/${fmtV('dbp', last.d.dbp)}` : p.id === 'risk' ? `${Math.round(val(last, 'risk'))}%` : fmtV(p.lines[0].k, last.d[p.lines[0].k]);
            return (
              <g key={p.id}>
                <text x={L} y={sc.y0 - 6} fontSize={11.5} fontWeight={600} fill={T.chart.ink2}>{p.title} · {p.unit}{p.id === 'bp' ? ' (sys — / dia - -)' : p.id === 'risk' ? ' (dotted = τ, pages)' : ''}</text>
                <text x={L + innerW} y={sc.y0 - 6} fontSize={12} fontWeight={700} textAnchor="end" fill={T.chart.ink} className="tabular-nums">{lastText}</text>
                {sc.ticks.map((tv) => (
                  <g key={tv}>
                    <line x1={L} x2={L + innerW} y1={sc.y(tv)} y2={sc.y(tv)} stroke={T.chart.grid} />
                    <text x={L - 6} y={sc.y(tv) + 4} fontSize={10.5} textAnchor="end" fill={T.chart.ink2} className="tabular-nums">{tv}</text>
                  </g>
                ))}
                {limits.map((lv) => <line key={lv} x1={L} x2={L + innerW} y1={sc.y(lv)} y2={sc.y(lv)} stroke={T.chart.limit} strokeDasharray="2 4" strokeWidth={1.25} />)}
                {p.lines.map((ln) => <path key={ln.k} d={path(ln.k, sc)} fill="none" stroke={p.color} strokeWidth={2} strokeDasharray={ln.dash} strokeLinejoin="round" strokeLinecap="round" opacity={ln.dash ? 0.75 : 1} />)}
                {hover && p.lines.map((ln) => val(hover, ln.k) != null && <circle key={ln.k} cx={hx} cy={sc.y(val(hover, ln.k))} r={4} fill={p.color} stroke="#0F0A0C" strokeWidth={2} />)}
              </g>
            );
          })}
          <line x1={L} x2={L + innerW} y1={H - AX + 2} y2={H - AX + 2} stroke={T.chart.axis} />
          {xTicks.map((ts) => <text key={ts} x={x(ts)} y={H - 7} fontSize={10.5} textAnchor="middle" fill={T.chart.ink2} className="tabular-nums">{fmtTime(ts)}</text>)}
          {alerts.filter((a) => a.ts >= start).map((a) => (
            <path key={a.id} d={`M${x(a.ts)},${H - AX - 4} l4,6 h-8 z`} fill={a.severity === 'critical' ? '#ef4444' : '#fbbf24'}><title>{`${a.id} ${a.severity} at ${fmtTime(a.ts)}`}</title></path>
          ))}
          {hover && <line x1={hx} x2={hx} y1={TOP - 4} y2={H - AX + 2} stroke={T.chart.axis} strokeWidth={1} />}
        </svg>
      )}
      {hover && (
        <div className={cx('pointer-events-none absolute top-2 z-10 w-44 rounded-xl px-3 py-2 text-xs', T.menu)} style={{ left: hx + 190 > W ? Math.max(0, hx - 188) : hx + 12 }}>
          <p className={cx('font-semibold tabular-nums', T.text)}>{fmtTime(hover.ts)}{hover.flags.late ? ' · late' : ''}</p>
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 tabular-nums">
            <dt className={T.sub}>Class</dt><dd className={cx('text-right font-semibold', STATUS[hover.cls]?.text)}>{hover.cls}</dd>
            <dt className={T.sub}>Risk</dt><dd className={cx('text-right font-semibold', T.text)}>{pct(hover.pCritical)}</dd>
            <dt className={T.sub}>HR</dt><dd className={cx('text-right font-semibold', T.text)}>{fmtV('hr', hover.d.hr)}</dd>
            <dt className={T.sub}>SpO₂</dt><dd className={cx('text-right font-semibold', T.text)}>{fmtV('spo2', hover.d.spo2)} %</dd>
            <dt className={T.sub}>BP</dt><dd className={cx('text-right font-semibold', T.text)}>{fmtV('sbp', hover.d.sbp)}/{fmtV('dbp', hover.d.dbp)}</dd>
            <dt className={T.sub}>NEWS2</dt><dd className={cx('text-right font-semibold', T.text)}>{hover.news2}{hover.partial ? '+' : ''}</dd>
          </dl>
        </div>
      )}
    </div>
  );
}

function TrendsPanel({ D, engine, className }) {
  const [rangeH, setRangeH] = useState(3);
  return (
    <Card title="Trends" icon={Activity} className={className}
      right={
        <div role="group" aria-label="Time range" className={cx('flex rounded-full p-0.5', T.chip)}>
          {[1, 3, 6].map((h) => (
            <button key={h} type="button" onClick={() => setRangeH(h)} aria-pressed={rangeH === h}
              className={cx('h-7 rounded-full px-2.5 text-xs font-semibold tabular-nums', T.focus, rangeH === h ? 'bg-zinc-100 text-zinc-950' : cx(T.sub, T.hover))}>{h}h</button>
          ))}
        </div>
      }>
      <TrendsChart history={D.st.history} rangeH={rangeH} thresholds={D.st.thresholds} now={engine.simNow} alerts={D.alerts} />
    </Card>
  );
}

const ATTR_LABEL = { hr: 'Heart rate', spo2: 'SpO₂', rr: 'Respiration', sbp: 'Blood pressure', temp: 'Temperature', o2: 'Supplemental O₂', avpu: 'Consciousness' };

function WhyPanel({ D, className }) {
  const r = D.latest;
  const attr = r.attr && Object.keys(r.attr).length ? r.attr : null;
  const items = attr ? Object.entries(attr).filter(([, v]) => v > 0.005).sort((a, b) => b[1] - a[1]).slice(0, 4) : [];
  const max = items.length ? items[0][1] : 1;
  return (
    <Card title="Why this status" icon={Cpu} className={className}>
      {r.cls === 'Normal' ? (
        <p className={cx('text-sm', T.sub)}>The model sees no sign of deterioration in the last 3 hours (risk {pct(r.pCritical)}; it pages at {Math.round(MODEL.tau * 100)}%).</p>
      ) : items.length ? (
        <>
          <p className={cx('text-xs', T.sub)}>Drop in risk if this vital had been normal for the last 3 h</p>
          <ul className="mt-3 space-y-2.5">
            {items.map(([k, v]) => (
              <li key={k} className="grid grid-cols-[7rem_1fr_2.75rem] items-center gap-3">
                <span className={cx('truncate text-sm', T.text)}>{ATTR_LABEL[k] ?? k}</span>
                <span className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]"><span className="block h-full rounded-full bg-gradient-to-r from-[#991B1B] to-[#F87171]" style={{ width: `${(v / max) * 100}%` }} /></span>
                <span className={cx('text-right text-sm font-semibold tabular-nums', T.text)}>{Math.round(v * 100)}%</span>
              </li>
            ))}
          </ul>
        </>
      ) : <p className={cx('text-sm', T.sub)}>No single vital explains this on its own — the pattern across vitals does.</p>}
      <div className={cx('mt-auto flex flex-wrap gap-x-4 gap-y-1 border-t pt-3 text-[11px]', T.divide, T.faint)}>
        <span title={r.model ?? MODEL_NAME}>Model: Smart Vitals Risk Model</span>
        <span>NEWS2 rule says: {r.ruleLabel ?? '—'}</span>
      </div>
    </Card>
  );
}

function ControlsPanel({ D, engine, clinician, running, setRunning, demo, className }) {
  const pid = D.meta.id;
  const left = demo.on && demo.nextAt ? Math.max(0, Math.round((demo.nextAt - Date.now()) / 1000)) : null;
  const events = D.events.filter((e) => e.type === 'quality' || e.type === 'fault').slice(0, 3);
  return (
    <Card title="Device check" icon={Watch} className={className}
      right={!engine.remote && (
        <Btn onClick={() => setRunning((x) => !x)} className="h-8 min-h-8 px-3 text-xs">{running ? <><Pause size={14} />Pause</> : <><Play size={14} />Resume</>}</Btn>
      )}>
      <div className={cx('mb-3 flex items-center gap-3 px-3 py-2.5', T.tile)}>
        <Siren size={16} aria-hidden className="shrink-0 text-red-400" />
        <div className="min-w-0 flex-1">
          <p className={cx('text-sm font-semibold', T.text)}>Demo alerts</p>
          <p className={cx('text-xs', T.faint)}>
            {demo.on ? <>A new deterioration on one of your patients every 2–3 min{left != null && <> · next in {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')}</>}</> : 'Off — alerts come only from the patients’ own readings'}
          </p>
        </div>
        <button type="button" role="switch" aria-checked={demo.on} aria-label="Demo alerts" onClick={() => demo.set(!demo.on)}
          className={cx('relative h-6 w-11 shrink-0 rounded-full transition', T.focus, demo.on ? 'bg-[#DC2626]' : 'bg-zinc-700')}>
          <span aria-hidden className={cx('absolute top-0.5 h-5 w-5 rounded-full bg-white transition-all', demo.on ? 'left-[22px]' : 'left-0.5')} />
        </button>
      </div>
      <p className={cx('text-xs', T.sub)}>Test how Smart Vitals handles a problem with {D.meta.name}’s wearable{engine.remote ? ' (sent to the ward gateway over MQTT)' : ''}:</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {Object.entries(FAULTS).map(([k, f]) => (
          <button key={k} type="button" title={f.hint} onClick={() => engine.injectFault(pid, k, clinician.name)}
            className={cx('inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-semibold', T.focus, k === 'acute' ? 'bg-[#DC2626]/15 text-red-200 ring-1 ring-red-500/40 hover:bg-[#DC2626]/25' : cx(T.chip, T.hover))}>
            <f.icon size={13} aria-hidden />{f.label}
          </button>
        ))}
      </div>
      <ol className="mt-3 space-y-1">
        {events.length ? events.map((e) => (
          <li key={e.id} className={cx('flex gap-2 text-xs', T.sub)}><span className={cx('tabular-nums', T.faint)}>{fmtTime(e.ts)}</span><span className="min-w-0 truncate" title={e.text}>{e.text}</span></li>
        )) : <li className={cx('text-xs', T.faint)}>Clean stream — no data-quality events.</li>}
      </ol>
    </Card>
  );
}

function MonitorView({ D, engine, clinician, running, setRunning, demo }) {
  const r = D.latest;
  if (!r) {
    return (
      <Card title={D.meta.name} icon={MonitorDot}>
        <p className={cx('text-sm', T.sub)}>Waiting for {D.meta.name}’s smartwatch to connect… If nothing arrives, check the device gateway is running.</p>
      </Card>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="xl:col-span-12"><StatusPanel D={D} engine={engine} clinician={clinician} /></div>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:col-span-12 xl:grid-cols-5">
        <VitalTile D={D} k="hr" label="Heart rate" value={fmtV('hr', r.d.hr)} unit="bpm" />
        <VitalTile D={D} k="spo2" label="SpO₂" value={fmtV('spo2', r.d.spo2)} unit="%" />
        <VitalTile D={D} k="rr" label="Respiration" value={fmtV('rr', r.d.rr)} unit="/min" />
        <VitalTile D={D} k="bp" label="Blood pressure" value={`${fmtV('sbp', r.d.sbp)}/${fmtV('dbp', r.d.dbp)}`} unit="mmHg" />
        <VitalTile D={D} k="temp" label="Temperature" value={fmtV('temp', r.d.temp)} unit="°C" />
      </div>
      <EcgPanel D={D} className="xl:col-span-5" />
      <TrendsPanel D={D} engine={engine} className="xl:col-span-7" />
      <WhyPanel D={D} className="xl:col-span-5" />
      <ControlsPanel D={D} engine={engine} clinician={clinician} running={running} setRunning={setRunning} demo={demo} className="xl:col-span-7" />
    </div>
  );
}

/* ════════════════════════════════════════════════════════════════════════
   WARD · ALERTS · RECORDS · SETTINGS
   ════════════════════════════════════════════════════════════════════════ */

function WardView({ engine, myPatients, clinician, onOpen }) {
  const hidden = PATIENTS.length - myPatients.length;
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
      {myPatients.map((pid) => {
        const D = engine.derive(pid);
        const r = D.latest ?? { pCritical: null, news2: '—', partial: false, d: {} };
        return (
          <button key={pid} type="button" onClick={() => onOpen(pid)} className={cx('sv-in flex flex-col p-5 text-left transition', T.card, T.focus, 'hover:border-white/15')}>
            <div className="flex items-center gap-3">
              <span className={cx('text-lg font-bold', T.text)}>{D.meta.name}</span>
              <span className={cx('text-xs', T.sub)}>{D.meta.bed} · {D.meta.id}</span>
              <span className="ml-auto"><StatusPill status={D.status} /></span>
            </div>
            <p className={cx('mt-1 text-xs', T.faint)}>{D.meta.age} {D.meta.sex} · {D.meta.note}</p>
            <div className="mt-4 grid grid-cols-3 gap-3">
              <Metric label="Risk" value={pct(r.pCritical)} sub="P(Critical)" tone={r.pCritical >= MODEL.tau ? 'text-red-300' : T.text} />
              <Metric label="NEWS2" value={`${r.news2}${r.partial ? '+' : ''}`} sub="reference" tone={T.text} />
              <Metric label="Tier" value={D.tier.tier} sub={`${D.active.length} active alert${D.active.length === 1 ? '' : 's'}`} tone={TIER[D.tier.tier]} />
            </div>
            <p className={cx('mt-4 text-xs tabular-nums', T.sub)}>{vitalsLine(r.d)}</p>
          </button>
        );
      })}
      {hidden > 0 && (
        <div className={cx('flex flex-col justify-center rounded-2xl border border-dashed p-6', T.divide)}>
          <Lock size={18} className={T.faint} aria-hidden />
          <p className={cx('mt-2 text-sm font-semibold', T.text)}>{hidden} other patients hidden</p>
          <p className={cx('mt-1 text-xs', T.sub)}>{clinician.name} only sees assigned patients (role-based access).</p>
        </div>
      )}
    </div>
  );
}

function AlertsView({ engine, myPatients, clinician, onOpen }) {
  const [filter, setFilter] = useState('active');
  const all = engine.alerts.filter((a) => myPatients.includes(a.patientId));
  const list = all.filter((a) => (filter === 'all' ? true : a.status === 'active'));
  return (
    <Card title="Alerts" icon={BellRing} right={
      <div role="group" aria-label="Filter" className={cx('flex rounded-full p-0.5', T.chip)}>
        {[['active', 'Active'], ['all', 'All']].map(([id, label]) => (
          <button key={id} type="button" onClick={() => setFilter(id)} aria-pressed={filter === id}
            className={cx('h-7 rounded-full px-3 text-xs font-semibold', T.focus, filter === id ? 'bg-zinc-100 text-zinc-950' : cx(T.sub, T.hover))}>{label}</button>
        ))}
      </div>
    }>
      <div className="space-y-2">
        {list.slice(0, 60).map((a) => (
          <div key={a.id} className={cx('grid gap-3 p-3.5 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center', T.tile)}>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <SevPill severity={a.severity} />
                <span className={cx('text-sm font-semibold', T.text)}>{PATIENT_BY_ID[a.patientId].name}</span>
                <span className={cx('text-xs tabular-nums', T.faint)}>{a.patientId} · {a.id} · {fmtTime(a.ts)}</span>
              </div>
              <p className={cx('mt-1 text-sm', T.text)}>{a.title}</p>
              <p className={cx('mt-0.5 text-xs tabular-nums', T.sub)}>{vitalsLine(a.vitals)}</p>
              <p className={cx('mt-0.5 text-xs', T.faint)}>
                {a.status === 'active' ? 'Active' : `Resolved ${fmtTime(a.resolvedTs)} — ${a.resolution}`}
                {a.acked ? ` · acknowledged by ${a.ackBy}` : ''}{a.escalated ? ` · ${a.autoEscalated ? 'auto-' : ''}escalated to ${a.escalatedTo}` : ''}
              </p>
            </div>
            <div className="flex gap-2">
              <Btn onClick={() => onOpen(a.patientId)} className="h-8 min-h-8 text-xs">View</Btn>
              <Btn variant="primary" disabled={a.acked || a.status !== 'active'} onClick={() => engine.acknowledge([a.id], clinician.id)} className="h-8 min-h-8 text-xs"><Check size={14} />Ack</Btn>
              <Btn variant={a.severity === 'critical' ? 'danger' : 'ghost'} disabled={a.escalated || a.status !== 'active'} onClick={() => engine.escalate([a.id], clinician.id)} className="h-8 min-h-8 text-xs"><ArrowUpRight size={14} />Escalate</Btn>
            </div>
          </div>
        ))}
        {!list.length && <p className={cx('p-6 text-center text-sm', T.tile, T.sub)}>No {filter === 'active' ? 'active ' : ''}alerts for your patients.</p>}
      </div>
    </Card>
  );
}

function ModelSummary({ engine }) {
  const m = engine.remote ? engine.modelCard : null;
  const test = engine.remote ? m?.test_metrics_deployment_policy : MODEL.test;
  const stats = [
    ['Model', 'Smart Vitals Risk Model'],
    ['Live input', 'Patient wearable telemetry'],
    ['Critical detection (recall)', pct(test?.critical_recall)],
    ['Overall score (F1)', test?.macro_f1 != null ? test.macro_f1.toFixed(2) : '—'],
  ];
  return (
    <Card title="Model summary" icon={Cpu}>
      <dl className="grid grid-cols-2 gap-2">
        {stats.map(([k, v]) => (
          <div key={k} className={cx('px-3.5 py-3', T.tile)}>
            <dt className={cx('text-xs', T.sub)}>{k}</dt>
            <dd className={cx('mt-1 truncate text-base font-bold tabular-nums', T.text)} title={v}>{v}</dd>
          </div>
        ))}
      </dl>
      <p className={cx('mt-3 text-xs', T.faint)}>Scores measured on simulated test patients · supports, never replaces, clinical judgement.</p>
    </Card>
  );
}

function HistoryExport({ engine, selectedId }) {
  const [msg, setMsg] = useState('');
  const st = engine.patients[selectedId];
  const csv = () => engine.historyCsv(selectedId);
  const copy = async () => {
    try { await navigator.clipboard.writeText(csv()); setMsg('CSV copied.'); } catch { setMsg('Clipboard unavailable here — use Download.'); }
  };
  const download = () => {
    try {
      const url = URL.createObjectURL(new Blob([csv()], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url; a.download = `${selectedId}-history.csv`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setMsg('Download started.');
    } catch { setMsg('Download blocked here — use Copy.'); }
  };
  return (
    <Card title="History export" icon={Download}>
      <div className="flex flex-wrap items-center gap-3">
        <p className="min-w-0 flex-1 text-sm"><span className={cx('font-semibold', T.text)}>{st.meta.name}</span><span className={T.sub}> · {st.history.length} wearable readings</span></p>
        <div className="flex gap-2">
          <Btn onClick={copy}><Copy size={14} />Copy CSV</Btn>
          <Btn onClick={download}><Download size={14} />Download</Btn>
        </div>
      </div>
      {msg && <p className={cx('mt-2 text-xs', T.faint)} role="status">{msg}</p>}
    </Card>
  );
}

/* One look-up for every activity badge: colour never carries meaning alone (icon + word). */
const BADGE = {
  Critical:     { icon: Siren,             cls: 'bg-red-500/15 text-red-300 ring-red-400/30' },
  Warning:      { icon: TriangleAlert,     cls: 'bg-amber-400/10 text-amber-300 ring-amber-400/30' },
  Resolved:     { icon: CircleCheck,       cls: 'bg-emerald-400/10 text-emerald-300 ring-emerald-400/30' },
  Acknowledged: { icon: CheckCheck,        cls: 'bg-white/[0.05] text-zinc-200 ring-white/15' },
  Escalated:    { icon: ArrowUpRight,      cls: 'bg-white/[0.05] text-zinc-200 ring-white/15' },
  'Sign-in':    { icon: LogIn,             cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
  Access:       { icon: Eye,               cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
  Limits:       { icon: SlidersHorizontal, cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
  Data:         { icon: Database,          cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
  'Device test': { icon: Watch,            cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
  System:       { icon: Info,              cls: 'bg-white/[0.04] text-zinc-400 ring-white/10' },
};
function Badge({ kind }) {
  const b = BADGE[kind] ?? BADGE.System;
  const I = b.icon;
  return <span className={cx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ring-1', b.cls)}><I size={11} aria-hidden />{kind}</span>;
}

const RESOLUTION = { 'Recovered — episode closed': 'Back to normal', 'Superseded by Critical': 'Upgraded to Critical', 'Back within custom limits': 'Back within limits' };
const plainResolution = (why) => RESOLUTION[why] ?? (why ? why.replace(/\s*\(.*\)$/, '') : 'Closed');

/** Alert lifecycle (raised → acknowledged/escalated → resolved) as one-line entries; "All activity"
 *  adds the rest of the audit trail (sign-ins, record access, limit changes) in the same format. */
function activityRows(engine, myPatients, now, all) {
  const rows = [];
  for (const a of engine.alerts) {
    if (!myPatients.includes(a.patientId)) continue;
    const after = (t) => Math.max(t, a.ts);   // follow-ups never sort before the alert they belong to
    rows.push({ id: `${a.id}-r`, ts: a.ts, ord: 0, pid: a.patientId, kind: SEV[a.severity], text: triggerSummary(a) });
    if (a.acked && a.ackTs) rows.push({ id: `${a.id}-a`, ts: after(a.ackTs), ord: 1, pid: a.patientId, kind: 'Acknowledged', text: a.ackBy ? `By ${a.ackBy}` : 'Acknowledged' });
    if (a.escalated && a.escalatedTs) rows.push({ id: `${a.id}-e`, ts: after(a.escalatedTs), ord: 2, pid: a.patientId, kind: 'Escalated', text: `${a.autoEscalated ? 'Auto-escalated' : 'Escalated'} to outreach team` });
    if (a.status === 'resolved' && a.resolvedTs) rows.push({ id: `${a.id}-x`, ts: after(a.resolvedTs), ord: 3, pid: a.patientId, kind: 'Resolved', text: plainResolution(a.resolution) });
  }
  if (all) {
    const KIND = { auth: 'Sign-in', access: 'Access', threshold: 'Limits', quality: 'Data', fault: 'Device test', system: 'System' };
    for (const e of engine.audit) {
      const kind = KIND[e.type];
      if (!kind || (e.patientId && !myPatients.includes(e.patientId))) continue;
      const text = e.type === 'access' ? (e.text.startsWith('200') ? `Record opened by ${e.actor}` : `Access denied — not assigned to ${e.actor}`)
        : e.type === 'threshold' ? `Alert limits updated by ${e.actor}`
        : e.type === 'fault' ? ((k) => FAULTS[k]?.label ?? k)(e.text.replace(/^(Fault injected for demo|Device test): /, ''))
        : e.type === 'system' ? 'Monitoring started'
        : e.text;
      rows.push({ id: e.id, ts: e.ts, pid: e.patientId ?? null, kind, text });
    }
  }
  return rows.filter((r) => r.ts <= now).sort((x, y) => y.ts - x.ts || (y.ord ?? 0) - (x.ord ?? 0)).slice(0, 120);
}

function ActivityLog({ engine, myPatients }) {
  const [all, setAll] = useState(false);
  const rows = activityRows(engine, myPatients, engine.simNow, all);
  const seg = (on) => cx('rounded-full px-3 py-1 text-xs font-semibold transition', T.focus, on ? 'bg-zinc-100 text-zinc-950' : cx('text-zinc-300', T.hover));
  return (
    <Card title="Activity" icon={Activity} className="xl:col-span-7"
      right={(
        <div role="group" aria-label="Activity filter" className="flex rounded-full border border-white/10 bg-black/30 p-0.5">
          <button type="button" aria-pressed={!all} onClick={() => setAll(false)} className={seg(!all)}>Alerts</button>
          <button type="button" aria-pressed={all} onClick={() => setAll(true)} className={seg(all)}>All activity</button>
        </div>
      )}>
      {rows.length === 0 ? <p className={cx('py-6 text-center text-sm', T.sub)}>No activity yet.</p> : (
        <ol className="sv-scroll max-h-[560px] overflow-y-auto pr-1">
          {rows.map((r) => (
            <li key={r.id} className={cx('grid grid-cols-[3rem_4.75rem_7.5rem_minmax(0,1fr)] items-center gap-2 border-b px-1.5 py-2 text-sm last:border-0', T.divide)}>
              <span className={cx('tabular-nums text-xs', T.faint)}>{fmtTime(r.ts)}</span>
              <span className={cx('truncate text-xs font-semibold', T.text)}>{r.pid ? PATIENT_BY_ID[r.pid]?.name ?? r.pid : '—'}</span>
              <span><Badge kind={r.kind} /></span>
              <span className={cx('truncate', T.sub)} title={r.text}>{r.text}</span>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function RecordsView({ engine, myPatients, selectedId }) {
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="flex flex-col gap-4 xl:col-span-5">
        <ModelSummary engine={engine} />
        <HistoryExport engine={engine} selectedId={selectedId} />
      </div>
      <ActivityLog engine={engine} myPatients={myPatients} />
    </div>
  );
}

function ThresholdEditor({ engine, pid, clinician }) {
  const st = engine.patients[pid];
  const [draft, setDraft] = useState(() => JSON.parse(JSON.stringify(st.thresholds)));
  const [saved, setSaved] = useState('');
  useEffect(() => { setDraft(JSON.parse(JSON.stringify(engine.patients[pid].thresholds))); setSaved(''); }, [pid, engine]);
  const keys = thresholdKeys(st.meta);
  const errors = keys.flatMap((k) => {
    const d = draft[k];
    const [lo, hi] = VITALS[k].plausible;
    const e = [];
    if (d.low != null && d.high != null && d.low >= d.high) e.push(`${VITALS[k].short}: low must be below high`);
    for (const v of [d.low, d.high]) if (v != null && (v < lo || v > hi)) e.push(`${VITALS[k].short}: ${v} outside ${lo}–${hi}`);
    return e;
  });
  const set = (k, side, val) => setDraft((d) => ({ ...d, [k]: { ...d[k], [side]: val === '' ? null : Number(val) } }));
  return (
    <div>
      <div className="space-y-1.5">
        {keys.map((k) => (
          <div key={k} className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2">
            <span className={cx('text-sm', T.text)}>{VITALS[k].label} <span className={cx('text-xs', T.faint)}>{VITALS[k].unit}</span></span>
            {['low', 'high'].map((side) => (
              <label key={side} className={cx('flex items-center gap-1.5 text-xs', T.faint)}>{side === 'low' ? 'Low' : 'High'}
                <input type="number" inputMode="decimal" step={VITALS[k].dp ? 0.1 : 1} value={draft[k][side] ?? ''} placeholder="off" onChange={(e) => set(k, side, e.target.value)}
                  className={cx('h-9 w-20 rounded-lg px-2 text-right text-sm tabular-nums', T.input, T.focus)} />
              </label>
            ))}
          </div>
        ))}
      </div>
      {errors.length > 0 && <ul className="mt-2 space-y-0.5 text-xs font-semibold text-red-300">{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
      <div className="mt-3 flex flex-wrap gap-2">
        <Btn variant="primary" disabled={errors.length > 0} onClick={() => Promise.resolve(engine.setThresholds(pid, draft, clinician.id))
          .then((ok) => ok && setSaved(`Saved ${fmtTime(engine.simNow)}${engine.remote ? ' on the server' : ''} — audit logged.`))}><Save size={15} />Save</Btn>
        <Btn onClick={() => setDraft(defaultThresholdsFor(st.meta))}><RotateCcw size={15} />Defaults</Btn>
      </div>
      <p className={cx('mt-2 text-xs', T.faint)}>{saved || 'A breach raises a Warning; during an open episode it is grouped into it.'}</p>
    </div>
  );
}

function decodeJwt(token) {
  try { return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))); } catch { return null; }
}

function SettingsView({ engine, clinician, selectedId, session, onSignOut, wsStatus }) {
  const [probe, setProbe] = useState(null);
  const other = CLINICIANS.find((c) => c.id !== clinician.id);
  const foreign = other.patients[0];
  const claims = session ? decodeJwt(session.token) : null;
  const testRbac = async () => {
    if (!session) { setProbe(engine.requestPatient(clinician.id, foreign) ? { ok: true, text: '200 OK' } : { ok: false, text: `403 Forbidden — ${PATIENT_BY_ID[foreign].name} is not assigned to ${clinician.name}. Logged.` }); return; }
    try { await engine.api.patient(foreign); setProbe({ ok: true, text: '200 OK (unexpected — check RBAC)' }); }
    catch (e) { setProbe({ ok: e.status !== 403, text: `${e.status} from the API — ${e.message}. Logged by the server.` }); }
  };
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
      <Card title="Session" icon={KeyRound}>
        <p className={cx('text-sm font-semibold', T.text)}>{clinician.name}</p>
        <p className={cx('text-xs', T.sub)}>{clinician.title} · {clinician.ward} · {clinician.patients.map((p) => PATIENT_BY_ID[p].name).join(', ')}</p>
        <dl className="mt-3 grid grid-cols-[6rem_1fr] gap-y-1.5 text-xs">
          <dt className={T.faint}>Mode</dt><dd className={T.text}>{session ? `Live API · ${session.apiUrl}` : 'Offline · wearable stream and risk model in this browser'}</dd>
          {session && <><dt className={T.faint}>Token</dt><dd className={T.text}>JWT · role {claims?.role ?? 'clinician'} · expires {new Date(session.expiresAt).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}</dd></>}
          {session && <><dt className={T.faint}>Live link</dt><dd className={wsStatus === 'connected' ? 'text-emerald-300' : 'text-amber-300'}>{wsStatus === 'connected' ? 'WebSocket connected' : wsStatus === 'unauthorised' ? 'Session expired — sign in again' : 'Reconnecting… (the ward gateway keeps alerting locally)'}</dd></>}
        </dl>
        <Btn className="mt-4" onClick={onSignOut}><LogOut size={15} />Sign out</Btn>
      </Card>

      <Card title={`Alert limits · ${PATIENT_BY_ID[selectedId].name}`} icon={Gauge}>
        <ThresholdEditor key={`${selectedId}-${session ? 'api' : 'local'}`} engine={engine} pid={selectedId} clinician={clinician} />
      </Card>

      <Card title="Access control" icon={Lock}>
        <p className={cx('text-sm', T.sub)}>Clinicians only see patients assigned to them. Try opening a patient from another ward:</p>
        <Btn className="mt-3 w-full" onClick={testRbac}><Lock size={15} />Test access: open {PATIENT_BY_ID[foreign].name}</Btn>
        {probe && <p className={cx('mt-2 rounded-lg px-3 py-2 text-xs font-semibold', probe.ok ? 'bg-emerald-400/10 text-emerald-300' : 'bg-[#DC2626] text-white')}>{probe.text}</p>}
        <p className={cx('mt-4 text-xs', T.faint)}>Prototype: patients are numbered and all wearable data is simulated — no real patient data (R7). Every sign-in, access, acknowledgement, escalation and limit change is audited.</p>
      </Card>
    </div>
  );
}

/* ════════════════════════════════════════════════════════════════════════
   SIGN-IN
   ════════════════════════════════════════════════════════════════════════ */

function SignInPage({ apiUrl, setApiUrl, onApiSignIn, onLocalSignIn }) {
  const [mode, setMode] = useState(DEMO_AUTH ? 'local' : 'api');
  const [apiState, setApiState] = useState('checking');
  const [user, setUser] = useState(DEFAULT_USERNAME);
  const [pass, setPass] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [advanced, setAdvanced] = useState(false);
  const userRef = useRef(null);
  const passRef = useRef(null);

  // Is the API reachable? If so, prefer real authentication.
  useEffect(() => {
    let alive = true;
    setApiState('checking');
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 2000);
    fetch(`${apiUrl.replace(/\/$/, '')}/api/health`, { signal: ctl.signal })
      .then((r) => { if (alive) { setApiState(r.ok ? 'online' : 'offline'); if (r.ok) setMode('api'); } })
      .catch(() => alive && setApiState('offline'))
      .finally(() => clearTimeout(timer));
    return () => { alive = false; clearTimeout(timer); ctl.abort(); };
  }, [apiUrl]);
  useEffect(() => { (user ? passRef : userRef).current?.focus(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (e) => {
    e.preventDefault();
    const u = user.trim().toLowerCase();
    setError('');
    if (!u || !pass) { setError('Enter your username and password.'); return; }
    setBusy(true);
    try {
      if (mode === 'api') {
        const msg = await onApiSignIn(u, pass);
        if (msg) setError(msg);
      } else {
        const c = CLINICIANS.find((x) => x.username === u);
        if (loginGuard.locked(u)) { setError('Too many failed attempts — wait 5 minutes.'); return; }
        const ok = c && DEMO_AUTH && (await verifyDemoPassword(DEMO_AUTH, pass));
        if (!ok) { loginGuard.fail(u); setError('Incorrect username or password.'); setPass(''); return; }
        loginGuard.reset(u);
        onLocalSignIn(c.id);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const field = cx('mt-1.5 h-11 w-full rounded-xl px-3.5 text-[15px]', T.input, T.focus);
  return (
    <div className="grid min-h-screen place-items-center px-4 py-10">
      <div className="w-full max-w-[420px]">
        <div className="mb-7 flex items-center justify-center gap-3">
          <span className={cx('grid h-11 w-11 place-items-center rounded-2xl shadow-[0_10px_30px_-8px_rgba(220,38,38,0.8)]', T.brand)}>
            <Activity size={22} className="text-white" strokeWidth={2.5} aria-hidden />
          </span>
          <div className="leading-tight">
            <p className={cx('text-lg font-bold tracking-tight', T.text)}>Smart Vitals</p>
            <p className={cx('text-xs', T.faint)}>MedLink Community Health Trust</p>
          </div>
        </div>

        <form onSubmit={submit} className={cx('sv-in p-7', T.card)} aria-labelledby="sv-signin-title">
          <h1 id="sv-signin-title" className={cx('text-xl font-bold tracking-tight', T.text)}>Clinician sign-in</h1>
          <p className={cx('mt-1 text-sm', T.sub)}>Sign in to see the patients assigned to you.</p>

          <div role="radiogroup" aria-label="Sign-in mode" className={cx('mt-5 grid grid-cols-2 rounded-full p-1', T.chip)}>
            {[['api', 'Live API'], ['local', 'Offline demo']].map(([id, label]) => (
              <button key={id} type="button" role="radio" aria-checked={mode === id} onClick={() => { setMode(id); setError(''); }}
                className={cx('h-8 rounded-full text-xs font-semibold transition', T.focus, mode === id ? 'bg-zinc-100 text-zinc-950' : cx(T.sub, T.hover))}>{label}</button>
            ))}
          </div>
          <p className={cx('mt-2 flex items-center gap-1.5 text-[11px]', T.faint)}>
            {mode === 'api' ? (
              <><span className={cx('h-1.5 w-1.5 rounded-full', apiState === 'online' ? 'bg-emerald-400' : apiState === 'checking' ? 'bg-zinc-500' : 'bg-amber-400')} />
                {apiState === 'online' ? 'API reachable — server checks your password (bcrypt + JWT)' : apiState === 'checking' ? 'Checking the API…' : 'API not reachable — start it, or use Offline demo'}</>
            ) : (
              <><span className="h-1.5 w-1.5 rounded-full bg-zinc-500" />Wearable stream runs in this browser · no server needed</>
            )}
          </p>

          <label className={cx('mt-5 block text-xs font-semibold', T.sub)}>Username
            <input ref={userRef} value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" autoCapitalize="none" spellCheck={false} placeholder="e.g. tonim" className={field} />
          </label>
          <label className={cx('mt-3 block text-xs font-semibold', T.sub)}>Password
            <span className="relative block">
              <input ref={passRef} type={show ? 'text' : 'password'} value={pass} onChange={(e) => setPass(e.target.value)} autoComplete="current-password" className={cx(field, 'pr-11')} />
              <button type="button" onClick={() => setShow((x) => !x)} aria-label={show ? 'Hide password' : 'Show password'}
                className={cx('absolute top-1/2 right-2 mt-[3px] grid h-8 w-8 -translate-y-1/2 place-items-center rounded-lg', T.sub, T.hover, T.focus)}>
                {show ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </span>
          </label>

          {mode === 'api' && (
            <div className="mt-2">
              <button type="button" onClick={() => setAdvanced((x) => !x)} className={cx('text-[11px] underline-offset-2 hover:underline', T.faint)}>{advanced ? 'Hide' : 'Change'} API address</button>
              {advanced && <input value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} aria-label="API address" className={cx(field, 'h-9 text-sm')} />}
            </div>
          )}
          {mode === 'local' && !DEMO_AUTH && (
            <p className="mt-3 text-xs font-semibold text-amber-300">Offline demo sign-in isn’t configured for this build. Run python -m app.make_env, then rebuild the dashboard.</p>
          )}
          {error && <p role="alert" className="mt-3 rounded-lg bg-[#DC2626]/15 px-3 py-2 text-xs font-semibold text-red-200 ring-1 ring-red-500/30">{error}</p>}

          <Btn type="submit" variant="primary" disabled={busy} className="mt-5 h-11 w-full text-[15px]"><LogIn size={16} />{busy ? 'Signing in…' : 'Sign in'}</Btn>
        </form>

        <p className={cx('mt-5 text-center text-[11px] leading-relaxed', T.faint)}>
          Accounts: tonim (Ward 4 · Patients 1–3) · tom.whitfield (Ward 2 · Patients 4–5)<br />
          Prototype · simulated wearable data, no real patients · every sign-in is audited
        </p>
      </div>
    </div>
  );
}

/* ════════════════════════════════════════════════════════════════════════
   ROOT
   ════════════════════════════════════════════════════════════════════════ */

export default function SmartVitalsDashboard() {
  const [localEngine] = useState(() => new MonitoringEngine());
  const [session, setSession] = useState(null);          // Live API: { apiUrl, token, expiresAt, clinician, engine } — memory only
  const [localUserId, setLocalUserId] = useState(null);  // Offline demo: signed-in clinician id
  const engine = session?.engine ?? localEngine;
  const version = useSyncExternalStore(engine.subscribe, engine.getVersion);
  const [view, setView] = useState('monitor');
  const [selectedId, setSelectedId] = useState('P-001');
  const [running, setRunning] = useState(true);
  const [apiUrl, setApiUrl] = useState(DEFAULT_API_URL);
  const [wsStatus, setWsStatus] = useState('idle');
  const [queue, setQueue] = useState([]);            // emergency pop-up: alert ids, newest first
  const [dismissed, setDismissed] = useState([]);    // hidden with Dismiss but not yet acknowledged
  const signedIn = !!(session || localUserId);
  const baseClin = CLINICIANS.find((c) => c.id === (session?.clinician.id ?? localUserId)) ?? CLINICIANS[0];
  const clinician = session ? { ...baseClin, ...session.clinician } : baseClin;
  const myPatients = clinician.patients;

  useEffect(() => { document.documentElement.style.background = '#070709'; }, []);
  useEffect(() => {
    if (!myPatients.includes(selectedId)) setSelectedId(myPatients[0]);
    setQueue([]); setDismissed([]);
  }, [clinician.id, session]); // eslint-disable-line react-hooks/exhaustive-deps

  // offline demo: one simulated minute every 2 s while signed in. In Live API mode the ward gateway drives the clock.
  const simActive = running && !!localUserId && !session;
  useEffect(() => {
    if (!simActive) return undefined;
    const id = setInterval(localEngine.tick, 2000);
    return () => clearInterval(id);
  }, [simActive, localEngine]);

  useLiveSocket({ engine: session?.engine, apiUrl: session?.apiUrl, token: session?.token, onStatus: setWsStatus });

  /** Live API sign-in: returns an error message, or null on success. */
  const apiSignIn = async (username, password) => {
    try {
      const auth = await signIn(apiUrl, username, password);
      const remote = await loadRemoteEngine(apiUrl, auth);
      setSession({ apiUrl, token: auth.access_token, expiresAt: auth.expires_at, clinician: auth.clinician, engine: remote });
      setSelectedId(auth.clinician.patients[0]);
      setView('monitor');
      return null;
    } catch (e) {
      return e.status === 401 ? 'Incorrect username or password.' : e.status === 429 ? 'Too many failed attempts — wait 5 minutes.'
        : `Could not reach the API at ${apiUrl} (${e.message}). Is it running, and is this page’s origin in SV_CORS_ORIGINS?`;
    }
  };
  const localSignIn = (id) => {
    const c = CLINICIANS.find((x) => x.id === id);
    localEngine._log({ type: 'auth', level: 'info', actor: c.name, text: `${c.name} signed in` });
    setLocalUserId(id);
    setSelectedId(c.patients[0]);
    setView('monitor');
  };
  const signOut = () => {
    if (!session && localUserId) localEngine._log({ type: 'auth', level: 'info', actor: clinician.name, text: `${clinician.name} signed out` });
    setSession(null);
    setLocalUserId(null);
    setWsStatus('idle');
    setQueue([]); setDismissed([]);
  };

  // R4: new Warning/Critical alerts pop up only for the signed-in, assigned clinician (the server routes them the same way)
  const clinRef = useRef(null);
  clinRef.current = signedIn ? clinician.id : null;
  useEffect(() => engine.onAlert((a) => {
    if (a.clinicianId !== clinRef.current) return;
    setQueue((q) => [a.id, ...q.filter((id) => id !== a.id)].slice(0, 20));
  }), [engine]);

  // Demo alerts (for presenting the prototype): every 2–3 minutes, inject an acute deterioration into one of the
  // signed-in clinician's patients that has no open alert, through the same path as the "Acute deterioration" button
  // (logged as a device test in the audit trail). Waits while a pop-up is open so alerts don't pile up.
  const [demoOn, setDemoOnState] = useState(() => { try { return localStorage.getItem('sv-demo-alerts') !== 'off'; } catch { return true; } });
  const setDemoOn = (on) => { setDemoOnState(on); try { localStorage.setItem('sv-demo-alerts', on ? 'on' : 'off'); } catch { /* storage unavailable */ } };
  const [demoNextAt, setDemoNextAt] = useState(null);
  const demoRef = useRef({ turn: 0, popup: false, pids: [], actor: '' });
  demoRef.current.pids = myPatients;
  demoRef.current.actor = clinician?.name ?? '';
  const streaming = session ? wsStatus === 'connected' : simActive;
  useEffect(() => {
    if (!signedIn || !demoOn || !streaming) { setDemoNextAt(null); return undefined; }
    let nextAt = Date.now() + DEMO_FIRST_MS;
    setDemoNextAt(nextAt);
    const later = (ms) => { nextAt = Date.now() + ms; setDemoNextAt(nextAt); };
    const id = setInterval(() => {
      if (Date.now() < nextAt) return;
      const d = demoRef.current;
      if (d.popup) { later(20_000); return; }
      const open = (pid) => engine.alerts.some((a) => a.patientId === pid && a.status === 'active');
      const n = d.pids.length;
      const k = [...Array(n).keys()].map((i) => (d.turn + i) % n).find((i) => !open(d.pids[i]));
      if (k === undefined) { later(20_000); return; }
      d.turn = (k + 1) % n;
      engine.injectFault(d.pids[k], 'acute', d.actor);
      later(DEMO_GAP_MS[0] + Math.random() * (DEMO_GAP_MS[1] - DEMO_GAP_MS[0]));
    }, 1000);
    return () => clearInterval(id);
  }, [signedIn, demoOn, streaming, engine, clinician?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const selected = myPatients.includes(selectedId) ? selectedId : myPatients[0];
  const D = useMemo(() => engine.derive(selected), [engine, selected, version]); // eslint-disable-line react-hooks/exhaustive-deps
  const myAlerts = engine.alerts.filter((a) => myPatients.includes(a.patientId));
  const unread = myAlerts.filter((a) => !a.read && a.status === 'active').length;
  const activeCount = myAlerts.filter((a) => a.status === 'active' && !a.acked).length;
  const openPatient = (pid) => {
    if (!engine.requestPatient(clinician.id, pid)) return;
    setSelectedId(pid);
    setView('monitor');
  };
  // the pop-up always reads the alert's current state, so one acknowledged elsewhere (Alerts tab, another device) disappears
  const live = (id) => engine.alerts.find((x) => x.id === id);
  const stillOpen = (a) => a && a.status === 'active' && !a.acked;
  const popups = queue.map(live).filter((a) => stillOpen(a) && !dismissed.includes(a.id))
    .sort((x, y) => RANK[SEV[y.severity]] - RANK[SEV[x.severity]] || y.ts - x.ts);
  const current = popups[0] ?? null;
  const pending = dismissed.some((id) => stillOpen(live(id)));
  const emergency = current ? 'alert' : pending ? 'pending' : null;
  demoRef.current.popup = !!current;
  const drop = (id) => setQueue((q) => q.filter((x) => x !== id));
  const onAck = (a) => { engine.acknowledge([a.id], clinician.id); drop(a.id); };
  const onEscalate = (a) => { engine.acknowledgeAndEscalate([a.id], clinician.id); drop(a.id); };
  const onDismiss = (a) => { setDismissed((d) => [...d.filter((x) => x !== a.id), a.id].slice(-50)); drop(a.id); };
  const titles = { ward: 'Ward', alerts: 'Alerts', records: 'Records', settings: 'Settings' };
  const shell = { fontFamily: "'Manrope Variable', 'Manrope', ui-sans-serif, system-ui, -apple-system, 'Segoe UI', sans-serif", colorScheme: 'dark' };

  if (!signedIn) {
    return (
      <div className="relative min-h-screen overflow-x-clip text-zinc-100 antialiased" style={shell}>
        <GlobalStyles />
        <Backdrop status="Normal" />
        <SignInPage apiUrl={apiUrl} setApiUrl={setApiUrl} onApiSignIn={apiSignIn} onLocalSignIn={localSignIn} />
      </div>
    );
  }

  return (
    <div className="relative min-h-screen overflow-x-clip text-zinc-100 antialiased" style={shell}>
      <GlobalStyles />
      <Backdrop status={view === 'monitor' ? D.status : 'Normal'} emergency={emergency} />
      <div inert={current ? true : undefined}>
        <Header engine={engine} myPatients={myPatients} selectedId={selected} onSelect={openPatient} clinician={clinician} unread={unread}
          onBell={() => { engine.markRead(myPatients); setView('alerts'); }} view={view} setView={setView} wsStatus={wsStatus} running={simActive} onSignOut={signOut} />
        <Notice engine={engine} />
        <Rail view={view} setView={setView} activeCount={activeCount} />
        <main className="px-3 pt-4 pb-10 sm:px-5 md:pl-24">
          {titles[view] && <h1 className={cx('mb-4 text-xl font-bold tracking-tight', T.text)}>{titles[view]}</h1>}
          {view === 'monitor' && <MonitorView D={D} engine={engine} clinician={clinician} running={simActive} setRunning={setRunning}
            demo={{ on: demoOn, set: setDemoOn, nextAt: demoNextAt }} />}
          {view === 'ward' && <WardView engine={engine} myPatients={myPatients} clinician={clinician} onOpen={openPatient} />}
          {view === 'alerts' && <AlertsView engine={engine} myPatients={myPatients} clinician={clinician} onOpen={openPatient} />}
          {view === 'records' && <RecordsView engine={engine} myPatients={myPatients} selectedId={selected} />}
          {view === 'settings' && <SettingsView engine={engine} clinician={clinician} selectedId={selected} session={session} onSignOut={signOut} wsStatus={wsStatus} />}
        </main>
      </div>
      {current && <EmergencyAlert alert={current} position={1} total={popups.length} onAck={onAck} onEscalate={onEscalate} onDismiss={onDismiss} />}
    </div>
  );
}
