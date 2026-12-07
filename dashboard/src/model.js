/**
 * model.js — runs the trained Smart Vitals model in the browser (local mode) with no server.
 *
 * JavaScript twin of src/features.py (stream_features) and src/export_model.py (predict_proba_json).
 * The model itself is models/smartvitals_model.json, exported by `python -m src.train` from the
 * HistGradientBoosting classifier trained on simulated patient data (dataset provenance and licence: data/DATA_CARD.md).
 * tests/test_model_parity.py runs this file under Node and checks it matches Python exactly.
 *
 * History entries: { ts: epoch ms, v: { hr, spo2, rr, sbp, dbp, temp } } — cleaned values
 * (rejected / frozen / missing = null), sorted by ts.
 */

const MIN = 60_000;
export const WINDOW_MIN = 5;
export const LAGS_H = [1, 3];
const KEY = { hr_bpm: 'hr', spo2_pct: 'spo2', resp_bpm: 'rr', sbp_mmhg: 'sbp', dbp_mmhg: 'dbp', temp_c: 'temp' };
const VITALS = ['hr', 'spo2', 'rr', 'sbp', 'dbp', 'temp'];
const TREND = ['hr', 'spo2', 'rr', 'sbp', 'temp'];
const RANK = { Normal: 0, Warning: 1, Critical: 2 };
/** Clinically normal reference used for counterfactual attribution (each scores 0 in NEWS2). */
export const NORMAL_REF = { hr: 75, spo2: 97, rr: 16, sbp: 120, dbp: 78, temp: 37 };
export const ATTR_GROUPS = { hr: ['hr'], spo2: ['spo2'], rr: ['rr'], sbp: ['sbp', 'dbp'], temp: ['temp'], o2: [] };

/** Mean of each vital over readings with end − 5 min < ts ≤ end (null where nothing valid) — the 1 h / 3 h reference values. */
export function windowMeans(hist, i, end, override = null) {
  const sum = {}, n = {};
  let j = i;
  while (j + 1 < hist.length && hist[j + 1].ts <= end) j += 1;   // never look past `end`
  // walk back to the first reading inside the window, then add forwards (same order as numpy)
  let k = j;
  while (k >= 0 && hist[k].ts > end) k -= 1;
  let start = k;
  while (start - 1 >= 0 && hist[start - 1].ts > end - WINDOW_MIN * MIN) start -= 1;
  if (k < 0 || hist[start].ts <= end - WINDOW_MIN * MIN) return Object.fromEntries(VITALS.map((v) => [v, null]));
  for (let m = start; m <= k; m += 1) {
    for (const v of VITALS) {
      let x = hist[m].v[v];
      if (x == null || Number.isNaN(x)) continue;
      if (override && override[v] != null) x = override[v];
      sum[v] = (sum[v] ?? 0) + x;
      n[v] = (n[v] ?? 0) + 1;
    }
  }
  return Object.fromEntries(VITALS.map((v) => [v, n[v] ? sum[v] / n[v] : null]));
}

/** Feature vector (doc.features order) for history row i — same definitions as src/features.py. */
export function featureVector(doc, hist, i, onOxygen, override = null) {
  const end = hist[i].ts;
  const cur = {};                                   // the reading itself (point measurement, as in training)
  for (const k of VITALS) {
    const x = hist[i].v[k];
    cur[k] = x == null || Number.isNaN(x) ? null : override && override[k] != null ? override[k] : x;
  }
  const lag = {};
  for (const h of LAGS_H) lag[h] = windowMeans(hist, i, end - 60 * h * MIN, override);
  const f = {};
  const num = (x) => (x == null ? NaN : x);
  for (const [col, k] of Object.entries(KEY)) f[col] = num(cur[k]);
  f.on_oxygen = onOxygen ? 1 : 0;
  f.pulse_pressure = f.sbp_mmhg - f.dbp_mmhg;
  f.map_mmhg = (f.sbp_mmhg + 2 * f.dbp_mmhg) / 3;
  f.shock_index = f.hr_bpm / f.sbp_mmhg;
  for (const h of LAGS_H) for (const col of ['hr_bpm', 'spo2_pct', 'resp_bpm', 'sbp_mmhg', 'temp_c']) {
    f[`${col}_d${h}h`] = f[col] - num(lag[h][KEY[col]]);
  }
  return doc.features.map((name) => f[name]);
}

function walk(t, x) {
  while (t.length > 1) {
    const v = x[t[0]];
    t = Number.isNaN(v) || v == null ? (t[2] ? t[3] : t[4]) : v <= t[1] ? t[3] : t[4];
  }
  return t[0];
}

/** Class probabilities { Critical, Normal, Warning } for one feature vector. */
export function modelProba(doc, x) {
  let raw;
  if (doc.hgb) {
    raw = doc.hgb.baseline.slice();
    doc.hgb.trees.forEach((trees, k) => { for (const t of trees) raw[k] += walk(t, x); });
  } else {
    const L = doc.linear;
    const z = x.map((v, j) => ((Number.isNaN(v) ? L.median[j] : v) - L.mean[j]) / L.scale[j]);
    raw = L.coef.map((w, k) => w.reduce((a, c, j) => a + c * z[j], L.intercept[k]));
  }
  const mx = Math.max(...raw);
  const e = raw.map((r) => Math.exp(r - mx));
  const s = e.reduce((a, b) => a + b, 0);
  return Object.fromEntries(doc.classes.map((c, k) => [c, e[k] / s]));
}

/** Safety operating point: Critical whenever P(Critical) ≥ τ, otherwise the likelier of Normal / Warning. */
export function labelAtTau(doc, p) {
  if (p.Critical >= doc.tau) return 'Critical';
  return p.Warning > p.Normal ? 'Warning' : 'Normal';
}

/** Classify history row i: { label, p, pCritical }. */
export function classify(doc, hist, i, onOxygen) {
  const p = modelProba(doc, featureVector(doc, hist, i, onOxygen));
  return { label: labelAtTau(doc, p), p, pCritical: p.Critical };
}

/** Counterfactual occlusion: drop in P(≥ label) if one vital had been normal for the whole feature window. */
export function attribution(doc, hist, i, onOxygen, label) {
  const target = doc.classes.filter((c) => RANK[c] >= RANK[label]);
  const pSum = (p) => target.reduce((a, c) => a + p[c], 0);
  const base = pSum(modelProba(doc, featureVector(doc, hist, i, onOxygen)));
  const out = {};
  for (const [name, keys] of Object.entries(ATTR_GROUPS)) {
    if (name === 'o2') {
      if (!onOxygen) continue;
      out.o2 = Math.max(0, base - pSum(modelProba(doc, featureVector(doc, hist, i, false))));
      continue;
    }
    const ov = Object.fromEntries(keys.map((k) => [k, NORMAL_REF[k]]));
    out[name] = Math.max(0, base - pSum(modelProba(doc, featureVector(doc, hist, i, onOxygen, ov))));
  }
  return { method: 'counterfactual occlusion', target: `P(≥${label})`, base, byVital: out };
}

export const TREND_KEYS = TREND;
