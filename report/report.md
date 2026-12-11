# Smart Vitals: Intelligent Patient Monitoring System for MedLink Community Health Trust

**Module:** CMS22301 · **Student:** Mirazur Rahman Tonim (98172524) · **Clinician demo user:** tonim · **Date:** 11 December 2026

## 1. Introduction and system overview

Smart Vitals is a patient monitoring system that I built for MedLink Community Health Trust. On most wards the nurses take vital signs by hand every few hours and work out a NEWS2 score (Royal College of Physicians, 2017). The problem is that a patient can get worse between two checks and nobody notices until the next round. Also a lot of ward alarms are false, so staff slowly start to ignore them. This is called alarm fatigue (Sendelbach and Funk, 2013).

So in my system each patient wears a smartwatch and a chest sensor. Every minute they send heart rate, blood oxygen (SpO2), respiration rate, blood pressure, temperature and blood glucose to the hospital system (R2). A trained model looks at every reading and decides if it is Normal, Warning or Critical (R3). When a patient gets worse, only the clinician who is looking after that patient gets the alert.

The system also puts every patient into a Low, Medium or High risk group (R1). The group comes from the middle value of the patient's results over the last 60 minutes. It goes up straight away if the patient has an open alert, and it goes up one more step for frail patients, meaning age 75 or over or three or more long term conditions. In the demo there are five synthetic patients called Patient 1 to Patient 5. They are numbered and never named. Dr Tonim looks after Patients 1 to 3 and another doctor looks after Patients 4 and 5.

## 2. Data preparation and handling bad readings

I did not use any real patient data in this project. To train the model I used a public dataset by Masryo (2025) on Kaggle. It is fully simulated and shared under a CC BY 4.0 licence, so I give credit to the author. It has 10,000 hospital stays and 417,866 hourly readings. Nobody real is in the data, but I still followed the UK GDPR and Data Protection Act 2018 idea of keeping only what is needed (ICO, n.d.). Passwords and keys are kept in a private .env file that git ignores, and never in the code (R7).

Before training I removed impossible records, for example where diastolic pressure was higher than systolic. I also added some simple extra values like pulse pressure, mean arterial pressure and shock index, plus how much each vital changed over the last one hour and three hours.

Another big decision was how to label the data. One easy option was to label each reading from its NEWS2 band. But a model trained on labels that come from a rule mostly learns that same rule again, so it cannot really do better than NEWS2. So I labelled each reading from what actually happened to the patient next. Critical means the patient got seriously worse within 6 hours or already had, Warning means within 6 to 12 hours, and everything else is Normal. NEWS2 is still used, as the baseline to beat and as a backup score. The honest limitation is that the outcomes are also simulated, so the model may partly learn the rules of the data generator and not real body changes.

Live sensor data is messy, so the system cleans every reading before the model sees it (R9). Repeated messages with the same ID are dropped. Impossible values, like a heart rate of 450, are rejected. Late readings are put back in the right order and old ones never send an alert. If the same value comes six times in a row the sensor is flagged as frozen. When a vital is missing the system gives a partial score instead of a false alarm.

## 3. Machine learning model and comparison

To get an honest result I split the data by patient and not by row. 70% of patients were used for training, 15% for validation and 15% for the final test. This means the test patients were never seen during training. If I had split by random rows, the same patient's neighbouring hours would be in both sets and the score would look better than it really is. Patient ID, age and sex are never model inputs.

I compared a simple majority baseline with three trained models built in scikit-learn (Pedregosa et al., 2011). These were Logistic Regression with median filling of missing values, Random Forest, and HistGradientBoosting, which is a gradient boosted tree model similar to LightGBM (Ke et al., 2017). On validation Random Forest had the best F1 score, 0.697, but the file was 41.9 MB, which is too big to run on a small ward gateway. HistGradientBoosting scored 0.656 at only 1.39 MB, so I picked it as the Smart Vitals Risk Model. Then I set its Critical threshold to 0.20 on the validation set so it catches more Critical cases.

| Model on unseen test patients | Accuracy | Macro F1 | Critical recall | Critical precision |
| --- | --- | --- | --- | --- |
| Majority baseline | 0.86 | 0.31 | 0% | no alerts |
| NEWS2 rule | 0.71 | 0.50 | 91.6% | 47.4% |
| Logistic Regression | 0.77 | 0.63 | 88.4% | 92.2% |
| Random Forest | 0.93 | 0.69 | 91.9% | 91.9% |
| Smart Vitals Risk Model | 0.82 | 0.63 | 95.2% | 79.0% |

The table and Figure 1 show why accuracy alone is not useful here. The baseline gets 86% accuracy just by calling everyone Normal, because most readings are Normal (Figure 2), but it catches zero Critical patients. Missing a Critical patient can cost a life, while a false alarm costs a nurse a few minutes, so Critical recall is the most important number. But precision still matters because of alarm fatigue. My model gives 0.70 false Critical alerts per patient per day, against 2.80 for NEWS2, which is four times fewer. It also warned at least three hours before the event in 95.9% of cases, against 77.0% for NEWS2 (Figure 3).

