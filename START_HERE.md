# Start here

Welcome to **Smart Vitals**, my CMS22301 project for MedLink Community Health Trust. This page tells you where to look first.

## Run it in about five minutes

You need Docker Desktop. From this folder:

```bash
python -m app.make_env --password "tonim 1234"   # creates the private .env file
docker compose up --build -d
```

Open http://localhost:8765 and sign in as **tonim** with the password **tonim 1234**. Full instructions, including what to do if you do not have Python installed, are in `README.md`.

## Where to find each part of the brief

| You want | Look at |
|---|---|
| How to run it and how it is built | `README.md` |
| Which requirement is met where | `docs/requirements-checklist.md` |
| Architecture diagram and dashboard design | `docs/design-plan.md` |
| Output 1, comparison of approaches | `docs/approaches.md` |
| Design decisions with evidence | `docs/adr/` |
| Output 3, ethics, security, privacy and sustainability | `docs/ethics-security-checklist.md` |
| Output 4, tests and model results | `docs/test-plan.md`, `docs/results/first_model.md`, `docs/results/test-run.txt` |
| Training data and licence | `data/DATA_CARD.md` |
| Model walkthrough | `notebooks/01_first_model.ipynb` |
| Assumptions | `docs/assumptions.md` |
| Output 5, technical report | `report/Smart-Vitals-Technical-Report.docx` (also `report/report.md`) |
| Output 6, presentation and demo plan | `docs/presentation-plan.md` |
| How the project developed | `docs/results/progress-log.md` |

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest -v
```

All 66 tests pass. No real patient data is used anywhere in this repository.
