from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from kgc_eval import cq_provenance as generic
from rdflib import Graph, URIRef

CASE = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact"
ANNOTATIONS = CASE / "gtfs_cq_annotations_v0_2.yaml"


def q1(tmp_path, mapping=None, prefixes=None, graph=None):
    return generic.run(
        ANNOTATIONS,
        "Q01",
        mapping or CASE / "reference_mapping.csv",
        CASE / "InputData",
        graph or CASE / "reference_build/materialized.ttl",
        prefixes or CASE / "Ontologies/ontology_complete.ttl",
        tmp_path,
        manifest=CASE / "source_preparation.json",
    )


def q7(tmp_path, route="4__1___", graph=None, mapping=None):
    return generic.run(
        ANNOTATIONS,
        "Q07",
        mapping or CASE / "reference_mapping.csv",
        CASE / "InputData",
        graph or CASE / "reference_build/materialized.ttl",
        CASE / "Ontologies/ontology_complete.ttl",
        tmp_path,
        parameters={"route_id": route},
        manifest=CASE / "source_preparation.json",
    )


@pytest.mark.integration
def test_generic_q07_multisource_and_enum_filter(tmp_path):
    report = q7(tmp_path)
    assert report["status"] == "exact_match", report
    assert report["source_answer_count"] == report["candidate_answer_count"] == 1
    assert report["missing_count"] == report["extra_count"] == 0
    plan = json.loads((tmp_path / "02_provenance_graph.json").read_text())
    assert len(plan["source_joins"]) == 2
    assert len(plan["edges"]) >= 3
    assert plan["source_lineage"]["stops_stop.csv"]["source"] == "stops.csv"
    assert plan["literal_conditions"][0]["object"] == (
        "http://transport.linkeddata.es/kos/wheelchair-accesible/accesible"
    )
    stop_node = plan["roles"]["stop"]
    assert set(plan["required_types"][stop_node]) == {
        "http://vocab.gtfs.org/terms#Stop",
        "http://vocab.gtfs.org/terms#Location",
    }
    assert "?stop" in (tmp_path / "03_generated_query.rq").read_text()
    assert "terms#Station>" not in (tmp_path / "03_generated_query.rq").read_text()
    assert (
        "terms#StationEntrance>" not in (tmp_path / "03_generated_query.rq").read_text()
    )


@pytest.mark.integration
def test_generic_q07_empty_route(tmp_path):
    report = q7(tmp_path, route="nonexistent_route")
    assert report["status"] == "exact_match", report
    assert report["source_answer_count"] == report["candidate_answer_count"] == 0


@pytest.mark.integration
def test_generic_q07_all_routes(tmp_path):
    """Run 13 route parameters using one cached RDF graph."""
    with (CASE / "InputData/trips.csv").open(newline="", encoding="utf-8-sig") as f:
        routes = sorted({row["route_id"] for row in csv.DictReader(f)})
    assert len(routes) == 13
    failures = {}
    for route in routes:
        report = q7(tmp_path / route, route=route)
        if report["status"] != "exact_match":
            failures[route] = report
    assert not failures, failures


@pytest.mark.integration
def test_generic_query_detects_missing_graph_link(tmp_path):
    graph = Graph().parse(CASE / "reference_build/materialized.ttl", format="turtle")
    edge = URIRef("http://vocab.gtfs.org/terms#shapePoint")
    graph.remove(next(graph.triples((None, edge, None))))
    target = tmp_path / "missing.ttl"
    # N-Triples is valid Turtle and avoids rounding coordinates on serialization.
    graph.serialize(destination=target, format="nt", encoding="utf-8")
    report = q1(tmp_path / "run", graph=target)
    assert report["status"] == "mismatch", report
    assert report["missing_count"] == 1
    assert report["extra_count"] == 0


@pytest.mark.integration
def test_generic_query_rejects_missing_mapping_relation(tmp_path):
    original = CASE / "reference_mapping.csv"
    with original.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fieldnames, rows = reader.fieldnames, list(reader)
    rows = [row for row in rows if row["Ontology Property"] != "gtfs:shapePoint"]
    altered = tmp_path / "missing.csv"
    with altered.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    report = q1(tmp_path / "run", mapping=altered)
    assert report["status"] == "unsupported", report


