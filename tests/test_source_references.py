from pathlib import Path
import json
import pandas as pd
import pytest

from kgc_eval.benchmark_contracts import load_manifest
from kgc_eval.evaluation.source_references import (
    ReferenceRequirements, extract_references, source_headers,
    evaluate_cm1,
)

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/gtfs_compact"


def test_field_clauses():
    headers = {"a.csv": {"id", "name", "other", "fk", "unused"},
               "b.csv": {"key"}}
    base = {"Entity Class": "ex:A", "Subject Generation": "urn:a:{id}",
            "Ontology Property": "ex:p"}
    rows = [
        {**base, "Data Reference": "a.csv name"},
        {**base, "Data Reference": "a.csv fk", "Related Entity Class": "ex:B",
         "Join": "a.csv fk = b.csv key"},
        {**base, "Data Reference": "concat(a.csv name,a.csv other)"},
        {**base, "Data Reference": 'a.csv constant:"unused"'},
        {**base, "Data Reference": "a.csv absent"},
        {**base, "Data Reference": "a.csv unused", "Ontology Property": "",
         "Entity Class": ""},
        {**base, "Data Reference": "a.csv unused", "Ontology Property": ""},
        {**base, "Data Reference": "a.csv unused", "Related Entity Class": "ex:B",
         "Join": "a.csv unused = b.csv nonexistent"},
    ]
    used, diagnostic = extract_references(pd.DataFrame(rows).fillna(""), headers)
    assert set(used) == {("a.csv", "id"), ("a.csv", "name"), ("a.csv", "other"),
                         ("a.csv", "fk"), ("b.csv", "key")}
    assert len(diagnostic) == 2


def test_prepared_reference():
    headers = {"a.csv": {"id", "name"}}
    frame = pd.DataFrame([{"Entity Class": "ex:A", "Ontology Property": "ex:id",
                           "Subject Generation": "urn:a:{id}", "Data Reference": "keys.csv id"}])
    used, diagnostic = extract_references(frame, headers, preparation={"operations": [
        {"operation": "distinct_sorted", "input": "data/a.csv", "output": "keys.csv",
         "column": "id"}]})
    assert set(used) == {("a.csv", "id")}
    assert not diagnostic


def test_required_inventory_and_original_reference():
    spec = load_manifest(CASE / "required_source_references.json", ReferenceRequirements)
    sources = sorted((CASE / "InputData").glob("*.csv"))
    assert len(spec.references) == 67
    assert sum(map(len, source_headers(sources).values())) == 75
    assert next(r for r in spec.references if r.source == "trips.csv" and
                r.column == "shape_id").basis == ["CQ:Q09"]
    result = evaluate_cm1(ROOT / "datasets/gtfs_compact/MappingTable/gold.csv",
                          sources, spec)
    # Upstream reference has legacy function declarations; inspect exact
    # field evidence separately from unsupported syntax.
    assert {"source": "trips.csv", "column": "shape_id"} in result["missing"]
    assert result["per_source"]["feed_info.csv"]["score"] is None
    assert result["macro"]["applicable_sources"] == 9


@pytest.mark.integration
def test_integrated_control(compact_control):
    out, report = compact_control
    result = json.loads((out / "run/evaluation/E1/cm1.json").read_text(encoding="utf-8"))
    assert result["status"] == "computed"
    assert result["micro"]["numerator"] == 4
    assert result["micro"]["denominator"] == 67
    assert result["missing_reference_count"] == 63
    assert result["macro"]["score"] == pytest.approx((1/7+1/9+1/8+1/10)/9)
    assert next(m for m in report.metrics if m.metric_id == "CM1" and
                m.variant == "micro").value == pytest.approx(4/67)
    assert "required_source_references.json" not in (out / "task/task.json").read_text()
