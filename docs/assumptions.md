# Assumptions

These are the assumptions behind Smart Vitals. Each one is something a real deployment would need to check.

## Data and labels

1. **Simulated data is a fair stand-in for development.** The training set is a public, fully simulated dataset (Masryo, 2025). It is realistic enough to build and test the method, but results on it do not prove clinical performance.
2. **Outcome labels.** A reading is Critical if the patient deteriorates within 6 hours or already has, Warning if they deteriorate in 6 to 12 hours, and Normal otherwise. The 6 and 12 hour horizons are design choices.
3. **Label limitation.** A model trained on labels produced by a rule (such as NEWS2 of 7 or more) mostly re-learns that rule. I avoided this by labelling from recorded outcomes. Because the outcomes are simulated, the model may still partly learn the dataset generator's own rules rather than real physiology.
4. **Consciousness is assumed Alert.** The dataset has no AVPU score, so NEWS2 is worked out as if every patient is Alert.
5. **Supplemental oxygen** means any oxygen device other than none.
6. **Glucose** is not in the training data. It is shown on the dashboard and can trigger a patient's own alert limit, but it is not a model input.

## Live system

7. **One reading per patient per minute** from the wearables. The model was trained on hourly data, so the live features use 5-minute averages to bridge the gap.
8. **Each patient has one assigned clinician,** and only that clinician is alerted. Escalation goes to a single outreach team.
9. **Five minutes** is a reasonable time before an unacknowledged Critical alert escalates by itself.
10. **The ward gateway has local power and storage,** so it can keep readings and score NEWS2 during a network outage.
11. **The broker and database sit on a private network.** The prototype does not use TLS inside Docker; a real deployment would.
12. **Two demo clinicians and five patients** are enough to show role-based access. Patients are numbered, never named.

## Reference

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026).
