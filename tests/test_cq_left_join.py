"""Q04 source LEFT JOIN, nullable identity, mapping provenance and controls."""
from __future__ import annotations

import csv

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from kgc_eval import cq_left_join as left
from kgc_eval import cq_pipeline
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir


def test_q04_original_csv_oracle():
    rows, evidence = left.source_oracle(left.annotation(), left.SOURCE)
    assert len(rows) == 13
    assert evidence["null_optional_rows"] == 0
    assert evidence["unmatched_optional_source_ids"] == []
    assert {r[0] for r in rows} == {("CRTM",)}


def test_q04_plan_and_optional_group():
    plan = left.mapping_plan(left.annotation(), left.MAPPING, left.PREFIXES)
    assert plan["relation"]["direction"] == "optional_to_required"
    assert plan["required"]["key"] == "agency_id"
    assert plan["optional"]["key"] == "route_id"
    tree = left.query_ir(plan)
    assert tree.select == ["agency", "route"]
    assert tree.optional_select == ["route"]
    query = shared.render_query(tree)
    assert query.count("OPTIONAL {") == 1
    assert "?route a " in query
    assert "?route <http://vocab.gtfs.org/terms#agency> ?agency" in query
    assert query.index("OPTIONAL {") < query.index("?route a ")


def toy_fixture(tmp_path):
    q = left.annotation()
    plan = left.mapping_plan(q, left.MAPPING, left.PREFIXES)
    root = tmp_path / "source"
    root.mkdir()
    with (root / "agency.csv").open("w", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=["agency_id"])
        w.writeheader()
        w.writerows([{"agency_id": "A"}, {"agency_id": "B"}])
    with (root / "routes.csv").open("w", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=["route_id", "agency_id"])
        w.writeheader()
        w.writerows([
            {"route_id": "r1", "agency_id": "A"},
            {"route_id": "r2", "agency_id": "A"},
            {"route_id": "orphan", "agency_id": "missing"},
        ])
    graph = Graph()
    agency_class = URIRef(plan["required"]["class"])
    route_class = URIRef(plan["optional"]["class"])
    property_iri = URIRef(plan["relation"]["predicate"])
    agency_iri = lambda key: URIRef(
        plan["required"]["template"].replace("{agency_id}", key))
    route_iri = lambda key: URIRef(
        plan["optional"]["template"].replace("{route_id}", key))
    for key in ("A", "B"):
        graph.add((agency_iri(key), RDF.type, agency_class))
    for key, parent in (("r1", "A"), ("r2", "A"), ("orphan", "missing")):
        graph.add((route_iri(key), RDF.type, route_class))
        graph.add((route_iri(key), property_iri, agency_iri(parent)))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    return root, rdf, plan


@pytest.mark.integration
def test_q04_source_oracle_preserves_unmatched_agencies_and_orphan_routes(tmp_path):
    root, rdf, plan = toy_fixture(tmp_path)
    gold, evidence = left.source_oracle(left.annotation(), root)
    assert set(gold) == {
        (("A",), ("r1",)),
        (("A",), ("r2",)),
        (("B",), None),
    }
    assert evidence["null_optional_rows"] == 1
    assert evidence["unmatched_optional_source_ids"] == ["orphan"]
    lookups = {
        spec["name"]: shared.role_iri_lookup(
            left.read_source(root, spec["source"]),
            spec["template"], [spec["key"]])
        for spec in (plan["required"], plan["optional"])
    }
    response = execute_query_ir(
        rdf, left.query_ir(plan), lookups, timeout_seconds=20)
    assert response["status"] == "ok", response
    assert set(response["rows"]) == set(gold)
    report = left.run(
        source_root=root, graph=rdf,
        out_dir=tmp_path / "reports", timeout=20)
    assert report["status"] == "exact_match", report
    assert report["source_count"] == report["candidate_count"] == 3


def test_missing_candidate_link_is_unsupported(tmp_path):
    with left.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields = list(reader.fieldnames)
        rows = [r for r in reader if not (
            r["Data Reference"] == "routes.csv agency_id" and r["Join"].strip())]
    mapping = tmp_path / "missing_link.csv"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(left.UnsupportedLeftJoin, match="source-key-backed"):
        left.mapping_plan(left.annotation(), mapping, left.PREFIXES)


def test_q04_reversed_source_backed_relationship(tmp_path):
    with left.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = list(reader.fieldnames), list(reader)
    old = next(r for r in rows if (
        r["Data Reference"] == "routes.csv agency_id" and r["Join"].strip()))
    old.update({
        "Data Reference": "agency.csv agency_id",
        "Entity Class": "gtfs:Agency",
        "Related Entity Class": "gtfs:Route",
        "Subject Generation": "http://example.org/agency/{agency_id}",
        "Ontology Property": "gtfs:hasRoute",
        "Join": "agency.csv agency_id = routes.csv agency_id",
    })
    file = tmp_path / "reverse.csv"
    with file.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    plan = left.mapping_plan(left.annotation(), file, left.PREFIXES)
    assert plan["relation"]["direction"] == "required_to_optional"
    query = shared.render_query(left.query_ir(plan))
    assert "?agency <http://vocab.gtfs.org/terms#hasRoute> ?route" in query


def test_q04_rejects_source_join_mismatch(tmp_path):
    with left.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = list(reader.fieldnames), list(reader)
    target = next(r for r in rows if (
        r["Data Reference"] == "routes.csv agency_id" and r["Join"].strip()))
    target["Join"] = "routes.csv agency_id = agency.csv agency_name"
    file = tmp_path / "wrong_join.csv"
    with file.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(left.UnsupportedLeftJoin, match="source-key-backed"):
        left.mapping_plan(left.annotation(), file, left.PREFIXES)


@pytest.mark.integration
def test_q04_rejects_parameter(tmp_path):
    with pytest.raises(ValueError, match="does not accept"):
        cq_pipeline.run(
            cq_id="Q04", annotations=left.ANNOTATIONS, engine="provenance",
            execution_backend="sparql", parameters={"agency_id": "CRTM"},
            output=tmp_path)


@pytest.mark.integration
def test_q04_materialized_reference(tmp_path):
    result = left.run(out_dir=tmp_path, timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == result["candidate_count"] == 13
