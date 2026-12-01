"""Patient-level train / validation / test split (never a random row split).

Rows from one patient are highly correlated minute to minute. A random row split would put
almost-identical neighbouring readings in train and test and report inflated scores. Grouping
by ``patient_id`` means the test set measures performance on patients the model has never seen.

Patients are stratified by their *worst* label so Critical patients appear in every split.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from src.schema import LABEL_RANK


def patient_split(df: pd.DataFrame, label_col: str = "label", val: float = 0.15, test: float = 0.15,
                  seed: int = 42) -> dict[str, np.ndarray]:
    """Return {'train'|'val'|'test': array of patient IDs}. Disjoint by construction."""
    worst = df.groupby("patient_id")[label_col].agg(lambda s: max(s.map(LABEL_RANK)))
    pids, strata = worst.index.to_numpy(), worst.to_numpy()
    strat = strata if np.bincount(strata).min() >= 3 else None
    train_val, test_ids = train_test_split(pids, test_size=test, random_state=seed, stratify=strat)
    strat_tv = worst.loc[train_val].to_numpy() if strat is not None else None
    train_ids, val_ids = train_test_split(train_val, test_size=val / (1 - test), random_state=seed, stratify=strat_tv)
    split = {"train": np.sort(train_ids), "val": np.sort(val_ids), "test": np.sort(test_ids)}
    assert not (set(split["train"]) & set(split["val"]) or set(split["train"]) & set(split["test"])
                or set(split["val"]) & set(split["test"])), "patient leakage between splits"
    return split
