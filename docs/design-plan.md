# Design plan

This document shows how Smart Vitals fits together. The detailed reasoning behind the two biggest decisions is in `docs/adr/ADR-001-reading-classifier.md` (the model) and `docs/adr/ADR-002-streaming-architecture.md` (the architecture).

## 1. Architecture

```mermaid
flowchart LR
  subgraph Edge["Ward (edge)"]
    W["Wearables<br/>watch + chest sensor<br/>1 reading per minute"]
    G["Gateway<br/>buffers when offline<br/>local NEWS2 fallback"]
  end
  subgraph Cloud["Hospital server (Docker)"]
    B[("MQTT broker<br/>Mosquitto")]
    A["API (FastAPI)<br/>clean, features, model,<br/>alerts, audit"]
    D[("SQLite<br/>readings, alerts, audit")]
  end
  subgraph Clin["Clinician"]
    UI["Dashboard (React)<br/>live view, pop-up alerts"]
  end
  W --> G -- "MQTT QoS 1" --> B --> A
  A <--> D
  A -- "REST + WebSocket<br/>(JWT, own patients only)" --> UI
```

The same picture in plain text:

```
Wearables ──► Gateway (edge) ──MQTT──► Mosquitto ──► FastAPI API ──► SQLite
                 │  buffers + NEWS2                     │
                 │  fallback when offline               └── REST / WebSocket ──► React dashboard
```

| Part | Folder | Runs in |
|---|---|---|
| Ward simulator and edge gateway | `simulator/` | `gateway` container |
| MQTT broker | config inline in `docker-compose.yml` | `mqtt` container |
| API, alert engine, security, database | `app/` | `api` container |
| Data cleaning, features, labels, training | `src/` | used by `app/` at run time and by `python -m src.train` |
| Trained model (joblib and portable JSON) | `models/` | `api` container and the browser |
| Dashboard | `dashboard/` | `dashboard` container (nginx) |

**Edge and cloud split (R11).** The gateway sits on the ward. If the link to the server drops, it keeps every reading, scores NEWS2 itself and raises a local alarm, then forwards the backlog in order when the link returns. The server does the heavy work: the trained model, alert routing, history and security.

## 2. What happens to one reading

1. The wearable sends a reading every minute. The gateway publishes it to `medlink/<ward>/<patient>/vitals` with a unique message ID.
2. The API checks it: duplicates are dropped, impossible values are rejected, late readings are put back in time order, frozen sensors are flagged (R9).
3. The API builds 20 features from the latest values and the 1 hour and 3 hour changes, using the same code that built the training data.
4. The model gives Normal, Warning or Critical. NEWS2 is worked out alongside for display.
5. If the status gets worse, or a per-patient limit is crossed (R10), the alert engine opens one alert for that episode and sends it only to the assigned clinician (R4, R5).
6. Everything is saved to the database and the audit log (R6). The dashboard updates its charts live (R8).

## 3. Dashboard design

The dashboard is for clinicians on a busy ward, so every screen is meant to be read in a second.

| Tab | Purpose |
|---|---|
| Monitor | One patient in detail: status, vital tiles, ECG, trend charts with limits, "Why this status" panel, device check |
| Ward | All of the clinician's patients with status, risk score, NEWS2 and risk tier; other wards are hidden |
| Alerts | Every alert, with Acknowledge, Escalate and View |
| Records | Model summary, CSV export of a patient's history, activity log |
| Settings | Session details, per-patient alert limits, access-control check |

Design rules:
- **Status first,** shown with a colour, an icon and a word, so it never relies on colour alone.
- **Dark, calm screen.** Red is kept for alerts, so a full-screen red alert is impossible to miss.
- **Patients are numbered,** never named.
- **Every non-normal status explains itself** in the "Why this status" panel.

## 4. Added features beyond the core requirements

| Feature | Why it helps | Where |
|---|---|---|
| Explainable alerts | Shows which readings drove the model, and permutation feature importance for the whole model | Why this status panel, `docs/results/feature_importance.png` |
| Edge early-warning fallback | Patients are still watched when the network drops | `simulator/edge.py`, `test_r11_edge_*` |
| Rolling trend features | 1 hour and 3 hour changes raised test macro F1 from 0.593 to 0.651 | `src/features.py`, results section 9 |
| Alarm-fatigue control | One alert per episode, routed to one clinician, four times fewer false Critical alerts than NEWS2 | `app/service.py`, results section 5 |
| Auto-escalation | An unacknowledged Critical goes to the outreach team after 5 minutes | `test_r04_unacknowledged_critical_auto_escalates` |
| Fairness check | Results reported by sex, age band and admission type | results section 8 |
| Same model everywhere | The browser, the server and the gateway run one exported model, checked by parity tests | `models/smartvitals_model.json`, `tests/test_model_parity.py` |
