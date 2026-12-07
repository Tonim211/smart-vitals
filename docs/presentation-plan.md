# Output 6: Presentation and live demonstration plan

**Slot:** 10 minutes, about 6 minutes of slides and 4 minutes of live demo.
**Slides:** 12 slides, exported as a PDF for Canvas.
**Demo:** the Docker version running on my laptop at http://localhost:8765.

## Before the slot

1. Start Docker Desktop and wait for "Engine running".
2. Run `docker compose up -d` (or double-click Start Smart Vitals.bat on my laptop) and check that http://localhost:8765 shows the sign-in page with "API reachable".
3. Sign in once, switch **Demo alerts** off on the Monitor tab so no alert appears at a random moment, then sign out.
4. Zoom the browser to 125% so the room can read it.
5. Keep the screenshots on slides 3, 8 and 9 as a backup in case the live demo fails.

## Run sheet

| Time | Slide or screen | Main point |
|---|---|---|
| 0:00 | 1 Title | Who I am, what Smart Vitals is |
| 0:30 | 2 The problem | Hand checks every few hours, missed signs, alarm fatigue |
| 1:00 | 3 My solution | Wearables, model, alert to the right clinician |
| 1:30 | 4 How it works | Wearable, gateway, MQTT, API, dashboard, Docker |
| 2:10 | 5 The data | 10,000 simulated stays, patient-level split, no real patients |
| 2:40 | 6 The model | Normal, Warning, Critical; trends over 1 and 3 hours |
| 3:20 | 7 Results | 95% Critical recall, 4 times fewer false alarms than NEWS2, F1 0.63 |
| 4:00 | 8 Alerts | Red pop-up, Acknowledge, Escalate, Dismiss, auto-escalation |
| 4:30 | 9 Interface | Status first, trends, explanations, privacy |
| 5:05 | 10 Tabs | Monitor, Ward, Alerts, Records, Settings |
| 5:35 | 11 Security | Hashed passwords, tokens, lockout, role-based access, audit |
| 6:05 | Live demo | See below |
| 9:20 | 12 Wrap up | One command, 66 tests, next step, questions |

The full word-for-word script with clock times is in the presentation script PDF.

## Live demo steps (about 3 minutes 15 seconds)

1. Sign in as **tonim** with password **tonim 1234**. Point out that only Patients 1 to 3 are visible.
2. Open the **Ward** tab: status, risk score, NEWS2 and risk tier for each patient.
3. Open **Patient 1**: live vitals, ECG, trends with limits, "Why this status".
4. Open **Patient 2** and compare.
5. Back on Patient 1, press **Acute deterioration** in Device check. The red full-screen alert appears within seconds.
6. Press **Escalate**. Show the alert as acknowledged and escalated in the **Alerts** tab.
7. Open **Records**: model summary, then the activity log, then **All activity** to show sign-ins and record views.

## If something goes wrong

| Problem | What to do |
|---|---|
| Sign-in page says the API is not reachable | Wait 20 seconds for the API to finish starting, then reload |
| An unexpected alert pops up | Press Acknowledge and say it is a live alert from the stream |
| The demo fails completely | Switch back to slides 3, 8 and 9 and talk through the screenshots |
| Running out of time | Skip step 4 and the All activity view |
