"""Operational semantic scores must not depend on the source-role inventory."""
from types import SimpleNamespace

import pytest
from rdflib import Graph, Namespace, RDF, RDFS, Literal

from kgc_eval.benchmark_contracts import sha256_file
from kgc_eval.benchmark_quality import dump
from kgc_eval.benchmark_semantic import operational_readiness, run_aligned_semantic

EX = Namespace("urn:test:")


def graphs():
    p, g, ontology = Graph(), Graph(), Graph()
    ontology.add((EX.Trip, RDF.type, RDFS.Class))
    for graph, node in ((p, EX.c), (g, EX.r)):
        graph.add((node, RDF.type, EX.Trip))
        graph.add((node, EX.id, Literal("001")))
        graph.add((node, EX.code, EX.code1))
    # A genuine missing reference resource in this supported control.
    g.add((EX.missing, RDF.type, EX.Trip))
    g.add((EX.missing, EX.id, Literal("002")))
    return p, g, ontology


def evidence():
    return {
        "pairs": {str(EX.c): str(EX.r)},
        "candidate_errors": [], "reference_errors": [],
        "unresolved_candidate_subjects": [], "unresolved_reference_subjects": [],
        "excluded_pairs": [], "excluded_shared_keys": 0,
        "candidate_mapping_object_iris": [str(EX.code1)],
        "reference_mapping_object_iris": [str(EX.code1)],
        "shared_mapping_object_iris": [str(EX.code1)],
        "projected_one_to_one_pairs": 1,
    }


def test_incomplete_graph_can_have_resolved_operational_scope():
    p, g, o = graphs()
    ev = evidence()
    result = operational_readiness(p, g, o, ev["pairs"], [], ev)
    assert result["resolved_under_policy"]
    assert result["unmatched_reference_subjects"] == 1
    ev["excluded_pairs"] = [[str(EX.c), str(EX.r)]]
    assert not operational_readiness(p, g, o, ev["pairs"], [], ev)["resolved_under_policy"]


def test_unknown_object_and_unresolved_subject_are_partial():
    p, g, o = graphs()
    ev = evidence()
    p.add((EX.c, EX.code, EX.unknown))
    readiness = operational_readiness(p, g, o, ev["pairs"], [], ev)
    assert not readiness["resolved_under_policy"]
    assert readiness["ungrounded_candidate_object_only_iris"] == [str(EX.unknown)]
    assert "object_only_iris_without_grounding" in readiness["reasons"]
    ev["unresolved_candidate_subjects"] = [str(EX.c)]
    assert "unresolved_candidate_subjects" in operational_readiness(p, g, o, ev["pairs"], [], ev)["reasons"]


def test_semantic_evaluator_does_not_require_independent_identity_audit(tmp_path):
    p, g, o = graphs()
    for graph, name in ((p, "candidate.ttl"), (g, "reference.ttl"), (o, "ontology.ttl")):
        graph.serialize(destination=str(tmp_path / name), format="turtle")
    ev = evidence()
    ev.update(candidate_graph_sha256=sha256_file(tmp_path / "candidate.ttl"),
              reference_graph_sha256=sha256_file(tmp_path / "reference.ttl"))
    out = tmp_path / "out"
    dump(out / "evaluation/E2/provenance/alignment_projection.json", ev)
    report = SimpleNamespace(scenario="target", metrics=[])
    reference = SimpleNamespace(graph="reference.ttl", status="provisional")
    artifacts = run_aligned_semantic(
        report=report, root=tmp_path, out=out, reference=reference,
        graph_path=tmp_path / "candidate.ttl", ontologies=[tmp_path / "ontology.ttl"],
        identity_summary={}, provenance=ev)
    assert "evaluation/E2/semantic_full_scope.json" in artifacts
    scores = {m.variant: m for m in report.metrics if m.metric_id == "SA2"}
    assert scores["evidence_full_raw_micro"].status == "computed"
    assert scores["evidence_full_raw_micro"].value == pytest.approx(6/8)
    assert scores["aligned_raw_micro"].status == "partial"
    assert next(m for m in report.metrics if m.metric_id == "SA3"
                and m.variant == "evidence_full_restricted").status == "partial"
    assert next(m for m in report.metrics if m.metric_id == "SA4"
                and m.variant == "evidence_full_raw").status == "computed"


@pytest.mark.parametrize("baseline,candidate,expected_status,expected_value", [
    (True, False, "partial", 0.0),
    (False, False, "blocked", None),
    (None, False, "blocked", None),
    (True, None, "partial", 0.75),
    (True, True, "partial", 0.75),
])
def test_sa3_observed_consistency_policy(tmp_path, baseline, candidate, expected_status, expected_value):
    p, g, o = graphs()
    for graph, name in ((p, "candidate.ttl"), (g, "reference.ttl"), (o, "ontology.ttl")):
        graph.serialize(destination=str(tmp_path / name), format="turtle")
    ev = evidence()
    ev.update(candidate_graph_sha256=sha256_file(tmp_path / "candidate.ttl"),
              reference_graph_sha256=sha256_file(tmp_path / "reference.ttl"))
    out = tmp_path / "out"
    dump(out / "evaluation/E2/provenance/alignment_projection.json", ev)
    dump(out / "evaluation/E2/cs2_reasoning.json",
         {"baseline": {"observed_consistent": baseline},
          "candidate": {"observed_consistent": candidate}})
    report = SimpleNamespace(scenario="target", metrics=[])
    run_aligned_semantic(report=report, root=tmp_path, out=out,
        reference=SimpleNamespace(graph="reference.ttl", status="provisional"),
        graph_path=tmp_path / "candidate.ttl", ontologies=[tmp_path / "ontology.ttl"],
        identity_summary={}, provenance=ev)
    score = next(m for m in report.metrics if m.metric_id == "SA3"
                 and m.variant == "evidence_full_restricted")
    assert score.status == expected_status
    if expected_value is None:
        assert score.value is None
    else:
        assert score.value == pytest.approx(expected_value)
    assert next(m for m in report.metrics if m.metric_id == "SA2"
                and m.variant == "evidence_full_raw_micro").value == pytest.approx(0.75)
    if candidate is False:
        aligned = next(m for m in report.metrics if m.metric_id == "SA3"
                       and m.variant == "aligned_restricted")
        assert aligned.status == "blocked" and aligned.value is None


def test_confirmed_duplicate_disposition_does_not_block_known_structural_penalty():
    p, g, o = graphs()
    p.add((EX.duplicate1, RDF.type, EX.Trip))
    p.add((EX.duplicate2, RDF.type, EX.Trip))
    ev = evidence()
    ev["excluded_pairs"] = [[str(EX.duplicate1), str(EX.missing)],
                            [str(EX.duplicate2), str(EX.missing)]]
    ev["confirmed_duplicate_groups"] = [{
        "candidate_iris": [str(EX.duplicate1), str(EX.duplicate2)],
        "reference_iri": str(EX.missing)}]
    readiness = operational_readiness(p, g, o, ev["pairs"], [], ev)
    assert readiness["resolved_under_policy"]
    assert readiness["confirmed_duplicate_excluded_pairs"] == 2
    # Another unresolved candidate is still a blocker.
    p.add((EX.unknown, RDF.type, EX.Trip))
    assert not operational_readiness(p, g, o, ev["pairs"], [], ev)["resolved_under_policy"]