![Figure 1. Macro F1 and Critical recall on unseen test patients.](figures/fig3_model_comparison.png)

![Figure 2. Number of test readings in each class.](figures/fig2_class_balance.png)

![Figure 3. Deteriorations already flagged Critical, hours before the event.](figures/fig5_lead_time.png)

The confusion matrix in Figure 4 shows where it goes wrong. Out of 7,201 Critical test readings it caught 6,857, called 251 Warning and only 93 Normal. Warning is the weakest class, with 790 of 1,677 correct, because predicting 6 to 12 hours ahead is hard and Warning readings are rare. Figure 5 shows which inputs matter most.

![Figure 4. Confusion matrix of the Smart Vitals Risk Model.](figures/fig4_confusion_matrix.png)

![Figure 5. The ten inputs the model relies on most.](figures/fig6_feature_importance.png)

## 4. System architecture and containers

I compared two ways to build the system. The first is one single program that reads the devices, runs the model, stores the data and shows the web page. It is easy to build and run, but if one part crashes everything stops, and if the hospital network goes down nobody gets warned. The second way, which I chose, splits the work into four small services that run in Docker containers on one private network (Figure 6).

The first container is a ward gateway at the edge. It collects the wearable readings and sends them over MQTT, a light messaging protocol made for devices that makes sure each message arrives at least once (OASIS, 2019). If the network drops, the gateway keeps the readings and works out NEWS2 locally, then sends the backlog later. Doing work close to the devices also cuts delay and network traffic (Shi et al., 2016). The second container is the Mosquitto broker. The third is a FastAPI service that cleans each reading, runs the model, raises alerts, checks logins and saves everything in a SQLite database. The last one serves the React and Tailwind dashboard, which gets live updates over a WebSocket. I also looked at Kafka, but it is far too heavy for five messages a minute per ward.

![Figure 6. The four containers and how a reading moves through them.](figures/fig1_architecture.png)

Docker compose starts all four with one command on any computer (R11), and my design decisions are written down in two architecture decision records.

## 5. Dashboard, alerts and security

The dashboard has a dark black and red theme with a glass look. The Monitor tab shows one patient's live vitals and trend charts for the last 1, 3 or 6 hours with the limits marked (R8). Each status has a colour, an icon and a word, so it still works for colour blind staff, and a panel explains which readings caused it.

When a patient goes into Warning or Critical, the whole screen turns red, the page behind is blurred, and a pop-up shows the patient and the readings that caused it (R4). The clinician can acknowledge, escalate to the outreach team or dismiss. If a Critical alert is not acknowledged in five minutes it escalates by itself.

Clinicians sign in, for example as tonim. Passwords are stored as bcrypt hashes and each session gets a signed token that ends after 30 minutes. Five wrong passwords lock the account for a while. The server checks every request, so Dr Tonim can only see Patients 1 to 3, and live updates only go to the right clinician (R5). Every reading, alert and action is saved, and the Records and Alerts tabs show this history with an export option (R6). In the Settings tab a clinician can set alert limits for each patient (R10).

## 6. Testing evidence

I tested the system with 66 automated pytest tests and all of them pass. Each test is linked to a requirement in my test plan, so every one of R1 to R11 has evidence (Appendix A). For R9 I wrote fault injection tests that send missing, delayed, frozen, impossible and duplicate readings and then check that no false alarm and no missed alarm happens. Other tests check the patient split, the secret keys and that a clinician cannot open another doctor's patient.

I also did manual checks, like running the Docker setup on Windows and watching the red pop-up. One manual check found a real bug. After restarting the gateway, its message IDs started from 1 again, so the server dropped every new reading as a duplicate. I fixed it by tagging the IDs for each run, and added a test so it cannot come back.

## 7. Ethics, privacy, security and sustainability

The biggest tension is privacy against safety. Watching patients every minute can save lives, but it collects far more health data than a check every four hours. Health data is special category data under UK GDPR, so a real hospital would need a data protection impact assessment, a clear lawful basis and short retention (ICO, n.d.). My prototype only uses simulated data, numbers patients instead of naming them, and stores only the vitals the model needs.

Security matters because health records are valuable to attackers. I used hashed passwords, short tokens, account lockout, role based access and an audit log, following OWASP (2021). One weak point is that MQTT inside Docker runs without encryption, so a real setup needs TLS everywhere.

Clinical safety is another issue. A model can look good on test data and still fail in a real hospital (Wong et al., 2021), and staff may trust a computer too much (Parasuraman and Manzey, 2010). So the clinician always decides, NEWS2 is shown next to the model, every alert explains itself, and a real rollout would follow the NHS clinical safety standards (NHS Digital, 2018a, 2018b). I also checked fairness. Critical recall was almost the same for women and men, 95.2% and 95.3%, but a bit lower for patients over 80 (Figure 7). Pulse oximeters can also be less accurate on darker skin (Sjoding et al., 2020), and my data has no ethnicity field to check this.

![Figure 7. Critical recall for each age group.](figures/fig7_fairness_age.png)

For sustainability, the model is small and runs in about 8 milliseconds per reading on a normal CPU, so it needs no GPU, unlike big deep learning models with a large energy cost (Strubell et al., 2019). Containers running all day still use power, so retraining should only happen when the data really changes.

