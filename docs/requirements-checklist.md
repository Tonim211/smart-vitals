# Requirements checklist

Status as of 7 December 2026. "Done" means the feature works in the running system and has passing tests (see `docs/test-plan.md` and `docs/results/test-run.txt`).

## Functional and non-functional requirements

| Req | Requirement | Status | Where it is implemented | Evidence |
|---|---|---|---|---|
| R1 | Group patients into Low, Medium and High risk | Done | `app/service.py` `risk_tier()`; dashboard Ward tab | T1 |
| R2 | Ingest readings continuously through an IoT-style feed | Done | `simulator/publisher.py`, `simulator/ward.py`, MQTT broker, `app/realtime.py` | T2 |
| R3 | Classify each reading as Normal, Warning or Critical with a trained model | Done | `app/stream.py` `ModelBundle`, `models/` | T3, T15 to T17 |
| R4 | Alert the assigned clinician on Critical, with patient ID, vitals and time | Done | `app/service.py` alert engine, per-clinician WebSocket, red pop-up in the dashboard | T4 |
| R5 | Store data securely; clinicians see only their own patients | Done | `app/security.py`, `app/main.py` access checks | T5 |
| R6 | Keep a history of readings and alerts for each patient | Done | `app/db.py` (SQLite), Records tab and CSV export | T6 |
| R7 | UK GDPR; no real patient data; secrets only in a git-ignored `.env` | Done | `data/DATA_CARD.md`, `app/make_env.py`, `.gitignore` | T11 |
| R8 | Show vital-sign trends over time | Done | Trends chart on the Monitor tab | T12 |
| R9 | Handle missing, delayed and anomalous readings without false or missing alerts | Done | `app/stream.py`, `src/cleaning.py` | T7, T8, T9, T10 |
| R10 | Clinician can set alert thresholds per patient | Done | `app/service.py` `set_thresholds()`, Settings tab | T13 |
| R11 | Emerging-technology architecture, justified in ADRs | Done | Edge gateway, MQTT, FastAPI, Docker; `docs/adr/` | T14 |

## The six required outputs

| Output | Status | Where |
|---|---|---|
| 1. Critical comparison of at least two approaches | Done | `docs/approaches.md` |
| 2. Working end-to-end system | Done | `simulator/`, `app/`, `dashboard/`, `models/`, `src/`, `docker-compose.yml` |
| 3. Ethics, security, privacy, sustainability and societal implications | Done | `docs/ethics-security-checklist.md` |
| 4. Test evidence with accuracy, precision, recall, F1 and confusion matrix | Done | `docs/test-plan.md`, `docs/results/`, `tests/` |
| 5. Technical report with Harvard referencing | **Outline only** | `report/report-outline.md`. The full report still needs writing. |
| 6. 10-minute presentation and live demonstration | Plan done, rehearsal to do | `docs/presentation-plan.md` |

## Data and modelling standards

| Standard | Status | Evidence |
|---|---|---|
| Synthetic data only, starter demo data not used as final data | Done | `data/DATA_CARD.md` |
| NEWS2 (Royal College of Physicians, 2017) referenced and used | Done | `src/labelling.py`, baseline in results, edge fallback |
| Rule-derived label limitation named | Done | `docs/approaches.md` section 3, `docs/assumptions.md` |
| Patient-level split, never a random row split | Done | `src/split.py`, `test_patient_split_is_disjoint_and_covers_all` |
| `patient_id` and demographics excluded from features | Done | `test_identifiers_demographics_and_news2_never_features` |
| Majority baseline and at least two trained models | Done | Majority baseline, Logistic Regression, Random Forest, HistGradientBoosting |
| Missing-value imputation pipeline | Done | `SimpleImputer` in the Logistic Regression pipeline; tree models handle gaps natively |
| Accuracy, precision, recall, F1, Critical recall and confusion matrix on unseen patients | Done | `docs/results/first_model.md`, `docs/results/*.png` |

## Repository files

| File or folder | Status |
|---|---|
| `START_HERE.md`, `README.md` | Done |
| `data/DATA_CARD.md` | Done |
| `simulator/`, `app/`, `dashboard/`, `models/`, `src/`, `tests/` | Done |
| `notebooks/01_first_model.ipynb` | Done |
| `docs/requirements-checklist.md` (this file), `docs/design-plan.md`, `docs/approaches.md`, `docs/assumptions.md` | Done |
| `docs/adr/` (two ADRs) | Done |
| `docs/ethics-security-checklist.md`, `docs/test-plan.md` | Done |
| `docs/results/progress-log.md` | Done |
| `docs/pitch-feedback.md` | **Template**: add the feedback you received at your pitch |
| `report/` | **Outline only** |
