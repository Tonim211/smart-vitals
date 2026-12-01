# ADR-002: Streaming architecture with an edge/cloud split

| | |
|---|---|
| **Status** | Accepted (Phase 3) |
| **Date** | 30 Nov 2026 (revised 1 Dec 2026: model, demo ward, one backend image) |
| **Requirements** | R2 (continuous ingestion), R4 (real-time alerting), R5 (security), R6 (persistence), R9 (resilience), R11 (emerging-technology architecture) |
| **Evidence** | `tests/test_api.py`, `test_stream.py`, `test_mqtt.py`, end-to-end run broker → gateway → API → dashboard, `docker-compose.yml` |

## Context

Ward devices produce one reading per patient per minute. Each reading must be cleaned (R9), classified (R3) and, if Critical, pushed to the assigned clinician within seconds (R4). Only that clinician may see it (R5), and everything must be persisted (R6). Networks in hospitals drop, devices re-send, and packets arrive late. The assessment also asks for a justified, emerging-technology architecture (R11).

## Options considered

| Option | For | Against |
|---|---|---|
| A. Devices POST to a REST API; the dashboard polls | Simple, one protocol | Polling adds delay and load. Devices need HTTP stacks and must retry themselves. No offline buffering |
| **B. MQTT from the ward gateway → FastAPI service → WebSocket to clinicians** | MQTT is the IoT standard: tiny client footprint, QoS 1 at-least-once delivery, persistent sessions. WebSocket gives push to browsers. One Python service reuses the training code | One stateful API instance; needs a broker |
| C. Kafka + a stream processor (Flink/Spark) + microservice per stage | Scales to thousands of wards; replayable log | Heavy to run (JVMs, ZooKeeper/KRaft). Far beyond the load (~5 msgs/min/ward); large carbon and ops cost |
| D. Everything in the browser | No server | Cannot meet R5/R6 (no trusted enforcement or persistence); no alert routing |

## Decision

Option **B**, as four services on one private Docker network (`docker-compose.yml`). They use two images: one backend image (root `Dockerfile`) runs both `api` and `gateway`, and `dashboard/Dockerfile` builds the web app.

| Container | Role |
|---|---|
| `gateway` | **Edge.** Simulated bedside devices publish `medlink/<ward>/<patient>/vitals` at QoS 1. If the broker is unreachable it buffers readings (store-and-forward) and runs the transparent NEWS2 rule (plus a single-reading override) locally, raising ward alarms itself (`simulator/edge.py`). |
| `mqtt` | **Eclipse Mosquitto 2.** Its config is inline in `docker-compose.yml`, and it is not published to the host network. |
| `api` | **Cloud.** FastAPI service. Subscribes to MQTT and runs the R9 cleaner → features → trained HistGradientBoosting model (ADR-001) → alert engine → SQLite (WAL). Serves REST (JWT/bcrypt, per-patient RBAC, audit) and a per-clinician WebSocket. |
| `dashboard` | **React build behind nginx.** Signs in, loads history over REST, then receives live readings and alerts over WebSocket. In local mode it runs the same trained model in the browser from its JSON export. |

Key design rules:
- **At-least-once + idempotency.** QoS 1 can redeliver, so every reading carries a `msgId`. Duplicates are dropped by an in-memory LRU and, across restarts, by a unique `(patient_id, msg_id)` constraint.
- **One clock.** Episode closing, the late-packet window (15 min) and auto-escalation (5 min) run on the *stream clock*: the newest sensor timestamp. Accelerated demos behave exactly like real time, and replayed backlogs do not trigger spurious escalations.
- **Same code in training and serving.** The live cleaner (`app/stream.py`) is tested to produce byte-identical values and flags to the batch cleaner the model was trained on. Features are built by the same `src/features.py`.
- **Least-privilege routing.** WebSocket events are sent only to clinicians assigned to that patient. Events not tied to a patient (sign-ins, system notices) are never broadcast.
- **Restart-safe.** On start-up the service rebuilds per-patient buffers, open episodes and threshold states from the database.

