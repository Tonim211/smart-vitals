# Output 1: Critical comparison of approaches

This document compares the main approaches I considered for Smart Vitals and explains which one I chose and why. All numbers come from `python -m src.train` and are recorded in `docs/results/metrics.json` and `docs/results/first_model.md`. They were measured on 1,500 test patients the models never saw during training.

## 1. Rule-based scoring (NEWS2) or a trained classifier

**Approach A: the NEWS2 rule.** NEWS2 adds up points for six vital signs plus supplemental oxygen and maps the total to a response level (Royal College of Physicians, 2017). It is transparent, already trusted on NHS wards and needs no training data. Its weakness is that it scores one moment in time. It has no idea whether a value is getting better or worse, and fixed cut-offs fire on many patients who never go on to deteriorate. Alarm fatigue is a recognised safety problem, because staff learn to ignore alarms that are usually false (Sendelbach and Funk, 2013).

**Approach B: a trained classifier.** A model can learn from how vitals change over time and is judged on whether the patient actually deteriorated. The costs are that it needs good data, it is harder to explain, and it can fail silently on patients unlike those it was trained on (Wong et al., 2021).

| Measure (test patients) | NEWS2 rule | Smart Vitals model |
|---|---:|---:|
| Critical recall | 91.6% | 95.2% |
| Critical precision | 47.4% | 79.0% |
| False Critical alerts per patient-day | 2.80 | 0.70 |
| Flagged at least 3 h before deterioration | 77.0% | 95.9% |
| Macro F1 | 0.504 | 0.632 |

**Decision.** I use the trained model for classification (R3), but I did not throw NEWS2 away. It is shown next to every reading so clinicians can compare, and it is the rule the ward gateway runs on its own when the network is down (ADR-002). This keeps a transparent fallback while cutting false alarms by about four times.

## 2. Which model family

I compared a majority-class baseline with three trained models. Logistic Regression uses a median imputation step because it cannot handle missing values. The two tree models handle missing values natively.

| Model (validation patients) | Macro F1 | Critical recall | Size | Edge-deployable |
|---|---:|---:|---:|---|
| Majority baseline | 0.307 | 0.0% | n/a | n/a |
| Logistic Regression | 0.638 | 89.2% | under 0.1 MB | yes |
| Random Forest | 0.697 | 91.4% | 41.9 MB | no |
| HistGradientBoosting | 0.656 | 91.8% | 1.39 MB | yes |

Random Forest scored best on validation, but at 42 MB it cannot run in the browser or on a small gateway. I fixed the selection rule before looking at the test set: the model must export to portable JSON under 5 MB, and among those the best mix of Critical recall and macro F1 wins. HistGradientBoosting, a histogram-based gradient boosting method in the style of LightGBM (Ke et al., 2017), won under that rule. I then lowered its Critical threshold to 0.20 so that validation Critical recall stayed at or above 95%, because missing a deteriorating patient is worse than an extra alert. The majority baseline shows why accuracy alone is misleading here: it scores about 86% accuracy while catching no Critical cases at all.

## 3. How to label the data

**Approach A: labels from NEWS2.** The quickest way to get labels is to score each reading with NEWS2 and call 7 or more Critical. The problem is methodological. A model trained on labels produced by a rule mostly learns to copy that rule, so it can never be shown to beat it.

**Approach B: labels from outcomes.** The dataset records the hour each patient deteriorated. I label a reading Critical if deterioration happens within 6 hours or has already happened, Warning if it happens in 6 to 12 hours, and Normal otherwise (`src/labelling.py`). The model is then rewarded for seeing deterioration coming, which is the clinical goal.

**Decision and remaining limitation.** I chose outcome labels. This avoids the rule-relearning trap, but it does not remove every limitation. The dataset is simulated, so the outcomes were themselves produced by the publisher's generator. The model may partly learn how that generator links vitals to deterioration rather than true physiology. The 6 and 12 hour horizons are also design choices, and other horizons would give different numbers.

## 4. System architecture

| Option | Strengths | Weaknesses |
|---|---|---|
| Devices POST to a REST API, dashboard polls | Simple, one protocol | Polling delay and load, no offline buffering |
| **MQTT gateway, FastAPI service, WebSocket push (chosen)** | Light IoT protocol with at-least-once delivery (OASIS, 2019), instant push to clinicians, one Python service reuses the training code | Needs a broker, single API instance |
| Kafka with a stream processor | Scales to thousands of wards | Heavy to run, far beyond the load of five messages a minute per ward, higher energy cost |
| Everything in the browser | No server | Cannot enforce access control or keep a trusted history (fails R5 and R6) |

I also compared a cloud-only design with an **edge and cloud split**. Cloud-only is simpler, but if the hospital network drops, no one is warned. With the split, the gateway keeps buffering readings and runs NEWS2 locally during an outage, then forwards the backlog when the link returns (`simulator/edge.py`). Processing close to where data is produced also reduces delay and network traffic (Shi et al., 2016). The full reasoning is in `docs/adr/ADR-002-streaming-architecture.md`.

## 5. Summary

| Question | Choice | Main reason |
|---|---|---|
| Rule or model | Model, with NEWS2 kept for display and as the offline fallback | Higher recall and four times fewer false alerts |
| Model family | HistGradientBoosting at threshold 0.20 | Best deployable model, meets the 95% Critical recall target |
| Labels | Outcome-based | Avoids re-learning the rule |
| Architecture | MQTT edge gateway, FastAPI cloud service, React dashboard, Docker | Resilient to network loss, real-time, proportionate to the load |

## References

Ke, G., Meng, Q., Finley, T., Wang, T., Chen, W., Ma, W., Ye, Q. and Liu, T.-Y. (2017) 'LightGBM: a highly efficient gradient boosting decision tree', *Advances in Neural Information Processing Systems*, 30, pp. 3146–3154.

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026).

OASIS (2019) *MQTT Version 5.0*. OASIS Standard. Available at: https://docs.oasis-open.org/mqtt/mqtt/v5.0/mqtt-v5.0.html (Accessed: 30 November 2026).

Royal College of Physicians (2017) *National Early Warning Score (NEWS) 2: standardising the assessment of acute-illness severity in the NHS*. London: RCP.

Sendelbach, S. and Funk, M. (2013) 'Alarm fatigue: a patient safety concern', *AACN Advanced Critical Care*, 24(4), pp. 378–386.

Shi, W., Cao, J., Zhang, Q., Li, Y. and Xu, L. (2016) 'Edge computing: vision and challenges', *IEEE Internet of Things Journal*, 3(5), pp. 637–646.

Wong, A. et al. (2021) 'External validation of a widely implemented proprietary sepsis prediction model in hospitalized patients', *JAMA Internal Medicine*, 181(8), pp. 1065–1070.
