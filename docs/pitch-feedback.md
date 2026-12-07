# Pitch feedback

Fill this in with the feedback you received when you pitched the project, and what you changed because of it. Only record feedback you actually received.

| Date | From | Feedback | What I changed | Where |
|---|---|---|---|---|
| [date] | [teacher or peer] | [feedback in their words] | [change made, or why not] | [file or feature] |
| [date] | [teacher or peer] | [feedback] | [change] | [file or feature] |

## Questions I expect in the final presentation

| Likely question | Short answer | Evidence |
|---|---|---|
| Why not just use NEWS2? | NEWS2 is kept as the fallback, but the model catches more critical cases with four times fewer false alarms | `docs/approaches.md` |
| How do you know it works on new patients? | Patient-level split; the test patients were never seen in training | `docs/results/first_model.md` |
| Is any real patient data used? | No, the data is fully simulated | `data/DATA_CARD.md` |
| What happens if the network goes down? | The ward gateway keeps readings and runs NEWS2 locally | `docs/adr/ADR-002-streaming-architecture.md` |
| What would it take to use this in a real hospital? | Validation on local data, a clinical safety case (DCB0129/DCB0160), a DPIA and TLS everywhere | `docs/ethics-security-checklist.md` |
