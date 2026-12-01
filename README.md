# Smart Vitals — Intelligent Patient Monitoring System

CMS22301 assessment project for **MedLink Community Health Trust**.
- **All data is synthetic or simulated,** and patients are numbered (Patient 1, Patient 2, …), never named (R7).
- **The classifier is trained on a Kaggle dataset:** the simulated *Hospital Deterioration Dataset*, licensed CC BY 4.0.

```
bedside devices ─► ward gateway ──MQTT──► FastAPI service ──WebSocket──► clinician dashboard
 (simulated)      (NEWS2 fallback)        clean → trained model → alerts   (React + Tailwind)
                                          SQLite · JWT/RBAC · audit        same model in-browser
```

## 1. Quick start

### Train the model (Kaggle data)
```bash
pip install -r requirements.txt
python -m src.download_data      # Kaggle API (keys in .env) or the author's checksum-verified mirror → data/hospital_deterioration/
python -m src.train              # ≈ 4 min: trains, evaluates, writes models/ and docs/results/first_model.md
```
A trained model is already included in `models/`, so you only need these steps to reproduce it. `data/DATA_CARD.md` documents the dataset's provenance, licence and label mapping.

### Clinician sign-in
The dashboard opens on a **sign-in page**. There are two demo accounts:

| Username | Clinician | Sees |
|---|---|---|
| `aisha.rahman` | Dr Aisha Rahman, Ward 4 | Patients 1–3 |
| `tom.whitfield` | Dr Tom Whitfield, Ward 2 | Patients 4–5 |

Both use **one demo password, which you choose**. It is never stored in source code.
```bash
python -m app.make_env --password "<your demo password>"   # or omit --password for a random one (printed once)
```
This writes the git-ignored `.env`:
- `SV_DEMO_PASSWORD` is used by the API for **Live API** sign-in (bcrypt, 30-minute JWT, 5-attempt lockout, audit).
- `VITE_SV_DEMO_AUTH` is a salted PBKDF2 hash only, used for **Offline demo** sign-in when no server is running.

The page detects whether the API is reachable and picks the mode automatically.

### Run the whole system with Docker
```bash
python -m app.make_env --password "<your demo password>"
docker compose up --build
```
- **Dashboard:** http://localhost:8080. Sign in with one of the accounts above.
- **API docs:** http://localhost:8000/docs.

### Run without Docker (four terminals)
```bash
python -m app.make_env
python -m simulator.dev_broker                        # 1 · local MQTT broker
uvicorn app.main:app --port 8000                      # 2 · API (loads models/ and .env)
python -m simulator.publisher --interval 2            # 3 · ward gateway: 3 h backfill, then 1 simulated minute every 2 s
cd dashboard && npm install && npm run dev            # 4 · dashboard on http://localhost:5173
```
The dashboard also works **on its own**: choose *Offline demo* on the sign-in page. It simulates the ward and runs the same trained model in the browser.

### Demo moves (10-minute demo)
| Show | How | Requirement |
|---|---|---|
| Status, five vitals, ECG and trends | Monitor view. Patient 1 is stable, Patient 2 slowly deteriorating, Patient 3 critical | R1, R2, R8 |
| ML classification and why | Status panel (deterioration risk vs τ) and the *Why this status* bars | R3 |
| Critical alert in seconds | *Acute deterioration* button: a toast with patient ID, vitals and time; auto-escalates after 5 min | R4 |
| Sign-in and access control | Sign in as `aisha.rahman` (Patients 1–3), sign out, sign in as `tom.whitfield` (Patients 4–5). Settings → *Test access* gives a real 403 from the API | R5 |
| History and audit | Records view: audit log and CSV export. Restart the API and the data persists | R6 |
| Faulty data handled | Dropout, delayed, frozen, impossible and duplicate buttons; events listed under the buttons | R9 |
| Custom limits | Settings → Alert limits → Save; a breach raises a Warning | R10 |
| Edge fallback | `docker compose stop mqtt`: the gateway logs EDGE ALERT and buffers readings. `start` flushes them | R11 |

