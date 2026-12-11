# Smart Vitals

Smart Vitals is a patient monitoring system built for MedLink Community Health Trust as my CMS22301 project. Wearables stream vital signs every minute, a trained model rates each reading Normal, Warning or Critical, and the assigned clinician is alerted as soon as a patient starts to deteriorate.

**Technical report:** [Smart-Vitals-Technical-Report.docx](report/Smart-Vitals-Technical-Report.docx) (Word, with cover page, figures and clickable references) and [report.md](report/report.md). See section 8 below.

## 1. Project overview and clinical context

On most wards, vital signs are taken by hand every few hours and scored with NEWS2 (Royal College of Physicians, 2017). Patients can deteriorate between checks unnoticed, and frequent false alarms teach staff to tune them out.

Smart Vitals tackles both problems:

- **Continuous monitoring.** A smartwatch and chest sensor send heart rate, SpO2, breathing rate, blood pressure, temperature and glucose.
- **Fewer missed cases and fewer false alarms.** On unseen patients the model caught 95% of Critical readings with four times fewer false Critical alerts than NEWS2.
- **The right person, straight away.** Alerts go only to the patient's own clinician as a full-screen red pop-up. An unacknowledged Critical alert escalates to the outreach team after five minutes.
- **Clinicians stay in charge.** Every alert shows the readings behind it, NEWS2 is shown alongside, and alert limits can be set per patient.

All data is simulated. No real patient data is used anywhere.

## 2. System architecture and technology

![How one reading moves through the four containers](report/figures/fig1_architecture.png)

| Layer | Technology | Role |
|---|---|---|
| Edge | Python gateway (`simulator/`) | Collects readings, buffers offline, local NEWS2 |
| Messaging | Mosquitto (MQTT, QoS 1) | Device messaging |
| Backend | FastAPI, scikit-learn | Cleaning, model, alerts, access control |
| Storage | SQLite | Readings, alerts, limits, audit log |
| Dashboard | React 19, Tailwind CSS, Vite | Live clinician view |
| Packaging | Docker Compose | Four containers, one private network |

Because the gateway can score NEWS2 on its own, patients are still watched if the network fails. The reasoning is in `docs/adr/` and `docs/design-plan.md`.

## 3. Quick start

### With Docker (recommended)

You need Docker Desktop and Git.

```bash
git clone https://github.com/Tonim211/smart-vitals.git
cd smart-vitals
python -m app.make_env --password "tonim 1234"
docker compose up --build -d
```

The first build takes a few minutes. Then open **http://localhost:8765** and sign in:

| Username | Password | Clinician | Sees |
|---|---|---|---|
| `tonim` | `tonim 1234` | Dr Tonim, Ward 4 | Patients 1 to 3 |
| `tom.whitfield` | `tonim 1234` | Dr Tom Whitfield, Ward 2 | Patients 4 and 5 |

`make_env` writes random keys and a password hash into the git-ignored `.env`. If port 8765 is busy, change `SV_DASHBOARD_PORT` there. Stop with `docker compose down`.

To run without Docker, start `simulator.dev_broker`, `uvicorn app.main:app`, `simulator.publisher` and `npm run dev` in `dashboard/`, each in its own terminal.

## 4. Repository structure

| Path | Contents |
|---|---|
| `START_HERE.md` | Where each part of the brief lives |
| `app/` | API, alert engine, security, database |
| `simulator/` | Ward simulator and edge gateway |
| `src/` | Cleaning, labels, features, training, evaluation |
| `models/` | Trained model (joblib and portable JSON) |
| `dashboard/` | React dashboard |
| `tests/` | 66 automated tests |
| `notebooks/` | Model walkthrough |
| `data/DATA_CARD.md` | Dataset source and licence |
| `docs/` | ADRs, design, approaches, ethics, tests, results |
| `report/` | Technical report (Word and Markdown), its seven figures and `make_figures.py` |

## 5. Data, machine learning and clinical safety

**Data.** The model is trained on a public, fully simulated dataset of 10,000 hospital stays and 417,866 hourly readings (Masryo, 2025, CC BY 4.0), fetched with `python -m src.download_data`.

**Labels.** Labelling readings with NEWS2 would just teach the model to copy the rule, so each reading is labelled from what happened next: Critical if the patient deteriorates within 6 hours, Warning within 6 to 12 hours, otherwise Normal. NEWS2 remains the baseline and the offline fallback. Since the outcomes are simulated, the model may partly learn the generator's own rules; `docs/approaches.md` discusses this.

