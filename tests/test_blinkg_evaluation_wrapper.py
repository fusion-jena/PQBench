from __future__ import annotations

from pathlib import Path

from rdflib import Graph

from kgc_eval.evaluation.blinkg import (
    evaluate_mapping_tables,
    macro_average,
    micro_average,
    summarize_metrics,
)


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def fake_evaluator(predictions, gold, ontology, threshold=0.8, threshold_per_column=None):
    assert len(predictions) == len(gold)
    assert isinstance(ontology, Graph)
    assert threshold == 0.8

    return {
        "Data Reference": {
            "TP": 2,
            "FP": 0,
            "FN": 0,
            "precision": 1.0,
            "recall": 1.0,
            "f1": 1.0,
        },
        "Ontology Property": {
            "TP": 1,
            "FP": 1,
            "FN": 1,
            "precision": 0.5,
            "recall": 0.5,
            "f1": 0.5,
        },
    }


def test_evaluate_mapping_tables_uses_evaluator(tmp_path: Path) -> None:
    table = (
        HEADER
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n"
        + "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n"
    )

    predictions = write_file(tmp_path / "predictions.csv", table)
    gold = write_file(tmp_path / "gold.csv", table)

    metrics = evaluate_mapping_tables(
        predictions,
        gold,
        evaluator=fake_evaluator,
    )

    assert metrics["Data Reference"]["f1"] == 1.0
    assert metrics["Ontology Property"]["f1"] == 0.5


def test_macro_average() -> None:
    metrics = {
        "A": {"TP": 1, "FP": 0, "FN": 0, "precision": 1.0, "recall": 1.0, "f1": 1.0},
        "B": {"TP": 1, "FP": 1, "FN": 1, "precision": 0.5, "recall": 0.5, "f1": 0.5},
    }

    assert macro_average(metrics) == {
        "precision": 0.75,
        "recall": 0.75,
        "f1": 0.75,
    }


def test_micro_average() -> None:
    metrics = {
        "A": {"TP": 2, "FP": 0, "FN": 0, "precision": 1.0, "recall": 1.0, "f1": 1.0},
        "B": {"TP": 1, "FP": 1, "FN": 2, "precision": 0.5, "recall": 1 / 3, "f1": 0.4},
    }

    summary = micro_average(metrics)

    assert summary["TP"] == 3
    assert summary["FP"] == 1
    assert summary["FN"] == 2
    assert summary["precision"] == 3 / 4
    assert summary["recall"] == 3 / 5


def test_summarize_metrics_contains_columns_macro_micro() -> None:
    metrics = {
        "A": {"TP": 1, "FP": 0, "FN": 0, "precision": 1.0, "recall": 1.0, "f1": 1.0},
    }

    summary = summarize_metrics(metrics)

    assert "columns" in summary
    assert "macro" in summary
    assert "micro" in summary