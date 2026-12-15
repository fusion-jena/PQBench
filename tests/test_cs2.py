from dataclasses import replace
from pathlib import Path
import os

import pytest

from kgc_eval.cs2 import summarize_reasoning, compare_baseline
from kgc_eval.reasoner import ReasonerRun, run_robot_reasoner


def run_record(**changes):
    record = ReasonerRun("ok", "ELK", ["robot"], "ROBOT version 1.9.10", [], 0, 1.0, "input.owl", "out.owl", [], None, [], "", "")
    return replace(record, **changes)


@pytest.mark.parametrize("log, expected, consistent, count", [
    ("ERROR org.obolibrary.robot.ReasonerHelper - The ontology is inconsistent. TIP: use a tool like Protege to find explanations", "inconsistent", False, None),
    ("ERROR org.obolibrary.robot.ReasonerHelper - There are 1 unsatisfiable classes in the ontology.\nERROR org.obolibrary.robot.ReasonerHelper -     unsatisfiable: http://example.org/Bad", "consistent_with_unsatisfiable_classes", True, 1),
    ("ERROR org.obolibrary.robot.ReasonerHelper - There are 1 unsatisfiable properties in the ontology.", "consistent_with_unsatisfiable_properties", True, 0),
])
def test_logical_failures_are_not_execution_failures(log, expected, consistent, count):
    result = summarize_reasoning(run_record(status="failed", returncode=1, stdout=log))
    assert result["RunSuccess"] == 1
    assert result["reasoner_outcome"] == expected
    assert result["observed_consistent"] is consistent
    assert result["Nunsat_observed"] == count
    assert result["CS2"] is None


def test_coverage_errors_do_not_become_clean_consistency_scores():
    result = summarize_reasoning(run_record(stdout="Input ontology contains 134 triple(s) that could not be parsed", stderr="unsupported axiom"))
    assert result["unparsed_triples"] == 134
    assert result["unsupported_messages"] == ["unsupported axiom"]
    assert result["observed_consistent"] is True
    assert result["CS2"] is None
    assert result["coverage"] == "partial_or_unverified"


@pytest.mark.parametrize("status, log, expected", [
    ("failed", "java.lang.OutOfMemoryError: Java heap space", "out_of_memory"),
    ("timeout", "", "timeout"),
    ("unavailable", "", "unavailable"),
    ("failed", "some new error", "failed"),
    ("failed", "UnsupportedOperationException", "unsupported_input"),
])
def test_execution_failure_is_undetermined(status, log, expected):
    result = summarize_reasoning(run_record(status=status, returncode=1, stderr=log))
    assert result["execution_status"] == expected
    assert result["RunSuccess"] == 0
    assert result["observed_consistent"] is None


def test_unknown_robot_version_fails_closed():
    assert summarize_reasoning(run_record(robot_version="ROBOT version 99"))["observed_consistent"] is None


def test_baseline_attribution():
    assert "Baseline already" in compare_baseline({"observed_consistent": False}, {"observed_consistent": False})
    assert "only after" in compare_baseline({"observed_consistent": True}, {"observed_consistent": False})


@pytest.mark.external
@pytest.mark.parametrize("kind, consistent, unsat", [("clean", True, 0), ("inconsistent", False, None), ("incoherent", True, 1)])
def test_robot_logical_cases(tmp_path: Path, kind, consistent, unsat):
    jar = os.environ.get("KGC_TEST_ROBOT_JAR")
    if not jar:
        pytest.skip("Set KGC_TEST_ROBOT_JAR to run real ROBOT integration tests")
    ontology = tmp_path / "o.ttl"
    ontology.write_text("""@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:A a owl:Class ; owl:disjointWith ex:B .
ex:B a owl:Class .
""" + ("ex:Bad a owl:Class ; rdfs:subClassOf ex:A, ex:B ." if kind == "incoherent" else ""), encoding="utf-8")
    graph = tmp_path / "g.ttl"
    graph.write_text("@prefix ex: <http://example.org/> . ex:x a ex:A" + (", ex:B" if kind == "inconsistent" else "") + " .", encoding="utf-8")
    result = summarize_reasoning(run_robot_reasoner([ontology], data_graph=graph, robot=jar, work_dir=tmp_path / "work"))
    assert result["RunSuccess"] == 1, result
    assert result["observed_consistent"] is consistent, result
    assert result["Nunsat_observed"] == unsat, result


MALFORMED = 'Literal "12.0"^^<http://www.w3.org/2001/XMLSchema#nonNegativeInteger> is malformed'


def test_malformed_literal_is_not_logical_inconsistency():
    result = summarize_reasoning(run_record(reasoner="HermiT", status="failed",
                                           returncode=1, stdout=MALFORMED))
    assert result["execution_status"] == "malformed_input"
    assert result["malformed_literal_messages"] == [MALFORMED]
    assert result["RunSuccess"] == 0
    assert result["reasoner_outcome"] == "undetermined"
    assert result["observed_consistent"] is None
    assert result["CS2"] is None


@pytest.mark.parametrize("changes, expected", [
    ({"status": "timeout"}, "timeout"),
    ({"robot_version": "ROBOT version 99"}, "failed"),
    ({"stdout": "Some input is malformed"}, "failed"),
    ({"stderr": "java.lang.OutOfMemoryError"}, "out_of_memory"),
])
def test_malformed_diagnostic_preserves_failure_boundaries(changes, expected):
    options = dict(reasoner="HermiT", status="failed", returncode=1, stdout=MALFORMED)
    options.update(changes)
    result = summarize_reasoning(run_record(**options))
    assert result["execution_status"] == expected
    assert result["observed_consistent"] is None
    assert result["malformed_literal_messages"] == []