**Training.** The data is split by patient (70/15/15), so test patients are never seen in training. Features use only past readings: vitals, three derived measures and 1 and 3 hour changes. IDs and demographics are never inputs. A majority baseline was compared with Logistic Regression (with imputation), Random Forest and HistGradientBoosting.

| On unseen test patients | NEWS2 | Smart Vitals Risk Model |
|---|---:|---:|
| Critical recall | 91.6% | 95.2% |
| Critical precision | 47.4% | 79.0% |
| False Critical alerts per patient per day | 2.80 | 0.70 |
| Macro F1 | 0.50 | 0.63 |

![Macro F1 and Critical recall for each model on unseen test patients](report/figures/fig3_model_comparison.png)

![Share of deteriorations already flagged Critical, hours before the event](report/figures/fig5_lead_time.png)

`python -m src.train` reproduces the model and `docs/results/`. `python report/make_figures.py . report/figures` redraws the report's figures from the saved results.

**Bad sensor data (R9).** Duplicates are dropped, impossible values rejected, late readings reordered, frozen sensors flagged, and missing vitals give a partial score, not a false alarm. One alert per episode limits alarm fatigue, and results are checked for fairness by sex and age.

## 6. Requirements coverage and testing

| Req | What it needs | Where |
|---|---|---|
| R1 | Low, Medium and High risk groups | `app/service.py`, Ward tab |
| R2 | Continuous IoT feed | `simulator/`, MQTT, `app/realtime.py` |
| R3 | Normal, Warning, Critical from a trained model | `app/stream.py`, `models/` |
| R4 | Alert the assigned clinician | `app/service.py`, red pop-up |
| R5 | Clinicians see only their own patients | `app/main.py`, `app/security.py` |
| R6 | History of readings and alerts | `app/db.py`, Records tab |
| R7 | UK GDPR, secrets in `.env` | `app/make_env.py`, `data/DATA_CARD.md` |
| R8 | Trends over time | Monitor tab trend charts |
| R9 | Missing, delayed and anomalous data | `app/stream.py`, `src/cleaning.py` |
| R10 | Alert limits per patient | Settings tab, `app/service.py` |
| R11 | Edge, APIs, containers, ADRs | `simulator/edge.py`, `docker-compose.yml`, `docs/adr/` |

```bash
pip install -r requirements-dev.txt
python -m pytest -v          # all 66 tests
python -m pytest -v -k r09   # the R9 tests only
```

`docs/test-plan.md` maps each test to its requirement (T7 to T10 cover R9), and Appendix A of the report is the requirements success matrix. The latest run is in `docs/results/test-run.txt`. A bug found in manual testing, where a restarted gateway reused message IDs and its readings were dropped as duplicates, is fixed and has its own test.

## 7. Security, UK GDPR and ethics

- **Sign-in.** bcrypt password hashes, 30-minute signed tokens, and a five-minute lockout after five wrong passwords.
- **Role-based access.** Every request is checked, and live updates reach only the assigned clinician.
- **Audit trail.** Sign-ins, record views, acknowledgements, escalations and limit changes are logged.
- **Secrets.** Keys and hashes live only in the git-ignored `.env`.
- **Privacy.** Simulated data only, numbered patients, and only the vitals the model needs are stored.

Ethics, privacy, sustainability and fairness are argued with sources in `docs/ethics-security-checklist.md`.

## 8. Technical report

The report for Output 5 is in `report/`. The Word file is the version to read and submit.

| Part | What it covers |
|---|---|
| Cover page | Student, module, teacher, date and the link to this repository |
| Sections 1 to 8 | Overview, data and labels, model comparison, architecture, dashboard and security, testing, ethics, conclusion |
| Figures 1 to 7 | Model comparison, class balance, lead time, confusion matrix, top model inputs, architecture, recall by age group |
| References | Harvard style. Each citation links to its reference and each reference links back to where it is used |
| Appendix A | Requirements success matrix, R1 to R11 with results and test IDs |

## References

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026). Licence: CC BY 4.0.

Royal College of Physicians (2017) *National Early Warning Score (NEWS) 2: standardising the assessment of acute-illness severity in the NHS*. London: RCP.
