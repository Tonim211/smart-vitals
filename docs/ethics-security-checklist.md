# Output 3: Ethics, security, privacy, sustainability and societal impact

Smart Vitals is a prototype that warns clinicians about deteriorating patients. A system like this can help people, but it can also cause harm if it is trusted too much, leaks data or treats some patients worse than others. This document argues through each area, says what the prototype already does, and names what would still be needed before any real use. A short checklist at the end links each point to evidence in the repository.

## 1. Clinical safety and ethics

**Decision support, not decision making.** The model only changes a patient's status and raises alerts. A clinician always decides what to do. This matters because people tend to over-trust automated advice, especially when they are busy, and can stop checking it (Parasuraman and Manzey, 2010). To push back against that, the dashboard never shows a bare label. Every Warning or Critical reading has a "Why this status" panel listing the readings that drove it, the NEWS2 score is shown next to the model's view, and the Records tab says in plain words that the model supports, and never replaces, clinical judgement.

**Missing a patient costs more than an extra alert.** I chose the Critical threshold so that at least 95% of Critical readings are caught on validation data. The price is lower precision. To stop this turning into alarm fatigue (Sendelbach and Funk, 2013), alerts are grouped into one episode per patient, only the assigned clinician is paged, and the model gives about four times fewer false Critical alerts than NEWS2 on the test patients. An unacknowledged Critical alert escalates to the outreach team after five minutes, so a missed page does not quietly disappear.

**Accountability.** Every sign-in, record view, acknowledgement, escalation and change to a patient's alert limits is written to an audit log with the clinician's name and time (R6). If something went wrong, it would be possible to reconstruct who saw what and when.

**What a real deployment would still need.** The model has only been tested on simulated patients. Proprietary early warning models have performed much worse in real hospitals than their developers reported (Wong et al., 2021), so this one would need validation on local data and a clinical safety case under the NHS standards DCB0129 and DCB0160 (NHS Digital, 2018a; 2018b) before it was used on a ward.

## 2. Fairness and societal impact

Age, sex and admission type are never model inputs, but I still checked results for each group, because a model can be unfair through other features that track those groups (Obermeyer et al., 2019). Critical recall was very similar for women and men (95.2% and 95.3%). It was lower for patients aged 80 and over (93.9%, macro F1 0.576 against 0.673 for ages 18 to 44). Older patients often have unusual baselines, which is exactly why clinicians can set custom alert limits for each patient (R10). A real rollout would need to monitor this gap.

There are wider effects too. Wearables could free nurses from routine hand checks, but they must not become a reason to cut staffing. Patients who find the devices uncomfortable, or whose skin tone makes pulse oximetry less accurate (Sjoding et al., 2020), should not get worse care, so manual observations must stay available. The system is designed to support ward staff, not replace their judgement or their time at the bedside.

## 3. Privacy and UK GDPR (R7)

