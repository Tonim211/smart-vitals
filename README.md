# Smart Vitals — Intelligent Patient Monitoring System

CMS22301 assessment project for **MedLink Community Health Trust**.
- **All data is synthetic or simulated,** and patients are numbered (Patient 1, Patient 2, …), never named (R7).
- **The classifier is trained on a Kaggle dataset:** the simulated *Hospital Deterioration Dataset*, licensed CC BY 4.0.

```
bedside devices ─► ward gateway ──MQTT──► FastAPI service ──WebSocket──► clinician dashboard
 (simulated)      (NEWS2 fallback)        clean → trained model → alerts   (React + Tailwind)
                                          SQLite · JWT/RBAC · audit        same model in-browser
```

---

## 1. Run with Docker (recommended)

Docker runs four services on one private network:

| Service | What it is | Address on your computer |
|---|---|---|
| `dashboard` | Clinician web app (nginx) | http://localhost:8080 |
| `api` | FastAPI + trained model + alerting + SQLite | http://localhost:8000 (docs at `/docs`) |
| `gateway` | Simulated ward devices, publishing over MQTT | internal only |
| `mqtt` | Eclipse Mosquitto broker | internal only |

### Before you start
- Install **Docker Desktop** and start it, so the whale icon shows "running". On Windows, keep the default WSL 2 setting.
- You need **Python 3** only for step 2, and no packages. There's also a Docker-only alternative in step 2.
- Ports **8080** and **8000** must be free.

### Step 1 · Get the code
```bash
git clone https://github.com/Tonim211/smart-vitals.git
cd smart-vitals
```
Or download the ZIP from GitHub (**Code → Download ZIP**), unzip it, and open a terminal in the folder. On Windows, use PowerShell.

### Step 2 · Create your private settings file (`.env`)
```bash
python -m app.make_env --password "Choose-A-Demo-Password"
```
This writes `.env`, which git ignores and which must never be committed. It contains:
- random secret keys;
- the demo password for both clinician accounts;
- a salted hash of that password for the dashboard's offline mode.

**If it fails:**
- On Windows, if `python` isn't found, try `py -m app.make_env --password "…"`.
- With no Python at all, run it inside a container instead:
  - PowerShell: `docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim python -m app.make_env --password "Choose-A-Demo-Password"`
  - macOS/Linux: `docker run --rm -v "$PWD:/w" -w /w python:3.12-slim python -m app.make_env --password "Choose-A-Demo-Password"`

### Step 3 · Build and start everything
```bash
docker compose up --build -d
```
The first build takes a few minutes while it downloads base images and packages; later starts take seconds. `-d` runs it in the background.

### Step 4 · Check it works
```bash
docker compose ps
```
All four services should be **running**, and `api` should say **(healthy)** after about 20–30 s.

Then:
1. **Check the API.** Open http://localhost:8000/api/health. You should see `"status": "ok"` and `"mqtt": true`.
2. **Check the gateway.** Run `docker compose logs -f gateway` and wait for `Live: 1 simulated minute every 2.0 s`. Press Ctrl+C to stop watching (the services keep running).
3. **Sign in.** Open http://localhost:8080. The sign-in page shows **"API reachable"**. Sign in as `aisha.rahman` or `tom.whitfield` with the password from step 2.
4. **Trigger an alert.** On Monitor, click **Acute deterioration**. A **Critical** alert pops up within a few seconds.

### Step 5 · Stop
```bash
docker compose down          # stop and remove the containers (stored readings are kept)
docker compose down -v       # …and also delete the stored readings, alerts and audit log
```
Start again later with `docker compose up -d`. Add `--build` after changing code.

### Useful extras
```bash
docker compose logs -f api            # follow the API log (Ctrl+C to stop following)
docker compose stop mqtt              # demo R11: the gateway logs EDGE ALERT and buffers readings…
docker compose start mqtt             # …then flushes the backlog in order
docker compose restart api            # demo R6: data survives a restart
```

### Troubleshooting
| Problem | Fix |
|---|---|
| `env file .env not found` | Do step 2 first, in the same folder as `docker-compose.yml`. |
| `port is already allocated` | Something else is using 8080 or 8000. Stop it, or change the left-hand number in `ports:` in `docker-compose.yml`. For the API, also change `VITE_SV_API_URL`. |
| Sign-in says "API not reachable" | Wait until `docker compose ps` shows `api (healthy)`, then refresh. |
| "Incorrect username or password" | Use the password from step 2. If you've changed `.env`, rebuild: `docker compose up --build -d`. |
| Anything else | `docker compose logs api` usually shows the reason. |

---

## 2. Run without Docker
```bash
pip install -r requirements-dev.txt
python -m app.make_env --password "Choose-A-Demo-Password"
python -m simulator.dev_broker                      # terminal 1 · local MQTT broker
uvicorn app.main:app --port 8000                    # terminal 2 · API
python -m simulator.publisher --interval 2          # terminal 3 · ward gateway
cd dashboard && npm install && npm run dev          # terminal 4 · dashboard on http://localhost:5173
```
The dashboard also works **on its own**: choose *Offline demo* on the sign-in page. It simulates the ward and runs the same trained model in the browser.

