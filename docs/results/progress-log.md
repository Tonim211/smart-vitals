# Progress log

A short record of how the project developed, phase by phase.

| When | Phase | What was done | Decision or lesson |
|---|---|---|---|
| November 2026 | 1. Dashboard prototype | First React dashboard with a simulated ward, NEWS2 scoring, trend charts and alerts | Built the interface first so the data and model work had a clear target |
| November 2026 | 2. Data and model | Data cleaning (R9), causal features, patient-level split, majority baseline and three trained models, notebook walkthrough | Labels from outcomes, not from NEWS2, so the model is not just copying the rule |
| 30 November 2026 | 3. Backend | FastAPI service, MQTT broker, edge gateway with offline buffering, SQLite history, JWT sign-in, role-based access, audit log; ADR-002 written | MQTT plus WebSocket chosen over REST polling and Kafka |
| 1 December 2026 | 3. Model retrained | Model retrained on the public simulated hospital dataset (10,000 stays); HistGradientBoosting selected at threshold 0.20; ADR-001 revised | Random Forest scored higher but was too large to run at the edge |
| 1 December 2026 | 3. Interface and packaging | Black and red theme, patients numbered instead of named, clinician sign-in page, Docker Compose for all four services, first run on Windows | Patients are never named anywhere in the code or data |
| 2 December 2026 | 4. Interface polish | Full-screen red alert with Acknowledge, Escalate and Dismiss; simpler Records tab; wearable device framing; configurable dashboard port | Escalate also acknowledges, so the alert is never left unowned |
| 6 December 2026 | 4. Demo preparation | Demo alerts every 2 to 3 minutes, logged as device tests; presentation slides | Demo alerts wait while a pop-up is open so they never pile up |
| 7 December 2026 | 4. Documentation | Comparison of approaches, ethics and security review, test plan, design plan, assumptions, requirements checklist, README rewrite | All 65 tests passing |
| 7 December 2026 | 4. Bug fix | After a restart the gateway reused message IDs already stored by the API, so every new reading was dropped as a duplicate. Each gateway run now tags its IDs; regression test added | Found while restarting the demo; 66 tests passing |
| 9 to 11 December 2026 | 5. Technical report | Report written with seven figures, Harvard references, a cover page and a requirements success matrix | 66 tests passing |


## Still to do

- Record the pitch feedback in `docs/pitch-feedback.md`.
