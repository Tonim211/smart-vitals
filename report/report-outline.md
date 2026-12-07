# Technical report outline (Output 5)

Use this outline to write the technical report. Each section lists what to cover and where the evidence already is, so every claim in the report can point to something in the repository. Share the words out as a percentage of the module's word limit: **[add word limit]**.

| # | Section | Share | Cover | Evidence |
|---|---|---:|---|---|
| 1 | Introduction | 8% | MedLink's problem, why deterioration is missed between hand checks, aim and scope of Smart Vitals, structure of the report | Brief, `docs/requirements-checklist.md` |
| 2 | Background | 10% | NEWS2 and its limits, alarm fatigue, wearables and IoT in hospitals, early warning models and why external validation matters | References below |
| 3 | Requirements | 6% | R1 to R11 and how each was interpreted | `docs/requirements-checklist.md`, `docs/assumptions.md` |
| 4 | Comparison of approaches | 14% | Rule versus model, model families, outcome versus rule labels and the rule-relearning limitation, architecture options | `docs/approaches.md`, `docs/adr/` |
| 5 | Design and implementation | 16% | Architecture diagram, edge and cloud split, one reading's journey, R9 handling, security design, dashboard design, Docker | `docs/design-plan.md`, ADR-002 |
| 6 | Data and model | 14% | Dataset and licence, cleaning, labels, features, patient-level split, model selection rule, threshold choice | `data/DATA_CARD.md`, `docs/results/first_model.md` sections 2 to 4, notebook |
| 7 | Testing and evaluation | 14% | Test plan T1 to T18, results table, confusion matrices, lead time, uncertainty, robustness, fairness | `docs/test-plan.md`, `docs/results/` |
| 8 | Ethics, security, privacy, sustainability | 10% | Argued discussion with sources | `docs/ethics-security-checklist.md` |
| 9 | Conclusion and future work | 5% | What was achieved, limitations, real-world validation, TLS, DPIA, drift monitoring | `docs/results/first_model.md` section 11 |
| 10 | References | n/a | Harvard style, alphabetical | Below |
| A | Appendices | n/a | How to run, test run log, extra results tables | `README.md`, `docs/results/test-run.txt` |

## Figures to include

- Architecture diagram (`docs/design-plan.md`)
- Model comparison chart (`docs/results/model_comparison.png`)
- Confusion matrices for the deployed model and NEWS2 (`docs/results/confusion_deployed_policy.png`, `confusion_news2_rule.png`)
- Lead time chart (`docs/results/lead_time.png`)
- Feature importance (`docs/results/feature_importance.png`)
- Screenshots of the Monitor tab and the red alert pop-up

## Reference list (Harvard)

Information Commissioner's Office (2023) *Guidance on AI and data protection*. Available at: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/artificial-intelligence/ (Accessed: 6 December 2026).

Ke, G., Meng, Q., Finley, T., Wang, T., Chen, W., Ma, W., Ye, Q. and Liu, T.-Y. (2017) 'LightGBM: a highly efficient gradient boosting decision tree', *Advances in Neural Information Processing Systems*, 30, pp. 3146–3154.

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026).

NHS Digital (2018a) *DCB0129: Clinical risk management: its application in the manufacture of health IT systems*. Leeds: NHS Digital.

NHS Digital (2018b) *DCB0160: Clinical risk management: its application in the deployment and use of health IT systems*. Leeds: NHS Digital.

OASIS (2019) *MQTT Version 5.0*. OASIS Standard. Available at: https://docs.oasis-open.org/mqtt/mqtt/v5.0/mqtt-v5.0.html (Accessed: 30 November 2026).

Obermeyer, Z., Powers, B., Vogeli, C. and Mullainathan, S. (2019) 'Dissecting racial bias in an algorithm used to manage the health of populations', *Science*, 366(6464), pp. 447–453.

OWASP (2021) *OWASP Top 10:2021*. Available at: https://owasp.org/Top10/ (Accessed: 6 December 2026).

Parasuraman, R. and Manzey, D.H. (2010) 'Complacency and bias in human use of automation: an attentional integration', *Human Factors*, 52(3), pp. 381–410.

Pedregosa, F. et al. (2011) 'Scikit-learn: machine learning in Python', *Journal of Machine Learning Research*, 12, pp. 2825–2830.

Royal College of Physicians (2017) *National Early Warning Score (NEWS) 2: standardising the assessment of acute-illness severity in the NHS*. London: RCP.

Sendelbach, S. and Funk, M. (2013) 'Alarm fatigue: a patient safety concern', *AACN Advanced Critical Care*, 24(4), pp. 378–386.

Shi, W., Cao, J., Zhang, Q., Li, Y. and Xu, L. (2016) 'Edge computing: vision and challenges', *IEEE Internet of Things Journal*, 3(5), pp. 637–646.

Sjoding, M.W., Dickson, R.P., Iwashyna, T.J., Gay, S.E. and Valley, T.S. (2020) 'Racial bias in pulse oximetry measurement', *New England Journal of Medicine*, 383(25), pp. 2477–2478.

Strubell, E., Ganesh, A. and McCallum, A. (2019) 'Energy and policy considerations for deep learning in NLP', *Proceedings of the 57th Annual Meeting of the Association for Computational Linguistics*, pp. 3645–3650.

Wong, A. et al. (2021) 'External validation of a widely implemented proprietary sepsis prediction model in hospitalized patients', *JAMA Internal Medicine*, 181(8), pp. 1065–1070.