## 2. Model (summary)

**Model and labels**
- **Model:** HistGradientBoosting with 20 causal features (current vitals, plus 1 h and 3 h trends). It is Critical when P(Critical) ≥ τ = 0.20.
- **Labels:** taken from each patient's recorded deterioration time.
  - **Critical:** deterioration within 6 h, or already happened.
  - **Warning:** deterioration in 6–12 h.

**Results on 1,500 unseen test patients**

| | Trained model | NEWS2 rule |
|---|---|---|
| Critical recall | 95.2 % | 91.6 % |
| Critical precision | 79 % | 47 % |
| False Critical alerts per patient-day | 0.70 | 2.80 |
| Deteriorations flagged ≥ 3 h ahead | 95.9 % | 77.0 % |

The full comparison is in `docs/results/first_model.md`, the decision in `docs/adr/ADR-001-reading-classifier.md`, and the walkthrough in `notebooks/01_first_model.ipynb`.

## 3. Tests
```bash
pytest -q        # 63 tests
```
They cover:
- the Kaggle adapter, outcome labels and NEWS2;
- R9 resilience and streaming/batch cleaner parity;
- the leakage-free split and causal features;
- training end to end (on a small Kaggle-format sample);
- **model parity:** Python features = live-stream features, and scikit-learn = JSON export = the dashboard's JavaScript (via Node);
- API security (401 / 403 / 429, device key, JWT kept out of server logs), WebSocket routing, thresholds and restart-safety;
- MQTT end to end and the edge fallback;
- sign-in: the browser's hash check matches Python, lockout works, and no password or hash appears in source;
- repository hygiene: no `.claude` files and no personal names.

## 4. Repository layout
| Path | What it is |
|---|---|
| `src/` | Data and ML: `data_loader.py` (Kaggle adapter), `download_data.py` (checksum-verified download), `labelling.py` (outcome labels, NEWS2), `cleaning.py` (R9), `features.py` (shared feature definitions), `train.py`, `evaluate.py`, `export_model.py` (portable JSON), `report.py` |
| `app/` | FastAPI service: `main.py`, `service.py` (pipeline, alert engine, audit), `stream.py` (live cleaner + model), `db.py`, `security.py`, `realtime.py`, `seed.py`, `config.py`, `make_env.py` |
| `simulator/` | `ward.py` (Patients 1–5, live), `publisher.py` (MQTT gateway), `edge.py` (offline NEWS2 fallback), `generator.py` (R9 fault-test cohorts), `dev_broker.py` |
| `models/` | `smartvitals_classifier.joblib` (API), `smartvitals_model.json` (browser/edge), `model_metadata.json` |
| `dashboard/` | React + Tailwind dashboard (black/crimson theme). `src/model.js` runs the trained model in the browser |
| `notebooks/` | `01_first_model.ipynb` (executed) |
| `docs/` | `results/` (generated), `adr/` (ADR-001 classifier, ADR-002 architecture) |
| `data/` | `DATA_CARD.md`. The downloaded dataset is git-ignored |
| `deploy/`, `Dockerfile.*`, `docker-compose.yml` | Containers: mqtt, api, gateway, dashboard |
| `tests/` | pytest suite |

## 5. Security and data protection
- **Secrets** live only in the git-ignored `.env`. The API refuses to start in production without them.
- **Clinicians:** passwords are hashed with bcrypt, sessions use 30-minute JWTs, and every patient route checks the clinician is assigned (403 otherwise, audited). 5 failed logins trigger a lockout.
- **Data:** the training data is simulated (CC BY 4.0) and downloaded, not committed. Demo patients are synthetic and numbered.

## Attribution
Training data: Masryo, T. (2025) *Hospital Deterioration Dataset — Simulated Early Warning Benchmark*. Kaggle, CC BY 4.0. https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset

## AI tool usage
This project was developed with assistance from Claude (Anthropic). *Before submission, describe here exactly how it was used, as your module's academic-integrity policy requires.*
