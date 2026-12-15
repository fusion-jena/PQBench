from __future__ import annotations

import json
from pathlib import Path

import pytest

from kgc_eval.blinkg_adapter.mapping_validation import (
    load_function_registry,
    mapping_syntactic_validity_report,
    summarize_sv1,
)
from kgc_eval.blinkg_adapter.validation import MappingValidationError


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_sv1_report_scores_valid_multisource_mapping(tmp_path: Path) -> None:
    children = write_file(
        tmp_path / "children.csv",
        "child_id,parent_id,label\n"
        "c1,p1,first\n"
        "c2,p2,second\n",
    )
    parents = write_file(
        tmp_path / "parents.csv",
        "parent_id,label\n"
        "p1,parent one\n"
        "p2,parent two\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "children.csv label,http://example.org/label,http://example.org/Child,,"
        + "ex:child/{child_id},,xsd:string,,,\n"
        + "children.csv parent_id,http://example.org/parent,http://example.org/Child,http://example.org/Parent,"
        + "ex:child/{child_id},children.csv parent_id = parents.csv parent_id,,,,\n"
        + "parents.csv label,http://example.org/label,http://example.org/Parent,,"
        + "ex:parent/{parent_id},,xsd:string,,,\n",
    )

    report = mapping_syntactic_validity_report(mapping, [children, parents])
    summary = summarize_sv1(report)

    assert not report.empty
    assert set(report["Status"]) == {"pass"}
    assert summary["micro"]["score"] == 1.0
    assert summary["macro"]["score"] == 1.0
    assert summary["criteria"]["SV-join"]["applicable"] == 1
    assert summary["criteria"]["SV-src"]["applicable"] == 3


def test_sv1_report_records_failures_without_aborting(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "id,label\n"
        "1,alpha\n"
        "2,beta\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "data.csv missing,http://example.org/p,http://example.org/Thing,,"
        + "{id},,xsd:notARealDatatype,en_US,,\n",
    )

    report = mapping_syntactic_validity_report(mapping, source)
    summary = summarize_sv1(report)

    failures = set(report.loc[report["Status"] == "fail", "Criterion ID"])
    assert {"SV-src", "SV-iri", "SV-dtype", "SV-lang"}.issubset(failures)
    assert summary["micro"]["failed"] == 4
    assert summary["micro"]["score"] == 0.0


def test_join_coverage_is_not_part_of_sv1_join_validity(tmp_path: Path) -> None:
    children = write_file(
        tmp_path / "children.csv",
        "child_id,parent_id\n"
        "c1,p1\n"
        "c2,missing-parent\n",
    )
    parents = write_file(
        tmp_path / "parents.csv",
        "parent_id\n"
        "p1\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "children.csv parent_id,http://example.org/parent,http://example.org/Child,http://example.org/Parent,"
        + "ex:child/{child_id},children.csv parent_id = parents.csv parent_id,,,,\n"
        + "parents.csv parent_id,http://example.org/id,http://example.org/Parent,,"
        + "ex:parent/{parent_id},,xsd:string,,,\n",
    )

    report = mapping_syntactic_validity_report(mapping, [children, parents])
    join_result = report.loc[report["Criterion ID"] == "SV-join"].iloc[0]

    assert join_result["Status"] == "pass"
    assert "coverage" not in str(join_result["Detail"]).lower()


def test_function_existence_uses_explicit_registry(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "id,date\n1,2026-09-15\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "data.csv date,http://example.org/date,http://example.org/Thing,,"
        + "ex:item/{id},,xsd:date,,normalizeDate,normalized_date\n",
    )

    with pytest.raises(MappingValidationError, match="no function registry"):
        mapping_syntactic_validity_report(mapping, source)

    registry_path = write_file(
        tmp_path / "functions.json",
        json.dumps({"functions": ["normalizeDate"]}),
    )
    registry = load_function_registry(registry_path)
    report = mapping_syntactic_validity_report(
        mapping,
        source,
        function_registry=registry,
    )

    function_result = report.loc[report["Criterion ID"] == "SV-func"].iloc[0]
    assert function_result["Status"] == "pass"
