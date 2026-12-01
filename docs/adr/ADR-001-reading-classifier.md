# ADR-001: Classifier for incoming readings (R3)

| | |
|---|---|
| **Status** | Accepted. Revised 1 Dec 2026: the model is now trained on the Kaggle deterioration dataset. |
| **Date** | 1 Dec 2026 |
| **Requirements** | R3 (ML classification), R4 (Critical alerting), R7 (data protection), R9 (resilience), R11 (edge/cloud) |
| **Evidence** | `docs/results/first_model.md`, `docs/results/metrics.json`, `models/model_metadata.json`, `notebooks/01_first_model.ipynb`, `tests/test_model_parity.py` |

> Figures are for unseen **test** patients (1,500 of 10,000, patient-level split). `python -m src.train` regenerates every evidence file.

## Context

Every incoming reading must be classified as Normal, Warning or Critical, and a Critical result must page the assigned clinician (R4).
- **Most serious failure:** missing a deteriorating patient.
- **Next most serious:** paging too often, because alarm fatigue makes clinicians ignore pages.

**Why the earlier approach was revised.** Phase 2 labelled readings with a NEWS2-adapted rule, so the model largely re-learnt NEWS2.
- The Kaggle dataset used now records **when each patient actually deteriorated**.
- Labels can therefore come from the outcome:
  - **Critical:** deterioration within 6 h, or already happened.
  - **Warning:** deterioration in 6–12 h.
  - **Normal:** otherwise.
- This turns the task into genuine early warning, and makes NEWS2 a fair baseline rather than the answer key.

**How the comparison was run.**
- Models were compared on a patient-level split.
- Hyper-parameters, the threshold and the deployment policy were chosen on validation patients only.
- The test set was used once.

## Options considered (test patients)

| Option | Critical recall | Critical precision | False Critical / patient-day | Macro-F1 | Notes |
|---|---:|---:|---:|---:|---|
| A. Majority baseline | 0.0 % | — | 0.00 | 0.31 | About 86 % accuracy, yet it misses every Critical hour |
| B. NEWS2 rule (Critical ≥ 7) | 91.6 % | 47.4 % | 2.80 | 0.50 | The national standard. Half its Critical calls are not followed by deterioration within 6 h |
| C. Logistic Regression | 88.4 % | 92.2 % | 0.21 | 0.63 | Tiny; misses more Critical hours |
| D. Random Forest | 91.9 % | 91.9 % | 0.22 | **0.69** | Best validation score, but 42 MB: too large to run at the edge or in the browser |
| E. HistGradientBoosting | 92.2 % | 89.3 % | 0.31 | 0.65 | 1.4 MB, native missing-value handling, exportable |
| **F. HistGradientBoosting at τ = 0.20** | **95.2 %** | **79.0 %** | **0.70** | 0.63 | **Chosen.** τ tuned on validation for ≥ 95 % Critical recall |
| G. F + single-reading NEWS2 ≥ 9 override | 95.9 % | 68.7 % | 1.21 | 0.61 | Rejected: +0.5 false pages/day for +0.7 pt recall |
| H. F + NEWS2 rule floor + override | 97.3 % | 47.6 % | 2.96 | 0.50 | Rejected: a false-page rate as high as NEWS2 alone |

*C–E use their default decision rule. Numbers are from `docs/results/first_model.md`; rows G and H were measured on the same run.*

## Decision

**What is deployed.**
- **Model:** HistGradientBoosting, 20 causal features (current vitals and oxygen, pulse pressure, MAP, shock index, and 1 h and 3 h trends of five vitals).
- **Operating point:** a reading is Critical when P(Critical) ≥ **τ = 0.20**; otherwise it takes the likelier of Normal and Warning.

**Selection rules, declared before the test set was used.**
1. **Model family:** it must be edge-deployable, meaning exportable to portable JSON and ≤ 5 MB. Then the best validation score, ½ Critical recall + ½ macro-F1, wins.
2. **τ:** the largest value that keeps validation Critical recall ≥ 95 %.
3. **Policy:** among policies that keep validation recall ≥ 95 %, the one with the fewest false Critical alerts per patient-day. That is the model alone.

**Where NEWS2 still appears.**
- Shown next to every reading as the clinical reference.
- Used for the ward gateway's offline fallback (ADR-002).
- Kept as the comparison baseline.

The model is decision support. In a real deployment, NEWS2-mandated escalation would continue in parallel under the trust's clinical safety case.

**The same model runs in three places.**
- **API:** scikit-learn joblib.
- **Browser prototype:** `models/smartvitals_model.json`, imported by the dashboard and evaluated by `dashboard/src/model.js`.
- **Any edge device:** the same JSON.

`tests/test_model_parity.py` checks that the three give identical features and probabilities, to within 10⁻⁴ of scikit-learn.

**Live input.** "Current" is the latest cleaned reading, a point measurement like the hourly training values, so a sudden deterioration is flagged on its first reading. The 1 h and 3 h reference values are 5-minute means, which damps one-off noise. On the ward simulator this flags an acute event after 1 minute, against 3 minutes with 5-minute smoothing of the current value.

## Consequences

**Positive**
- **About 4× fewer false Critical pages than NEWS2** (0.70 vs 2.80 per patient-day), with **higher** Critical recall (95.2 % vs 91.6 %).
- **Earlier warning:**
  - 99.7 % of deteriorations were flagged Critical at least 1 h before they happened, and 95.9 % at least 3 h before (NEWS2: 92.5 % and 77.0 %).
  - The median lead time is 6 h.
- **More robust to dropouts.** With one vital missing per reading, Critical recall stays at 93.8 % (NEWS2 lower bound: 85.9 %).
- **Explainable.** Per-reading counterfactual attribution shows the drop in risk if one vital had been normal for the last 3 h. NEWS2 sits alongside.
- **Edge-capable (R11).** The same 0.8 MB model works offline in the browser.

**Negative, risks and mitigations**
- **Simulated training data.** Performance is a proof of method. Real use needs local data, recalibration of τ and a DCB0129/DCB0160 safety case.
- **Hourly training vs minute-level streaming.** The parity tests and the simulator check cover the mechanics, but not real minute-level physiology.
- **Warning precision is low.** Six to twelve hours before deterioration the vitals barely move. A Warning changes status only; it never pages.
- **No consciousness (AVPU) in the training data.** Confusion cannot raise the model's risk; it still raises NEWS2.
- **Random Forest has a higher macro-F1 (0.69).** That comes from Warning precision; at equal Critical recall the two models perform the same. It is rejected only on deployability. If edge deployment were dropped, the forest would be re-evaluated.
