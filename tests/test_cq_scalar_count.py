"""Shared Q06 scalar COUNT and complete GTFS inventory regressions."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from kgc_eval import cq_scalar_count as count
from kgc_eval import cq_pipeline
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir


def test_q06_source_oracle_is_independent_of_candidate_mapping():
    q = count.load_question(count.DEFAULT_ANNOTATIONS)
    gold, evidence = count.source_oracle(q, count.DEFAULT_SOURCE_ROOT, "CRTM")
    assert gold == [(13,)]
    assert evidence["source_identifiers"]
    assert len(evidence["source_identifiers"]) == 13
    empty, evidence = count.source_oracle(
        q, count.DEFAULT_SOURCE_ROOT, "__absent_agency__")
    assert empty == [(0,)] and evidence["source_identifiers"] == []


def test_q06_provenance_finds_foreign_key_not_gtfs_vocabulary():
    q = count.load_question(count.DEFAULT_ANNOTATIONS)
    plan = count.build_plan(
        q, count.DEFAULT_MAPPING, count.DEFAULT_PREFIXES, "CRTM")
    assert plan["identity"]["source_key"] == "route_id"
    assert plan["filter"]["source_column"] == "agency_id"
    assert plan["filter"]["value"]["kind"] == "iri"
    assert plan["filter"]["value"]["term"] == "http://example.org/agency/CRTM"
    query = shared.render_query(count.build_query_ir(plan))
    assert "COUNT(DISTINCT ?route)" in query
    assert "<http://example.org/agency/CRTM>" in query


@pytest.mark.integration
def test_q06_toy_rdf_count_and_zero_result(tmp_path):
    q = count.load_question(count.DEFAULT_ANNOTATIONS)
    plan = count.build_plan(q, count.DEFAULT_MAPPING, count.DEFAULT_PREFIXES, "CRTM")
    graph = Graph()
    cls = URIRef(plan["identity"]["class"])
    predicate = URIRef(plan["filter"]["predicate"])
    target = URIRef(plan["filter"]["value"]["term"])
    for i in range(3):
        subject = URIRef(f"http://example.org/route/r{i}")
        graph.add((subject, RDF.type, cls))
        graph.add((subject, predicate, target if i < 2 else
                   URIRef("http://example.org/agency/other")))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    result = execute_query_ir(
        rdf, count.build_query_ir(plan), {}, timeout_seconds=20)
    assert result["status"] == "ok", result
    assert result["rows"] == [(Decimal(2),)]
    absent = count.build_plan(
        q, count.DEFAULT_MAPPING, count.DEFAULT_PREFIXES, "absent")
    zero = execute_query_ir(
        rdf, count.build_query_ir(absent), {}, timeout_seconds=20)
    assert zero["status"] == "ok", zero
    assert zero["rows"] == [(Decimal(0),)]


def test_q06_direct_literal_filter_is_supported(tmp_path):
    q = count.load_question(count.DEFAULT_ANNOTATIONS)
    with count.DEFAULT_MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames)
        rows = list(reader)
    link = next(r for r in rows if r["Data Reference"] == "routes.csv agency_id")
    link["Join"] = ""
    link["Related Entity Class"] = ""
    link["Ontology Property"] = "gtfs:agencyCode"
    link["Datatype"] = "xsd:string"
    table = tmp_path / "literal.csv"
    with table.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    plan = count.build_plan(q, table, count.DEFAULT_PREFIXES, "CRTM")
    assert plan["filter"]["value"]["kind"] == "literal"
    sparql = shared.render_query(count.build_query_ir(plan))
    assert '"CRTM"^^<http://www.w3.org/2001/XMLSchema#string>' in sparql


def test_q06_missing_mapping_fails_as_unsupported(tmp_path):
    q = count.load_question(count.DEFAULT_ANNOTATIONS)
    with count.DEFAULT_MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames)
        rows = [r for r in reader
                if r["Data Reference"] != "routes.csv agency_id"]
    table = tmp_path / "incomplete.csv"
    with table.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(count.UnsupportedScalarCount,
                       match="Missing or ambiguous"):
        count.build_plan(q, table, count.DEFAULT_PREFIXES, "CRTM")




@pytest.mark.integration
def test_unified_q06_rejects_missing_runtime_parameter(tmp_path):
    with pytest.raises(ValueError, match="agency_id"):
        cq_pipeline.run(
            cq_id="Q06", engine="provenance",
            annotations=count.DEFAULT_ANNOTATIONS,
            execution_backend="sparql", output=tmp_path)


@pytest.mark.integration
@pytest.mark.parametrize("agency_id,expected", [
    ("CRTM", 13), ("__absent_agency__", 0),
])
def test_q06_materialized_reference(tmp_path, agency_id, expected):
    report = count.run(
        parameters={"agency_id": agency_id},
        out_dir=tmp_path / agency_id, timeout=90)
    assert report["status"] == "exact_match", report
    assert report["source_count"] == expected
    assert report["candidate_count"] == expected
