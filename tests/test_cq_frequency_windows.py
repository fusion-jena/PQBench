"""Q17 frequency-window source bag, inverse transformations and negative tests."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD

from kgc_eval import cq_frequency_windows as frequency
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_pipeline
from kgc_eval.cq_sparql_executor import execute_query_ir


def _build():
    q = frequency.question()
    gold, records, source = frequency.oracle(q, frequency.SOURCE)
    plan = provenance.resolve(
        q, shared.mapping_rows(frequency.MAPPING),
        shared.rdf_prefixes(frequency.PREFIXES),
        provenance.load_lineage(frequency.MANIFEST), {},
        source_manifest=frequency.MANIFEST,
        allow_identity_verified_output_transforms=True,
    )
    return q, gold, records, source, plan


def test_q17_independent_source_oracle_window_bag():
    q, gold, records, source, plan = _build()
    assert len(gold) == 116
    assert len(set(gold)) == 116
    assert source["independent_of_candidate_mapping_and_rdf"]
    assert plan["status"] == "supported_provenance_graph_fragment"
    assert len(plan["source_joins"]) == 2
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    assert plan["roles"]["trip"] != plan["roles"]["route"]
    assert q["answer"]["distinct"] is False


def test_q17_generated_query_and_source_identity_proof():
    q, gold, records, source, plan = _build()
    proof = frequency.frequency_identity_proof(q, plan, records)
    assert proof["source_window_rows"] == 116
    assert proof["unique_candidate_frequency_iris"] == 116
    ir = provenance.build_query_ir(q, plan)
    assert ir.select == q["answer"]["select"]
    assert not ir.distinct
    count = shared.optimize_bound_type_constraints(ir)
    assert count >= 3
    query = shared.render_query(ir)
    assert "SELECT DISTINCT" not in query
    assert "frequency_start" in query
    assert "frequency_end" in query
    assert "route_type" in query
    assert "GROUP BY" not in query


def test_q17_output_transform_checks_are_source_identity_scoped():
    q, _, records, _, plan = _build()
    checks, report = frequency.source_value_checks(q, plan, records)
    assert set(checks) == {"route_short_name", "route_type"}
    assert checks["route_short_name"]["comparison"] == "lexical"
    assert checks["route_type"]["comparison"] == "iri"
    assert len(checks["route_short_name"]["by_subject_iri"]) == 13
    assert len(checks["route_type"]["by_subject_iri"]) == 13
    assert report["route_type"]["function"] == "kgc:enumIRI"
    assert report["route_short_name"]["function"] == "grel:toUpperCase"


def test_q17_identity_collision_fails_without_coalescing_bag(tmp_path):
    q, gold, records, _, plan = _build()
    f = q["source"]["tables"]["f"]["file"]
    _, rows = _read_csv(frequency.SOURCE / f)
    rows.append(dict(rows[0]))
    adapted = dict(records)
    adapted["f"] = rows
    with pytest.raises(frequency.UnsupportedFrequencyRows, match="collapse"):
        frequency.frequency_identity_proof(q, plan, adapted)


def _read_csv(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        r = csv.DictReader(stream)
        return list(r.fieldnames), list(r)


@pytest.mark.integration
def test_plain_rdf_literal_matches_declared_xsd_string(tmp_path):
    q, _, records, _, plan = _build()
    checks, _ = frequency.source_value_checks(q, plan, records)
    route_iri, evidence = next(iter(
        checks["route_short_name"]["by_subject_iri"].items()))
    graph = Graph()
    predicate = URIRef("http://example.org/shortName")
    graph.add((URIRef(route_iri), predicate, Literal(
        evidence["prepared"], datatype=None)))
    rdf = tmp_path / "plain_string.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["route", "route_short_name"],
        triples=[shared.Triple(
            shared.var("route"), shared.iri(str(predicate)),
            shared.var("route_short_name"))],
    )
    result = execute_query_ir(
        rdf, ir, {"route": {route_iri: ("route-key",)}},
        source_value_checks={"route_short_name": checks["route_short_name"]},
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"] == [(("route-key",), evidence["original"])]


@pytest.mark.integration
def test_wrong_lexical_value_is_not_masked_by_string_equivalence(tmp_path):
    q, _, records, _, plan = _build()
    checks, _ = frequency.source_value_checks(q, plan, records)
    route_iri, evidence = next(iter(
        checks["route_short_name"]["by_subject_iri"].items()))
    graph = Graph()
    predicate = URIRef("http://example.org/shortName")
    graph.add((URIRef(route_iri), predicate, Literal(
        evidence["prepared"] + "_wrong", datatype=None)))
    rdf = tmp_path / "wrong_string.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["route", "route_short_name"],
        triples=[shared.Triple(
            shared.var("route"), shared.iri(str(predicate)),
            shared.var("route_short_name"))],
    )
    result = execute_query_ir(
        rdf, ir, {"route": {route_iri: ("route-key",)}},
        source_value_checks={"route_short_name": checks["route_short_name"]},
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"][0][1][0] == "__mismatched_prepared_value__"


def test_language_tagged_literals_are_not_accepted_as_plain_strings():
    from kgc_eval.cq_sparql_executor import _literal_datatype_matches
    assert _literal_datatype_matches(
        {"kind": "literal", "value": "1", "datatype": None, "language": None},
        str(XSD.string), comparison="lexical")
    assert not _literal_datatype_matches(
        {"kind": "literal", "value": "1", "datatype": None, "language": "en"},
        str(XSD.string), comparison="lexical")
    assert not _literal_datatype_matches(
        {"kind": "literal", "value": "1", "datatype": str(XSD.integer),
         "language": None},
        str(XSD.string), comparison="lexical")


@pytest.mark.integration
def test_candidate_rdf_wrong_categorical_iri_remains_mismatch(tmp_path):
    q, gold, records, _, plan = _build()
    checks, _ = frequency.source_value_checks(q, plan, records)
    route_iri, original = next(iter(
        checks["route_type"]["by_subject_iri"].items()))
    graph = Graph()
    p = URIRef("http://example.org/type")
    subject = URIRef(route_iri)
    graph.add((subject, p, URIRef("http://example.org/incorrect")))
    rdf = tmp_path / "wrong.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["route", "route_type"],
        triples=[shared.Triple(
            shared.var("route"), shared.iri(str(p)),
            shared.var("route_type"))],
    )
    result = execute_query_ir(
        rdf, ir, {"route": {route_iri: ("route-key",)}},
        source_value_checks={"route_type": checks["route_type"]},
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"][0][1][0] == "__mismatched_prepared_value__"


@pytest.mark.integration
def test_candidate_correct_categorical_iri_reconstructs_source_code(tmp_path):
    q, gold, records, _, plan = _build()
    checks, _ = frequency.source_value_checks(q, plan, records)
    route_iri, evidence = next(iter(
        checks["route_type"]["by_subject_iri"].items()))
    graph = Graph()
    p = URIRef("http://example.org/type")
    graph.add((URIRef(route_iri), p, URIRef(evidence["prepared"])))
    rdf = tmp_path / "right.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["route", "route_type"],
        triples=[shared.Triple(
            shared.var("route"), shared.iri(str(p)),
            shared.var("route_type"))],
    )
    result = execute_query_ir(
        rdf, ir, {"route": {route_iri: ("route-key",)}},
        source_value_checks={"route_type": checks["route_type"]},
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"] == [(("route-key",), Decimal(1))]


def test_q17_bag_comparison_does_not_hide_duplicate_frequency_windows():
    q, gold, records, _, plan = _build()
    repeated = gold + [gold[0]]
    assert shared.compare_rows(
        repeated, gold, distinct=False)["status"] == "mismatch"
    assert shared.compare_rows(
        repeated, gold, distinct=True)["status"] == "exact_match"


def test_q17_unified_rejects_indexed_executor(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q17", engine="provenance", annotations=frequency.ANNOTATIONS,
            output=tmp_path)


@pytest.mark.integration
def test_q17_full_materialized_reference(tmp_path):
    result = frequency.run(out_dir=tmp_path, timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == result["candidate_count"] == 116
    assert result["missing_count"] == result["extra_count"] == 0