Health data is special category data under UK GDPR Article 9, so it needs a lawful basis plus an Article 9 condition, a Data Protection Impact Assessment, and strong security (Information Commissioner's Office, 2023). The prototype avoids the risk at the source: **no real patient data is used at any stage.** The training data is a fully simulated public dataset (Masryo, 2025) and the live ward is simulated too.

Privacy is still built into the design so it would carry over to real use:
- **Data minimisation.** Only the vital signs the model needs are stored. Patients appear as Patient 1 to 5, never by name.
- **Least privilege.** Each clinician can only open and receive alerts for their own patients. This is enforced on the server, not just hidden in the interface, and live updates are only sent to the assigned clinician.
- **No secrets in the repository.** Passwords, signing keys and device keys live in a `.env` file that is git-ignored and created by `python -m app.make_env`. The browser only ever receives a salted hash for the offline demo.
- **Retention and rights.** A real system would need a retention period and a way to handle access requests. These are out of scope for the prototype and listed as future work.

## 4. Security

| Threat | Control in Smart Vitals | Evidence |
|---|---|---|
| Password guessing | bcrypt hashes with cost 12; five failed sign-ins in five minutes blocks that account | `app/security.py`, `app/main.py`, `test_r05_brute_force_lockout` |
| Forged or stolen sessions | Signed JWT tokens that expire after 30 minutes; tampered tokens rejected | `test_r05_tampered_token_rejected` |
| Seeing another ward's patients | Server-side checks on every request and per-clinician WebSocket routing | `test_r05_clinician_cannot_access_other_patients` |
| Fake devices sending readings | Device API key required on the ingest endpoint | `test_r05_devices_need_a_key_and_websocket_needs_a_token` |
| Tokens leaking into logs | Log filter masks `token=` values | `test_r05_jwt_never_written_to_server_logs` |
| Denying an action happened | Audit log of every clinical action | `test_r06_history_and_audit_survive_restart` |
| Bad or replayed sensor data | Duplicate, impossible, frozen and late readings handled before scoring | tests T7 to T10 in `docs/test-plan.md` |

These controls follow common web risks such as broken access control and identification failures (OWASP, 2021). Known gaps are stated honestly. The MQTT broker accepts anonymous connections, which is acceptable only because it is not exposed outside the private Docker network. A real deployment would add TLS for MQTT and HTTPS, per-device certificates, rate limiting on all endpoints and an external penetration test.

## 5. Sustainability

I made several choices to keep the energy and hardware cost low. The deployed model is 809 kB, needs no GPU and scores a reading in about 7.6 ms on one CPU core. Full training, including all three model families and the evaluation, took about four and a half minutes on an ordinary CPU. I rejected Random Forest partly because it was 42 MB, and rejected a Kafka streaming cluster because it would run heavy services all day for about five messages a minute per ward. Large models can carry a real carbon cost (Strubell, Ganesh and McCallum, 2019), and a small model that is good enough is the responsible choice here. Running on the edge gateway also cuts network traffic, since readings can be checked close to the patient (Shi et al., 2016). Retraining should only happen when monitoring shows the model has drifted, not on a fixed schedule.

## 6. Checklist

| Area | Item | Status | Evidence |
|---|---|---|---|
| Ethics | Human makes the final decision | Done | Alerts need Acknowledge or Escalate; Records tab wording |
| Ethics | Explanation for every non-normal reading | Done | Why this status panel, `test_r03_non_normal_predictions_carry_an_explanation` |
| Ethics | Alarm fatigue controls | Done | Episode grouping, per-clinician routing, results in `docs/results/first_model.md` |
| Ethics | Clinical safety case (DCB0129/DCB0160) | Future work | Listed in limitations |
| Fairness | Results checked by sex, age and admission type | Done | `docs/results/first_model.md`, section 8 |
| Privacy | No real patient data at any stage | Done | `data/DATA_CARD.md`, `test_r07_only_synthetic_patients_and_secrets_ignored` |
| Privacy | Secrets only in git-ignored `.env` | Done | `.gitignore`, `test_no_demo_password_or_hash_in_source` |
| Privacy | DPIA and retention policy | Future work | Needed before real use |
| Security | Hashed passwords, signed tokens, lockout | Done | `tests/test_api.py` R5 tests |
| Security | Role-based access per clinician | Done | `test_r05_clinician_cannot_access_other_patients` |
| Security | TLS on MQTT and HTTPS | Future work | Broker kept private inside Docker for the prototype |
| Sustainability | Small CPU model, edge processing | Done | `docs/results/first_model.md`, section 10 |

## References

Information Commissioner's Office (2023) *Guidance on AI and data protection*. Available at: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/artificial-intelligence/ (Accessed: 6 December 2026).

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026).

NHS Digital (2018a) *DCB0129: Clinical risk management: its application in the manufacture of health IT systems*. Leeds: NHS Digital.

NHS Digital (2018b) *DCB0160: Clinical risk management: its application in the deployment and use of health IT systems*. Leeds: NHS Digital.

Obermeyer, Z., Powers, B., Vogeli, C. and Mullainathan, S. (2019) 'Dissecting racial bias in an algorithm used to manage the health of populations', *Science*, 366(6464), pp. 447–453.

OWASP (2021) *OWASP Top 10:2021*. Available at: https://owasp.org/Top10/ (Accessed: 6 December 2026).

Parasuraman, R. and Manzey, D.H. (2010) 'Complacency and bias in human use of automation: an attentional integration', *Human Factors*, 52(3), pp. 381–410.

Sendelbach, S. and Funk, M. (2013) 'Alarm fatigue: a patient safety concern', *AACN Advanced Critical Care*, 24(4), pp. 378–386.

Shi, W., Cao, J., Zhang, Q., Li, Y. and Xu, L. (2016) 'Edge computing: vision and challenges', *IEEE Internet of Things Journal*, 3(5), pp. 637–646.

Sjoding, M.W., Dickson, R.P., Iwashyna, T.J., Gay, S.E. and Valley, T.S. (2020) 'Racial bias in pulse oximetry measurement', *New England Journal of Medicine*, 383(25), pp. 2477–2478.

Strubell, E., Ganesh, A. and McCallum, A. (2019) 'Energy and policy considerations for deep learning in NLP', *Proceedings of the 57th Annual Meeting of the Association for Computational Linguistics*, pp. 3645–3650.

Wong, A. et al. (2021) 'External validation of a widely implemented proprietary sepsis prediction model in hospitalized patients', *JAMA Internal Medicine*, 181(8), pp. 1065–1070.
