# Smart Vitals — clinician dashboard

React 19 + Tailwind CSS v4 + lucide-react, built with Vite.
- **`src/SmartVitalsDashboard.jsx`** — the whole UI and the monitoring engine.
- **`src/model.js`** — runs the trained model.
- **`src/smartvitals_model.json`** — the model, exported by `python -m src.train`.

**Design.** Minimal black-to-crimson theme. Status colours are reserved for state: green for stable, amber for warning, solid red for critical. Each always comes with an icon and a label.

## Sign-in
The app opens on a clinician sign-in page with two modes:
- **Live API:** username and password are checked by the server (bcrypt, JWT, lockout, audit).
- **Offline demo:** the standalone prototype checks the password against `VITE_SV_DEMO_AUTH`, a salted PBKDF2 hash written to the root `.env` by `python -m app.make_env` (see `src/auth.js`). The plain password is never in source or in the bundle.

Vite reads the repository-root `.env` (`envDir: '..'`) and exposes only `VITE_*` variables.

## Two modes
| Mode | Data | Classifier | Alerts |
|---|---|---|---|
| **Offline demo** | Seeded in-browser ward simulator (Patients 1–5) | The **trained Kaggle model**, running in the browser from `smartvitals_model.json` | Raised in the browser |
| **Live API** | FastAPI: REST for history, WebSocket for live updates | The same trained model, on the server | Raised on the server and pushed only to the assigned clinician |

NEWS2 is shown next to the model as the clinical reference.

`tests/test_model_parity.py` runs `model.js` under Node and checks it matches the Python pipeline exactly.

## Views
- **Monitor:** status, risk, NEWS2, risk tier, five vitals, ECG, trends (risk, HR, SpO₂, BP), *why this status*, and simulation/fault controls.
- **Ward:** the patients assigned to the signed-in clinician.
- **Alerts:** acknowledge and escalate.
- **Records:** model card, audit log and CSV export.
- **Settings:** session (sign out), per-patient alert limits, access-control test.

## Run
```bash
npm install
npm run dev                                   # http://localhost:5173
VITE_SV_API_URL=http://localhost:8000 npm run build
npm run build:single                          # one self-contained HTML file → dist-single/
```

## Wire format (from the API)
Reading:
```
{ msgId, patientId, ts (epoch ms), hr, spo2, rr, sbp, dbp, temp, glu, o2, avpu, news2,
  flags { late, frozen[], rejected[], missing[] },
  prediction { label, model, modelLabel, ruleLabel, pCritical, attribution { hr, spo2, … }, method } }
```
