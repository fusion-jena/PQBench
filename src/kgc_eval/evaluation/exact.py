"""Deterministic SA1 exact matching; does not import BLINKG or an embedding model."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment


def precision_recall_f1(tp: int, fp: int, fn: int) -> dict:
    return {
        "TP": tp, "FP": fp, "FN": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
    }


def align_mapping_rows(predictions: pd.DataFrame, gold: pd.DataFrame) -> list[tuple[tuple, tuple]]:
    """Align rows one-to-one, prioritizing equal nonempty source references.

    Among alignments with the most source-reference matches, maximize exact
    nonempty cell matches. Sort normalized rows first so input order cannot
    change tie-breaking. No gold row can be reused; extra rows pair with blanks.
    This is benchmark-owned alignment, not BLINKG's greedy similarity alignment.
    """
    columns = list(gold.columns)
    pred_rows = sorted(map(tuple, predictions[columns].itertuples(index=False, name=None)))
    gold_rows = sorted(map(tuple, gold[columns].itertuples(index=False, name=None)))
    pairs = []
    used_p, used_g = set(), set()
    if pred_rows and gold_rows:
        source = columns.index("Data Reference")
        # One extra equal source must outweigh all secondary cell matches.
        source_weight = min(len(pred_rows), len(gold_rows)) * len(columns) + 1
        weights = np.zeros((len(pred_rows), len(gold_rows)), dtype=np.int64)
        for i, p in enumerate(pred_rows):
            for j, g in enumerate(gold_rows):
                weights[i, j] = sum(bool(a) and a == b for a, b in zip(p, g))
                if p[source] and p[source] == g[source]:
                    weights[i, j] += source_weight
        pi, gi = linear_sum_assignment(weights, maximize=True)
        for i, j in zip(pi, gi):
            pairs.append((pred_rows[i], gold_rows[j]))
            used_p.add(i)
            used_g.add(j)
    empty = ("",) * len(columns)
    pairs.extend((row, empty) for i, row in enumerate(pred_rows) if i not in used_p)
    pairs.extend((empty, row) for j, row in enumerate(gold_rows) if j not in used_g)
    return pairs


def evaluate_exact(predictions: pd.DataFrame, gold: pd.DataFrame) -> dict:
    """Evaluate exact reference agreement using one-to-one row alignment."""
    columns = list(gold.columns)
    pairs = align_mapping_rows(predictions, gold)
    metrics = {}
    for k, column in enumerate(columns):
        tp = fp = fn = 0
        for p, g in pairs:
            a, b = p[k], g[k]
            if a and a == b:
                tp += 1
            else:
                fp += bool(a)
                fn += bool(b)
        metrics[column] = precision_recall_f1(tp, fp, fn)
    return metrics
