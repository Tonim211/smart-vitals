# Output 4: Test plan and evidence

This plan lists every test, the requirement it proves and how to run it. The latest full run is saved in `docs/results/test-run.txt`: **66 passed, 0 failed** on 7 December 2026.

## How to run

```bash
pip install -r requirements-dev.txt
python -m pytest -v                     # all 66 tests, about 80 seconds
python -m pytest -v -k r09              # only the R9 streaming tests
python -m pytest -v tests/test_api.py   # only the API tests
```

Some tests use Node.js (to check the browser model matches Python) and an in-process MQTT broker. Both are installed by `requirements-dev.txt` and a normal Node install. No real data and no internet connection are needed: the pipeline tests build a small synthetic dataset in a temporary folder.

## Requirement tests

| ID | Req | What is checked | Tests |
|---|---|---|---|
| T1 | R1 | Every patient has a Low, Medium or High risk tier and a status | `test_api.py::test_r01_patients_have_risk_tier_and_status` |
| T2 | R2 | Readings flow from the ward simulator over MQTT into the API, one per patient per minute | `test_mqtt.py::test_r02_mqtt_readings_flow_into_the_api`, `test_mqtt.py::test_r02_ward_simulator_emits_one_reading_per_patient_per_minute` |
| T3 | R3 | Every reading is classified Normal, Warning or Critical by the trained model, with an explanation when not Normal | `test_api.py::test_r03_every_reading_is_classified_by_the_trained_model`, `test_api.py::test_r03_non_normal_predictions_carry_an_explanation` |
| T4 | R4 | Critical alert carries patient ID, vitals and time, goes only to the assigned clinician, can be acknowledged and escalated, and escalates itself after 5 minutes | `test_api.py::test_r04_critical_alert_has_patient_vitals_timestamp_and_one_per_episode`, `test_r04_alert_pushed_only_to_assigned_clinician`, `test_r04_acknowledge_and_escalate`, `test_r04_unacknowledged_critical_auto_escalates` |
| T5 | R5 | Sign-in required, tampered tokens rejected, lockout after 5 failures, clinicians see only their own patients, devices need a key, tokens never logged | `test_api.py::test_r05_*` (7 tests) |
| T6 | R6 | Reading history and audit log survive a restart, and a restarted gateway never reuses message IDs | `test_api.py::test_r06_history_and_audit_survive_restart`, `test_mqtt.py::test_restarted_gateway_never_reuses_message_ids` |
| **T7** | **R9** | **Missing readings (sensor dropout):** a missing vital gives a partial score treated as a lower bound, never a zero, and does not raise a false alert, while a genuine Critical during a dropout still alerts | `test_stream.py::test_r09_dropout_gives_partial_score_and_no_false_alert`, `test_stream.py::test_r09_genuine_critical_during_dropout_still_alerts`, `test_pipeline.py::test_missing_values_kept_not_zero_filled`, `test_pipeline.py::test_missing_parameter_is_a_lower_bound_not_zero` |
| **T8** | **R9** | **Delayed readings:** a late packet is put back in time order, and a stale one never pages anyone | `test_stream.py::test_r09_late_packet_reordered_and_stale_ones_never_page`, `test_pipeline.py::test_late_packet_flagged_and_reordered`, `test_api.py::test_r08_readings_are_time_ordered_even_with_late_packets` |
| **T9** | **R9** | **Anomalous readings:** impossible values (such as HR 450) are rejected without an alert, and a frozen sensor is flagged after six identical values, without mistaking a normal SpO2 of 100% for a frozen sensor | `test_stream.py::test_r09_impossible_values_are_rejected_without_alert`, `test_stream.py::test_r09_frozen_sensor_flagged_after_six_identical_values`, `test_pipeline.py::test_impossible_values_rejected_not_scored`, `test_pipeline.py::test_frozen_sensor_detected_causally`, `test_pipeline.py::test_spo2_ceiling_is_not_a_frozen_sensor` |
| **T10** | **R9** | **Duplicate readings:** the same message sent twice is stored and scored once, and the live cleaner gives exactly the same result as the training cleaner | `test_stream.py::test_r09_duplicate_is_idempotent`, `test_pipeline.py::test_duplicates_dropped`, `test_stream.py::test_streaming_cleaner_matches_batch_cleaner_exactly` |
| T11 | R7 | Production refuses to start without secrets, only synthetic patients exist, no password hash or personal names in the source, no `.claude` folder | `test_api.py::test_r07_production_refuses_missing_secrets`, `test_r07_only_synthetic_patients_and_secrets_ignored`, `test_signin.py::test_no_demo_password_or_hash_in_source`, `test_pipeline.py::test_no_personal_patient_names_in_source`, `test_pipeline.py::test_repository_has_no_claude_folder` |
| T12 | R8 | Trend data comes back in time order for the dashboard charts | `test_api.py::test_r08_readings_are_time_ordered_even_with_late_packets` |
| T13 | R10 | Per-patient alert limits are validated, saved and used for alerts | `test_api.py::test_r10_thresholds_validate_persist_and_alert` |
| T14 | R11 | Model card and health endpoints work; the edge gateway buffers and alerts locally when offline and its NEWS2 matches the cloud | `test_api.py::test_r11_model_card_and_health`, `test_mqtt.py::test_r11_edge_*` (3 tests) |