## 3. Clinician sign-in
| Username | Clinician | Sees |
|---|---|---|
| `aisha.rahman` | Dr Aisha Rahman, Ward 4 | Patients 1–3 |
| `tom.whitfield` | Dr Tom Whitfield, Ward 2 | Patients 4–5 |

**One demo password works for both accounts.** You choose it in step 2, and it is never stored in the code.
- **Live API:** the server checks the password with bcrypt, issues a 30-minute JWT, locks the account after 5 failed attempts, and audits every sign-in.
- **Offline demo:** the dashboard holds only a salted PBKDF2 hash of the password.

## 4. Demo moves (10-minute demo)
| Show | How | Requirement |
|---|---|---|
| Status, five vitals, ECG and trends | Monitor view. Patient 1 is stable, Patient 2 slowly deteriorating, Patient 3 critical | R1, R2, R8 |
| ML classification and why | Status bar (deterioration risk vs τ) and *Why this status* | R3 |
| Critical alert in seconds | *Acute deterioration*: a toast with patient ID, vitals and time; auto-escalates after 5 min | R4 |
| Sign-in and access control | Sign in as each clinician. Settings → *Test access* gives a real 403, which is audited | R5 |
| History and audit | Records view: audit log and CSV export. `docker compose restart api` and the data persists | R6 |
| Faulty data handled | Dropout, delayed, frozen, impossible and duplicate buttons | R9 |
| Custom limits | Settings → Alert limits → Save; a breach raises a Warning | R10 |
| Edge fallback | `docker compose stop mqtt` / `start mqtt` | R11 |

## 5. Model (summary)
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

**To reproduce:**
```bash
pip install -r requirements-dev.txt
python -m src.download_data     # Kaggle API or the author's checksum-verified mirror
python -m src.train             # ≈ 4 min
```

**Where to read more:**
- Details: `docs/results/first_model.md`
- Decision: `docs/adr/ADR-001-reading-classifier.md`
- Walkthrough: `notebooks/01_first_model.ipynb`
- Data provenance: `data/DATA_CARD.md`

## 6. Tests
```bash
pip install -r requirements-dev.txt
pytest -q        # 63 tests
```
They cover:
- the Kaggle adapter, outcome labels and NEWS2;
- R9 resilience and streaming/batch parity;
- the leakage-free split and causal features;
- training end to end;
- **model parity:** Python = JSON export = the dashboard's JavaScript;
- API security (401 / 403 / 429, device key, JWT kept out of logs), WebSocket routing, thresholds and restart-safety;
- MQTT and the edge fallback;
- sign-in;
- repository hygiene: no `.claude` files, no personal names, no secrets in source.

## 7. Repository layout
| Path | What it is |
|---|---|
| `app/` | FastAPI service: routes, auth, WebSocket (`main.py`), pipeline and alerting (`service.py`), live cleaner and model (`stream.py`), `db.py`, `security.py`, `realtime.py`, `seed.py`, `config.py`, `make_env.py` |
| `src/` | Data and ML: Kaggle loader and download, cleaning (R9), labels and NEWS2, features, split, training, evaluation, portable model export, report |
| `simulator/` | `ward.py` (Patients 1–5), `publisher.py` (MQTT gateway), `edge.py` (offline NEWS2 fallback), `generator.py` (R9 fault-test data), `dev_broker.py` |
| `models/` | `smartvitals_classifier.joblib` (API), `smartvitals_model.json` (browser and edge), `model_metadata.json` |
| `dashboard/` | React + Tailwind app. `src/model.js` runs the trained model and `src/auth.js` handles offline sign-in |
| `tests/` | pytest suite |
| `docs/` | `adr/` (architecture decisions) and `results/` (generated model evaluation) |
| `data/` | `DATA_CARD.md`. The downloaded dataset is git-ignored |
| `notebooks/` | `01_first_model.ipynb` (executed) |
| `Dockerfile`, `dashboard/Dockerfile`, `docker-compose.yml` | Containers. One backend image runs both `api` and `gateway` |
| `requirements.txt` / `requirements-dev.txt` | Runtime (Docker image) / development (training, tests, notebook) |

## 8. Security and data protection
- **Secrets** live only in the git-ignored `.env` (template: `.env.example`). Nothing secret is in the code, the compose file or the images.
- **API:** bcrypt passwords, 30-minute JWTs, per-patient access checks (403, audited), login lockout, and the JWT redacted from server logs.
- **Containers:** they run as an unprivileged user. The MQTT broker is reachable only on the internal Docker network.
- **Data:** the training data is simulated (CC BY 4.0) and downloaded, not committed. Demo patients are synthetic and numbered.

## Attribution
Training data: Masryo, T. (2025) *Hospital Deterioration Dataset — Simulated Early Warning Benchmark*. Kaggle, CC BY 4.0. https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset

## AI tool usage
This project was developed with assistance from Claude (Anthropic). *Before submission, describe here exactly how it was used, as your module's academic-integrity policy requires.*