## 8. Conclusion

Smart Vitals meets all eleven requirements. It watches patients every minute, catches 95% of Critical cases with four times fewer false alarms than NEWS2, sends alerts only to the right clinician, keeps working when the network drops, and starts with one command. The main limitation is that everything was trained and tested on simulated data. Next I would test it on real, properly approved hospital data, add TLS and a data protection impact assessment, improve the Warning class and results for older patients, and run a small trial with real wearables and nurses.

## References

Data Protection Act 2018, c. 12. Available at: https://www.legislation.gov.uk/ukpga/2018/12/contents (Accessed: 8 December 2026).

Information Commissioner's Office (n.d.) *UK GDPR guidance and resources*. Available at: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/ (Accessed: 9 December 2026).

Ke, G., Meng, Q., Finley, T., Wang, T., Chen, W., Ma, W., Ye, Q. and Liu, T.-Y. (2017) 'LightGBM: a highly efficient gradient boosting decision tree', *Advances in Neural Information Processing Systems*, 30, pp. 3146-3154.

Masryo, T. (2025) *Hospital Deterioration Dataset: Simulated Early Warning Benchmark*. Kaggle. Available at: https://www.kaggle.com/datasets/tarekmasryo/hospital-deterioration-dataset (Accessed: 1 December 2026).

NHS Digital (2018a) *DCB0129: Clinical risk management: its application in the manufacture of health IT systems*. Leeds: NHS Digital.

NHS Digital (2018b) *DCB0160: Clinical risk management: its application in the deployment and use of health IT systems*. Leeds: NHS Digital.

OASIS (2019) *MQTT Version 5.0*. OASIS Standard. Available at: https://docs.oasis-open.org/mqtt/mqtt/v5.0/mqtt-v5.0.html (Accessed: 30 November 2026).

OWASP (2021) *OWASP Top 10:2021*. Available at: https://owasp.org/Top10/ (Accessed: 6 December 2026).

Parasuraman, R. and Manzey, D.H. (2010) 'Complacency and bias in human use of automation: an attentional integration', *Human Factors*, 52(3), pp. 381-410.

Pedregosa, F. et al. (2011) 'Scikit-learn: machine learning in Python', *Journal of Machine Learning Research*, 12, pp. 2825-2830.

Royal College of Physicians (2017) *National Early Warning Score (NEWS) 2: standardising the assessment of acute-illness severity in the NHS*. London: RCP.

Sendelbach, S. and Funk, M. (2013) 'Alarm fatigue: a patient safety concern', *AACN Advanced Critical Care*, 24(4), pp. 378-386.

Shi, W., Cao, J., Zhang, Q., Li, Y. and Xu, L. (2016) 'Edge computing: vision and challenges', *IEEE Internet of Things Journal*, 3(5), pp. 637-646.

Sjoding, M.W., Dickson, R.P., Iwashyna, T.J., Gay, S.E. and Valley, T.S. (2020) 'Racial bias in pulse oximetry measurement', *New England Journal of Medicine*, 383(25), pp. 2477-2478.

Strubell, E., Ganesh, A. and McCallum, A. (2019) 'Energy and policy considerations for deep learning in NLP', *Proceedings of the 57th Annual Meeting of the Association for Computational Linguistics*, pp. 3645-3650.

Wong, A. et al. (2021) 'External validation of a widely implemented proprietary sepsis prediction model in hospitalized patients', *JAMA Internal Medicine*, 181(8), pp. 1065-1070.

## Appendix A. Requirements success matrix

| Req | What it needed | Result | Evidence |
| --- | --- | --- | --- |
| R1 | Low, Medium and High risk groups | Met. Group from the last 60 minutes, raised by an open alert | T1 |
| R2 | Continuous wearable data | Met. One reading per patient per minute over MQTT | T2 |
| R3 | Normal, Warning or Critical from a trained model | Met. 95.2% Critical recall on unseen patients | T3, T15 to T17 |
| R4 | Alert the assigned clinician | Met. Red pop-up, automatic escalation after 5 minutes | T4 |
| R5 | Clinicians only see their own patients | Met. Server blocks another doctor's patient | T5 |
| R6 | History of readings and alerts | Met. Saved in SQLite and kept after a restart | T6 |
| R7 | UK GDPR, no secrets in code | Met. Synthetic data only, secrets in .env | T11 |
| R8 | Trends over time | Met. 1, 3 and 6 hour trend charts | T12 |
| R9 | Handle missing, delayed and bad readings | Met. Missing, late, frozen, impossible and duplicate readings handled | T7 to T10 |
| R10 | Alert limits for each patient | Met. Set in the Settings tab | T13 |
| R11 | Emerging technology and architecture | Met. Edge gateway, MQTT, Docker and two ADRs | T14 |

---

*CMS22301 · Smart Vitals: Intelligent Patient Monitoring System for MedLink Community Health Trust · Mirazur Rahman Tonim (98172524) · Submitted 11 December 2026 · 2,095 words including headings, tables and captions, excluding references and appendix*