## Model and pipeline tests

| ID | What is checked | Tests |
|---|---|---|
| T15 | Patient-level split has no overlap, identifiers and demographics are never features, features only use past readings, the full training run works and saves a valid model | `test_pipeline.py::test_patient_split_is_disjoint_and_covers_all`, `test_identifiers_demographics_and_news2_never_features`, `test_features_are_causal`, `test_trend_features_use_the_same_patient_only`, `test_training_pipeline_end_to_end`, `test_saved_model_contract` |
| T16 | Labels and NEWS2 scoring are correct | `test_pipeline.py::test_outcome_label_horizons`, `test_news2_known_values`, `test_news2_rule_thresholds`, `test_loader_*` |
| T17 | The browser model, the JSON export and scikit-learn give the same answers | `test_model_parity.py` (5 tests) |
| T18 | Sign-in setup writes secrets only to `.env`, and the browser password check matches Python | `test_signin.py` (5 tests) |

## Model evaluation evidence

The model was evaluated once on 1,500 test patients that were never used for training or tuning. Full tables are in `docs/results/first_model.md`.

| Model | Accuracy | Precision (Critical) | Recall (Critical) | Macro F1 |
|---|---:|---:|---:|---:|
| Majority baseline | 0.858 | 0.0% | 0.0% | 0.308 |
| NEWS2 rule | 0.706 | 47.4% | 91.6% | 0.504 |
| Logistic Regression | 0.765 | 92.2% | 88.4% | 0.633 |
| Random Forest | 0.929 | 91.9% | 91.9% | 0.688 |
| **HistGradientBoosting at threshold 0.20 (deployed)** | 0.821 | 79.0% | 95.2% | 0.632 |

Confusion matrices: `docs/results/confusion_deployed_policy.png`, `confusion_histgradientboosting.png` and `confusion_news2_rule.png`. Precision and recall curve: `pr_curve_critical.png`. Lead time: `lead_time.png`.

## Manual end-to-end checks

| ID | Check | Result |
|---|---|---|
| M1 | `docker compose up --build -d` on Windows 11 with Docker Desktop starts all four containers and the API reports healthy | Passed, 1 December 2026 |
| M2 | Sign in as `tonim` in Live API mode; only Patients 1 to 3 are visible | Passed |
| M3 | Acute deterioration on Patient 1 shows the red full-screen alert within seconds | Passed |
| M4 | Escalate from the pop-up; the server records the alert as acknowledged and escalated | Passed |
| M5 | Dashboard port already in use; changing `SV_DASHBOARD_PORT` moves the dashboard and the API still accepts it | Passed |