## Evidence

- **Throughput.** About 50 ms per reading end to end on 2 vCPUs, rising to about 100 ms when an explanation is computed for a non-Normal reading. One API instance can therefore handle about 20 readings/s, roughly 1,200 bedside devices at one reading per minute.
- **Resilience (run end to end).**
  - Broker killed mid-stream: the gateway raised a local Critical alarm, buffered 150 readings and flushed them in order on reconnection.
  - The API de-duplicated the QoS 1 redelivery.
- **Security tests.** 401 without or with a forged token; 403 for another clinician's patient, with an audit entry; 429 after 5 failed logins; device key required for HTTP ingest; WebSocket closed with 4401 for a bad token.

## Consequences

**Positive**
- **Real-time push** without polling; clinicians get Critical toasts carrying patient ID, vitals and timestamp (R4).
- **The edge keeps patients safe when the cloud is down (R11),** and backlogs reconcile automatically (R9).
- **Small, CPU-only footprint:** 4 containers. The gateway image needs only `numpy` and `paho-mqtt`.

**Negative / risks, and mitigations**
- **Stateful single instance.** Per-patient state lives in the API process. To scale out, shard by ward (one consumer per topic subtree) or move state to Redis.
- **SQLite has a single writer.** Set `SV_DATABASE_URL` to PostgreSQL for multi-instance or higher-volume deployments; the models are portable.
- **Demo broker is anonymous.** It is mitigated by not exposing port 1883. Production needs TLS (8883), per-gateway credentials and topic ACLs.
- **JWT in the WebSocket query string,** because browsers cannot set WebSocket headers.
  - It is mitigated by 30-minute expiry, `wss://` in production and not logging query strings.
  - A short-lived WebSocket ticket endpoint would remove the risk entirely.
- **Synthetic data only (R7).** The architecture is proven on simulated devices. Real devices would need clinical-safety assurance (e.g. DCB0129/DCB0160) before use.

## Interfaces

**MQTT** (gateway → API), QoS 1, topic `medlink/<ward>/<patientId>/vitals`:
```
{ msgId, deviceId, patientId, seq, ts (ISO-8601 UTC), hr_bpm, spo2_pct, resp_bpm, sbp_mmhg, dbp_mmhg, temp_c,
  glucose_mmol_l?, on_oxygen, avpu, backfill? }      // a missing vital is null, never 0
```
Demo faults travel the other way, on `medlink/control/faults`.

**REST** (`/api`, JWT bearer unless stated):

| Method and path | Purpose |
|---|---|
| `POST /auth/token` | Sign in. Takes a form (username, password) and returns a JWT. No token needed. |
| `GET /me` | Who is signed in |
| `GET /patients`, `GET /patients/{id}` | Assigned patients; 403 otherwise (audited) |
| `GET /patients/{id}/readings?minutes=` | History (R6) |
| `GET`, `PUT /patients/{id}/thresholds` | Per-patient limits (R10) |
| `GET /alerts`, `POST /alerts/{id}/ack`, `POST /alerts/{id}/escalate` | Alerts (R4) |
| `GET /audit`, `GET /model` | Audit log, model card |
| `POST /ingest` | HTTP ingest. Takes an `X-Device-Key` header instead of a JWT. |
| `POST /sim/faults` | Demo fault injection, sent over MQTT |
| `GET /health` | Liveness and MQTT status. No token needed. |

**WebSocket** `ws://<api>/ws/vitals?token=<JWT>`. Each clinician receives events for their own patients only:
```
{ type: "reading" | "alert" | "audit" | "thresholds", patient_id, data, created?, backfill? }
reading.data = { msgId, patientId, ts (epoch ms), hr, spo2, rr, sbp, dbp, temp, glu, o2, avpu, news2,
                 flags { late, frozen[], rejected[], missing[] },
                 prediction { label, model, modelLabel, ruleLabel, pCritical, attribution { hr, spo2, … } } }
```