@pytest.mark.integration
def test_generic_query_ambiguous_role_mapping_fails_closed(tmp_path):
    original = CASE / "reference_mapping.csv"
    with original.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fieldnames, rows = reader.fieldnames, list(reader)
    extra = dict(
        next(row for row in rows if row["Ontology Property"] == "gtfs:pointSequence")
    )
    extra["Entity Class"] = "gtfs:ShapePoint"
    extra["Ontology Property"] = "gtfs:pointSequence"
    extra["Data Reference"] = "shapes.csv shape_pt_sequence"
    extra["Subject Generation"] = (
        "http://example.org/extra/{shape_id}_{shape_pt_sequence}"
    )
    # Both direct templates must compete for the original composite key.
    rows.append(extra)
    rows.append(
        dict(
            extra,
            **{
                "Subject Generation": "http://example.org/other/{shape_id}_{shape_pt_sequence}"
            },
        )
    )
    altered = tmp_path / "ambiguous.csv"
    with altered.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    report = q1(tmp_path / "run", mapping=altered)
    assert report["status"] == "ambiguous", report


@pytest.mark.integration
def test_query_ir_does_not_contain_reference_sparql(tmp_path):
    assert q1(tmp_path / "q1")["status"] == "exact_match"
    q7(tmp_path / "q7")
    for folder in (tmp_path / "q1", tmp_path / "q7"):
        ir = json.loads((folder / "02b_query_ir.json").read_text())
        assert ir["triples"]
        assert any(triple["mapping_line"] for triple in ir["triples"])
        assert "reference_sparql" not in (folder / "03_generated_query.rq").read_text()


def test_snapshot_equivalent_source_column_join_is_a_provenance_witness():
    """Only actual mapped edges can be selected; equivalence is snapshot-local."""
    import copy

    req = {
        "tables": {"a": {"file": "organizations.csv"}, "b": {"file": "addresses.csv"}},
        "joins": [
            {
                "left": ("organizations.csv", "address_fk"),
                "right": ("addresses.csv", "address_id"),
                "aliases": ("a", "b"),
            }
        ],
        "roles": {
            "org": {"source": "a", "identity_columns": ["organization_id"]},
            "address": {"source": "b", "identity_columns": ["address_id"]},
        },
        "select": ["org", "address"],
    }
    condition = {
        "child_source": "organizations.csv",
        "child": "organization_id",
        "parent_source": "addresses.csv",
        "parent": "address_id",
        "physical_child_source": "organizations.csv",
        "physical_parent_source": "addresses.csv",
    }
    graph = {
        "nodes": {
            "org": {"source": "organizations.csv"},
            "address": {"source": "addresses.csv"},
        },
        "edges": [
            {
                "from": "org",
                "to": "address",
                "mapping_line": 4,
                "predicate": "https://example.org/address",
                "conditions": [condition],
            }
        ],
    }
    records = {
        "a": [
            {"organization_id": "1", "address_fk": "1"},
            {"organization_id": "2", "address_fk": "2"},
        ]
    }
    original = copy.deepcopy(graph)
    roles = {"org": "org", "address": "address"}
    generic.add_snapshot_equivalent_join_witnesses(req, graph, records)
    selected, _ = generic.select_edges(req, graph, roles, {})
    assert selected[0]["conditions"] == original["edges"][0]["conditions"]
    proof = selected[0]["snapshot_equivalent_join_witnesses"][0]
    assert proof["checked_rows"] == 2 and proof["annotated_column"] == "address_fk"
    assert proof["mapped_column"] == "organization_id"
    for bad in (
        [],
        [{"organization_id": "1", "address_fk": "different"}],
        [{"organization_id": "", "address_fk": ""}],
        [{"organization_id": "1"}],
    ):
        candidate = copy.deepcopy(original)
        generic.add_snapshot_equivalent_join_witnesses(req, candidate, {"a": bad})
        with pytest.raises(generic.MatchingFailure, match="No mapping-edge witness"):
            generic.select_edges(req, candidate, roles, {})
    # A source-side equivalence is not a fabricated graph edge.
    candidate = {**original, "edges": []}
    generic.add_snapshot_equivalent_join_witnesses(req, candidate, records)
    with pytest.raises(generic.MatchingFailure, match="No mapping-edge witness"):
        generic.select_edges(req, candidate, roles, {})
