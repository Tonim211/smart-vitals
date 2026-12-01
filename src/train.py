"""Train and evaluate the Smart Vitals classifier on the Kaggle deterioration dataset (R3, Output 1, Output 4).

    python -m src.download_data      # once: fetch + checksum-verify the Kaggle dataset into data/hospital_deterioration/
    python -m src.train              # ≈ 4 min on a laptop

Pipeline
  load (Kaggle, CC BY 4.0, simulated) → clean (R9) → outcome labels (Normal/Warning/Critical from the recorded
  deterioration event) → causal hourly features → patient-level split (70/15/15)
  → fit baselines (majority class, NEWS2 rule) and models (Logistic Regression, Random Forest, HistGradientBoosting)
  → select on VALIDATION patients with rules declared up front → Critical threshold τ → deployment policy
  → evaluate ONCE on unseen test patients → save the model, its portable JSON export, figures and
  docs/results/first_model.md.

Selection rules (declared before looking at test data)
  1. Model family: must be deployable at the edge / in the browser — exportable to portable JSON and ≤ 5 MB —
     then the best validation score  0.5 × Critical recall + 0.5 × macro-F1.
  2. τ: the largest threshold on P(Critical) that keeps validation Critical recall ≥ 95 %.
  3. Policy: among {model @ τ, + single-reading NEWS2 ≥ 9 override, + NEWS2 rule floor + override}, the one with the
     fewest false Critical alerts per patient-day whose validation Critical recall is ≥ 95 %.
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from src import export_model
from src.cleaning import clean
from src.data_loader import load_dataset
from src.evaluate import (bootstrap_ci, choose_threshold, lead_time, metrics, plot_comparison, plot_confusion,
                          plot_importance, plot_lead_time, plot_pr_critical, predict_with_threshold, slice_metrics)
from src.features import CURRENT_FEATURES, FEATURES, build_features
from src.labelling import UNAMBIGUOUS_CRITICAL_NEWS2, label_from_news2, label_from_outcome, news2
from src.report import write_report
from src.schema import CRITICAL_HORIZON_H, LABELS, VITAL_COLS, WARNING_HORIZON_H
from src.split import patient_split

ROOT = Path(__file__).resolve().parents[1]
SEED = 42
TARGET_CRITICAL_RECALL = 0.95
EDGE_SIZE_LIMIT_MB = 5.0
MASK_RATE = 0.05                    # training-only simulated sensor dropouts (see _mask_vitals)
RANK = {lab: i for i, lab in enumerate(LABELS)}


def candidate_models(seed: int = SEED, fast: bool = False) -> dict[str, list[tuple[dict, object]]]:
    """Small, documented grids; each entry is (params, unfitted estimator). Class weighting is balanced everywhere
    because Warning (≈3 % of hours) and Critical (≈11 %) are rare and missing them is the costly error."""
    def logreg(c):
        return Pipeline([("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler()),
                         ("model", LogisticRegression(C=c, max_iter=3000, class_weight="balanced"))])

    def rf(depth, leaf, n):
        return RandomForestClassifier(n_estimators=n, max_depth=depth, min_samples_leaf=leaf,
                                      class_weight="balanced_subsample", n_jobs=-1, random_state=seed)

    def hgb(lr, leaves, it):
        return HistGradientBoostingClassifier(learning_rate=lr, max_leaf_nodes=leaves, min_samples_leaf=40, max_iter=it,
                                              l2_regularization=1.0, class_weight="balanced", early_stopping=True,
                                              validation_fraction=0.1, n_iter_no_change=25, random_state=seed)
    if fast:                                       # unit tests: one tiny model per family
        return {"Logistic Regression": [({"C": 1.0}, logreg(1.0))],
                "Random Forest": [({"max_depth": 8, "min_samples_leaf": 5, "n_estimators": 20}, rf(8, 5, 20))],
                "HistGradientBoosting": [({"learning_rate": 0.2, "max_leaf_nodes": 7}, hgb(0.2, 7, 40))]}
    return {
        "Logistic Regression": [({"C": c}, logreg(c)) for c in (0.1, 1.0)],
        "Random Forest": [({"max_depth": 18, "min_samples_leaf": 5, "n_estimators": 150}, rf(18, 5, 150))],
        "HistGradientBoosting": [({"learning_rate": lr, "max_leaf_nodes": n}, hgb(lr, n, it))
                                 for lr, n, it in ((0.1, 15, 200), (0.05, 31, 400))],
    }


def _selection_score(m: dict) -> float:
    """Validation criterion: equal weight on safety (Critical recall) and overall balance (macro-F1)."""
    return 0.5 * m["critical_recall"] + 0.5 * m["macro_f1"]


def most_severe(*preds) -> np.ndarray:
    """Per reading, the most severe of several label arrays."""
    r = np.max([pd.Series(np.asarray(p)).map(RANK).to_numpy() for p in preds], axis=0)
    return np.array(LABELS, dtype=object)[r]


def _mask_vitals(df: pd.DataFrame, rows: np.ndarray, rate: float, seed: int) -> pd.DataFrame:
    """Training-only augmentation: blank one random vital in ``rate`` of the given rows (simulated probe dropout, R9).

    The Kaggle data has no gaps, so without this a tree model would never learn where to send a missing value and
    would default to the bigger branch (usually 'normal'). Validation and test rows are never touched.
    """
    rng = np.random.default_rng(seed)
    pick = rows[rng.random(len(rows)) < rate]
    out = df.copy()
    cols = rng.integers(0, len(VITAL_COLS), len(pick))
    for j, c in enumerate(VITAL_COLS):
        out.loc[pick[cols == j], c] = np.nan
    return out


def _proba(model, X) -> np.ndarray:
    return model.predict_proba(X)


def run(data_dir: str | Path | None = None, seed: int = SEED, out_root: Path = ROOT, fast: bool = False,
        verbose: bool = True, export_dashboard: bool = True) -> dict:
    log = print if verbose else (lambda *a, **k: None)
    t_start = time.time()
    results_dir, models_dir = out_root / "docs" / "results", out_root / "models"
    results_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    # 1 · load + clean (R9: the same cleaning the live stream uses)
    raw, data_report = load_dataset(data_dir)
    log(f"Loaded {data_report['n_rows']:,} hourly readings · {data_report['n_patients']:,} patients · {data_report['dataset']}")
    # The frozen-sensor rule is for minute-level device streams: the simulator clamps extreme vitals at fixed limits
    # (e.g. SpO2 70 %, HR 180), so very sick patients legitimately repeat a value hour after hour.
    df, quality = clean(raw, detect_frozen=False)
    # Records the simulator generated with diastolic ≥ systolic BP are physiologically impossible (all in deteriorating
    # patients). Keeping them with a blanked DBP would make "missing DBP" a spurious marker of deterioration, so these
    # corrupt records are excluded from training and evaluation, and counted in the report.
    corrupt = df["flag_impossible"].to_numpy()
    quality["corrupt_records_excluded"] = int(corrupt.sum())
    df = df.loc[~corrupt].reset_index(drop=True)
    df["hour"] = df["hour"].astype(int)

    # 2 · labels from the recorded outcome; NEWS2 on the same reading is the clinical baseline
    df["label"] = label_from_outcome(df["hour"], df["deterioration_hour"])
    obs = news2(df)
    df["news2"] = obs["news2"]
    df["rule"] = label_from_news2(obs)
    log("Labels: " + ", ".join(f"{k}={v:,}" for k, v in df["label"].value_counts().reindex(LABELS).items()))

    # 3 · patient-level split (stratified by each patient's worst label)
    split = patient_split(df, "label", seed=seed)
    idx = {k: df["patient_id"].isin(v).to_numpy() for k, v in split.items()}
    hours = {k: int(idx[k].sum()) for k in idx}                   # one row = one patient-hour
    log("Split (patients): " + ", ".join(f"{k}={len(v):,}" for k, v in split.items()))

    # 4 · features (training rows get simulated dropouts; val/test are untouched)
    X = build_features(df)
    X_train = build_features(_mask_vitals(df, np.flatnonzero(idx["train"]), MASK_RATE, seed)).loc[idx["train"]]
    y = df["label"].to_numpy()
    y_train, Xv, yv = y[idx["train"]], X.loc[idx["val"]], y[idx["val"]]

    # 5 · baselines + candidate families, best config per family on validation
    results, fitted = {}, {}
    base = DummyClassifier(strategy="most_frequent").fit(X_train, y_train)
    fitted["Majority baseline"] = base
    results["Majority baseline"] = {"params": {}, "val": metrics(yv, base.predict(Xv), hours["val"])}
    results["NEWS2 rule"] = {"params": {}, "val": metrics(yv, df.loc[idx["val"], "rule"], hours["val"])}
    size_mb, fit_s = {}, {}
    for name, grid in candidate_models(seed, fast).items():
        best = None
        for params, est in grid:
            t0 = time.time()
            est.fit(X_train, y_train)
            m = metrics(yv, est.predict(Xv), hours["val"])
            log(f"  {name:22s} {params}  val macroF1={m['macro_f1']:.3f}  critRecall={m['critical_recall']:.3f}  ({time.time() - t0:.0f}s)")
            if best is None or _selection_score(m) > _selection_score(best[1]):
                best = (params, m, est, time.time() - t0)
        fitted[name] = best[2]
        results[name] = {"params": best[0], "val": best[1]}
        fit_s[name] = round(best[3], 1)
        tmp = models_dir / f"_size_probe_{name.replace(' ', '_')}.joblib"
        joblib.dump(best[2], tmp, compress=3)
        size_mb[name] = round(tmp.stat().st_size / 1e6, 2)
        tmp.unlink()

    trained = ["Logistic Regression", "Random Forest", "HistGradientBoosting"]
    deployable = [n for n in trained if n in export_model.EXPORTABLE and size_mb[n] <= EDGE_SIZE_LIMIT_MB]
    selected = max(deployable, key=lambda n: _selection_score(results[n]["val"]))
    best_any = max(trained, key=lambda n: _selection_score(results[n]["val"]))
    model = fitted[selected]
    classes = list(model.classes_)
    log(f"Selected: {selected} (deployable: {', '.join(deployable)}; best overall on validation: {best_any})")

    # 6 · Critical threshold τ and deployment policy, both on validation
    pv = _proba(model, Xv)
    op = choose_threshold(pv, classes, yv, TARGET_CRITICAL_RECALL)
    tau = op["tau"]
    over_v = np.where(df.loc[idx["val"], "news2"].to_numpy() >= UNAMBIGUOUS_CRITICAL_NEWS2, "Critical", "Normal")
    at_tau_v = predict_with_threshold(pv, classes, tau)
    policies = {
        "model": ("Model @ τ", lambda m, rule, over: m),
        "model+override": (f"Model @ τ + single-reading NEWS2 ≥ {UNAMBIGUOUS_CRITICAL_NEWS2}", lambda m, rule, over: most_severe(m, over)),
        "model+floor+override": (f"Model @ τ + NEWS2 rule floor + NEWS2 ≥ {UNAMBIGUOUS_CRITICAL_NEWS2}", lambda m, rule, over: most_severe(m, rule, over)),
    }
    policy_val = {k: metrics(yv, f(at_tau_v, df.loc[idx["val"], "rule"].to_numpy(), over_v), hours["val"]) for k, (_, f) in policies.items()}
    ok = [k for k in policies if policy_val[k]["critical_recall"] >= TARGET_CRITICAL_RECALL] or list(policies)
    policy = min(ok, key=lambda k: policy_val[k]["false_critical_per_patient_day"])
    policy_name = policies[policy][0]
    log(f"τ={tau} (val Critical recall {op['val_critical_recall']}) · policy: {policy_name}")
    for k in policies:
        log(f"  policy {k:22s} val critRecall={policy_val[k]['critical_recall']:.3f} critPrec={policy_val[k]['critical_precision']:.3f} "
            f"false Critical/patient-day={policy_val[k]['false_critical_per_patient_day']:.2f}")

    # 7 · one-shot evaluation on unseen test patients
    Xt, yt, te = X.loc[idx["test"]], y[idx["test"]], df.loc[idx["test"]]
    pt = _proba(model, Xt)
    at_tau = predict_with_threshold(pt, classes, tau)
    over_t = np.where(te["news2"].to_numpy() >= UNAMBIGUOUS_CRITICAL_NEWS2, "Critical", "Normal")
    test_pred = {
        "Majority baseline": fitted["Majority baseline"].predict(Xt),
        "NEWS2 rule": te["rule"].to_numpy(),
        **{n: fitted[n].predict(Xt) for n in trained},
        **{policies[k][0]: f(at_tau, te["rule"].to_numpy(), over_t) for k, (_, f) in policies.items()},
    }
    for n, p in test_pred.items():
        results.setdefault(n, {"params": {"tau": tau}})["test"] = metrics(yt, p, hours["test"])
    deployed = test_pred[policy_name]

    # 8 · early-warning lead time, robustness to dropouts (R9), fairness slices
    tf = te[["patient_id", "hour", "deterioration_hour", "sex", "age", "admission_type"]].assign(
        y_true=yt, y_pred=deployed, y_rule=te["rule"].to_numpy(), y_model=at_tau)
    lead = {"Deployed policy": lead_time(tf, "y_pred"), "NEWS2 rule": lead_time(tf, "y_rule"),
            "Deployed policy (Warning or Critical)": lead_time(tf, "y_pred", levels=("Warning", "Critical"))}
    curves = {}
    for nm, col in (("Deployed policy", "y_pred"), ("NEWS2 rule", "y_rule")):
        curves[nm] = {}
        for k in range(0, 9):
            r = lead_time(tf.assign(_p=np.where(tf["hour"] <= tf["deterioration_hour"] - k, tf[col], "Normal")), "_p")
            curves[nm][k] = r["flagged_by_event_hour"]

    te_drop = _mask_vitals(te, te.index.to_numpy(), 1.0, seed + 1)       # every test reading loses one random vital
    drop_rule = label_from_news2(news2(te_drop))
    drop_model = predict_with_threshold(_proba(model, build_features(te_drop)), classes, tau)
    drop_pred = policies[policy][1](drop_model, drop_rule.to_numpy(),
                                    np.where(news2(te_drop)["news2"].to_numpy() >= UNAMBIGUOUS_CRITICAL_NEWS2, "Critical", "Normal"))
    robustness = {"one vital missing per reading": {
        "deployed": metrics(yt, drop_pred, hours["test"]), "news2_rule_lower_bound": metrics(yt, drop_rule, hours["test"])}}

    tf["age_band"] = pd.cut(pd.to_numeric(tf["age"], errors="coerce"), [0, 44, 64, 79, 200], labels=["18–44", "45–64", "65–79", "80+"])
    slices = {"by_sex": slice_metrics(tf, "sex"), "by_age_band": slice_metrics(tf, "age_band"),
              "by_admission_type": slice_metrics(tf, "admission_type")}

    # 9 · uncertainty (patient-level bootstrap) and feature ablation (same family + settings as the selected model)
    ci = bootstrap_ci(te["patient_id"].to_numpy(), yt, {"NEWS2 rule": test_pred["NEWS2 rule"], selected: test_pred[selected],
                                                        policy_name: deployed}, n_boot=100 if fast else 400, seed=seed, reference="NEWS2 rule")
    ablation = []
    if selected == "HistGradientBoosting":
        hp = results[selected]["params"]
        for nm, cols in {"Current vitals only": CURRENT_FEATURES, "+ 1 h and 3 h trends (deployed)": FEATURES}.items():
            m = HistGradientBoostingClassifier(learning_rate=hp["learning_rate"], max_leaf_nodes=hp["max_leaf_nodes"], min_samples_leaf=40,
                                               max_iter=400, l2_regularization=1.0, class_weight="balanced", early_stopping=True,
                                               validation_fraction=0.1, n_iter_no_change=25, random_state=seed).fit(X_train[cols], y_train)
            mv, mt = metrics(yv, m.predict(Xv[cols])), metrics(yt, m.predict(Xt[cols]))
            ablation.append({"features": nm, "n_features": len(cols), "val_macro_f1": mv["macro_f1"], "val_critical_recall": mv["critical_recall"],
                             "test_macro_f1": mt["macro_f1"], "test_critical_recall": mt["critical_recall"], "test_critical_precision": mt["critical_precision"]})
            log(f"  ablation {nm:34s} test macroF1={mt['macro_f1']:.3f} critRecall={mt['critical_recall']:.3f} critPrec={mt['critical_precision']:.3f}")

    # 10 · explainability: permutation importance of the selected model (validation sample)
    rng = np.random.default_rng(seed)
    vi = rng.choice(np.flatnonzero(idx["val"]), size=min(6000 if fast else 15000, idx["val"].sum()), replace=False)
    pi = permutation_importance(model, X.iloc[vi], y[vi], scoring="f1_macro", n_repeats=3 if fast else 5, random_state=seed, n_jobs=1)
    importance = (pd.DataFrame({"feature": FEATURES, "importance_mean": pi.importances_mean, "importance_std": pi.importances_std})
                  .sort_values("importance_mean", ascending=False).reset_index(drop=True))

    # 11 · artefacts: deployed model (joblib + portable JSON), comparison models that fit the size budget
    for stale in list(models_dir.glob("*.joblib")) + list(models_dir.glob("*.json")):
        stale.unlink()
    file_names = {"Logistic Regression": "logreg_pipeline.joblib", "HistGradientBoosting": "hist_gradient_boosting.joblib"}
    file_names[selected] = "smartvitals_classifier.joblib"
    saved = {}
    for n in trained:
        if n == selected or (n in file_names and size_mb[n] <= EDGE_SIZE_LIMIT_MB):
            joblib.dump(fitted[n], models_dir / file_names[n], compress=3)
            saved[n] = file_names[n]
    one = Xt.iloc[[0]]
    lat = []
    for _ in range(200):
        t0 = time.perf_counter()
        model.predict_proba(one)
        lat.append((time.perf_counter() - t0) * 1000)
    latency_ms = round(float(np.median(lat)), 2)
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    portable = export_model.export(model, selected, FEATURES, tau, {
        "policy": policy, "unambiguous_critical_news2": UNAMBIGUOUS_CRITICAL_NEWS2, "created_utc": created,
        "dataset": data_report["dataset"], "licence": data_report["licence"],
        "label_rule": f"Critical: deterioration within {CRITICAL_HORIZON_H} h or ongoing; Warning: in {CRITICAL_HORIZON_H}–{WARNING_HORIZON_H} h; else Normal",
        "test": {k: results[policy_name]["test"][k] for k in ("critical_recall", "critical_precision", "macro_f1", "false_critical_per_patient_day")}})
    paths = [models_dir / "smartvitals_model.json"]
    if export_dashboard and (out_root / "dashboard" / "src").exists():
        paths.append(out_root / "dashboard" / "src" / "smartvitals_model.json")
    json_bytes = export_model.save(portable, *paths)
    ref = export_model.predict_proba_json(portable, Xt.iloc[:2000].to_numpy())
    export_err = float(np.abs(ref - pt[:2000]).max())
    log(f"Portable export: {json_bytes / 1e3:.0f} kB, max |Δp| vs scikit-learn on 2,000 test rows = {export_err:.2e}")

    metadata = {
        "selected_model": selected, "model_file": "smartvitals_classifier.joblib", "portable_model_file": "smartvitals_model.json",
        "classes": classes, "feature_columns": FEATURES, "n_features": len(FEATURES), "critical_threshold_tau": tau, "operating_point": op,
        "label_rule": portable["label_rule"],
        "deployment_policy": {"id": policy, "name": policy_name, "unambiguous_critical_news2": UNAMBIGUOUS_CRITICAL_NEWS2,
                              "use_override": policy != "model", "use_rule_floor": policy == "model+floor+override",
                              "description": "final class = model at τ" + (" or Critical if single-reading NEWS2 ≥ 9" if policy != "model" else "")
                                             + (" , never below the NEWS2 rule" if policy == "model+floor+override" else "")
                                             + "; NEWS2 is still shown to clinicians and runs at the ward gateway when the cloud is unreachable"},
        "policy_validation": {k: {m: policy_val[k][m] for m in ("critical_recall", "critical_precision", "false_critical_per_patient_day", "macro_f1")} for k in policies},
        "test_metrics_deployment_policy": results[policy_name]["test"], "test_metrics_selected": results[policies["model"][0]]["test"],
        "data_source": {k: data_report[k] for k in ("source", "dataset", "url", "licence", "n_rows", "n_patients", "sha256_matches_published")},
        "split_patients": {k: len(v) for k, v in split.items()}, "seed": seed, "params": {n: results[n]["params"] for n in trained},
        "model_sizes_mb": size_mb, "saved_files": saved, "single_reading_latency_ms": latency_ms, "portable_json_kb": round(json_bytes / 1e3, 1),
        "portable_max_abs_diff": export_err, "sklearn_version": sklearn.__version__, "python_version": platform.python_version(), "created_utc": created,
    }
    (models_dir / "model_metadata.json").write_text(json.dumps(metadata, indent=2, default=str))

    # 12 · figures + results
    order = ["Majority baseline", "NEWS2 rule", *trained, *[policies[k][0] for k in policies]]
    short = {policies["model"][0]: f"{selected} @ τ={tau}", policies["model+override"][0]: "@ τ + NEWS2 ≥ 9 override",
             policies["model+floor+override"][0]: "@ τ + NEWS2 floor + override"}
    for stale in results_dir.glob("*.png"):
        stale.unlink()
    figs = {"NEWS2 rule": "confusion_news2_rule.png", selected: f"confusion_{selected.lower().replace(' ', '_')}.png",
            policy_name: "confusion_deployed_policy.png"}
    for n, f in figs.items():
        plot_confusion(results[n]["test"]["confusion_matrix"], f"{short.get(n, n)} · test patients", results_dir / f)
        results[n]["confusion_png"] = f
    table = pd.DataFrame([{"model": short.get(n, n), **{k: results[n]["test"][k] for k in ("macro_f1", "critical_recall")}} for n in order])
    plot_comparison(table, results_dir / "model_comparison.png")
    ci_t = classes.index("Critical")
    points = {"NEWS2 rule": (results["NEWS2 rule"]["test"]["critical_recall"], results["NEWS2 rule"]["test"]["critical_precision"])}
    for k in policies:
        r = results[policies[k][0]]["test"]
        points[short[policies[k][0]] + (" (deployed)" if k == policy else "")] = (r["critical_recall"], r["critical_precision"])
    plot_pr_critical(yt, pt[:, ci_t], points, results_dir / "pr_curve_critical.png")
    plot_importance(importance, results_dir / "feature_importance.png")
    plot_lead_time(curves, results_dir / "lead_time.png")

    summary = {
        "data_report": data_report, "quality_report": quality, "n_features": len(FEATURES), "features": FEATURES,
        "label_distribution": {k: pd.Series(y[idx[k]]).value_counts().reindex(LABELS, fill_value=0).to_dict() for k in idx},
        "split_patients": {k: len(v) for k, v in split.items()}, "hours": hours, "selected": selected, "best_overall": best_any,
        "deployable": deployable, "operating_point": op, "policy": policy, "policy_name": policy_name, "policy_validation": metadata["policy_validation"],
        "policies": {k: v[0] for k, v in policies.items()}, "results": results, "order": order, "short": short,
        "slices": {k: v.to_dict(orient="records") for k, v in slices.items()}, "robustness": robustness, "lead_time": lead, "lead_curves": curves,
        "importance": importance.head(16).to_dict(orient="records"), "latency_ms": latency_ms, "sizes_mb": size_mb, "fit_s": fit_s,
        "bootstrap_ci": ci, "ablation": ablation, "portable_kb": round(json_bytes / 1e3, 1), "export_err": export_err,
        "mask_rate": MASK_RATE, "runtime_s": round(time.time() - t_start, 1), "metadata": metadata,
    }
    (results_dir / "metrics.json").write_text(json.dumps(summary, indent=2, default=str))
    write_report(summary, results_dir / "first_model.md")
    log(f"Done in {summary['runtime_s']} s → docs/results/first_model.md, models/smartvitals_classifier.joblib + smartvitals_model.json")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", help="folder containing patients.csv and vitals_timeseries.csv (default: data/hospital_deterioration)")
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args()
    run(a.data, a.seed)
