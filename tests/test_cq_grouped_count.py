"""Grouped count QueryIR, source oracle and source-provenance controls."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest
from rdflib import Graph, URIRef

from kgc_eval import cq_grouped_count as grouped
from kgc_eval import cq_shared as shared
from kgc_eval import cq_pipeline
from kgc_eval.cq_sparql_executor import execute_query_ir


def test_q12_independent_group_counts_and_unused_left_join():
    q = grouped.question()
    rows, evidence = grouped.source_oracle(q, grouped.SOURCE)
    assert len(rows) == 13
    assert {value for _, value in rows} == {Decimal(0), Decimal(1)}
    assert evidence["group_count"] == 13
    assert evidence["original_source_only"] is True
    assert evidence["zero_member_groups_included"] is True
    assert evidence["zero_member_group_count"] == 7
    assert len(evidence["dropped_unused_left_joins"]) == 1
    assert set(evidence["groups"]) == {"4__1___", "4__2___", "4__3___", "4__6___", "4__10___", "4__R___"}
    assert {route[0] for route, n in rows if n > 0} == set(evidence["groups"])


def test_q12_query_ir_uses_generic_provenance_and_grouped_aggregate():
    q = grouped.question()
    plan, ir, info = grouped.build_plan(
        q, grouped.MAPPING, grouped.PREFIXES, grouped.MANIFEST)
    assert plan["status"] == "supported_provenance_graph_fragment"
    assert len(plan["source_joins"]) == 2
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    assert ir.select == ["route", "accessible_stop_count"]
    assert ir.grouped_count == shared.GroupedCount(
        group_by=("route",), operand="stop", output="accessible_stop_count",
        distinct=True)
    assert info["rewritten_type_constraints"] >= 2
    assert ir.distinct is False
    query = shared.render_query(ir)
    assert "COUNT(DISTINCT ?stop)" in query
    assert "GROUP BY ?route" in query
    assert "SELECT ?route (COUNT(DISTINCT ?stop) AS ?accessible_stop_count)" in query
    assert "wheelchairAccessible" in query
    assert "http://transport.linkeddata.es/kos/wheelchair-accesible/accesible" in query


@pytest.mark.integration
def test_grouped_count_toy_rdf_duplicate_visits_count_once(tmp_path):
    graph = Graph()
    ex = "http://example.org/"
    pred = URIRef(ex + "servedBy")
    r1, r2 = URIRef(ex + "r1"), URIRef(ex + "r2")
    stops = (URIRef(ex + "stop1"), URIRef(ex + "stop2"))
    trips = (URIRef(ex + "trip1"), URIRef(ex + "trip2"))
    link_trip = URIRef(ex + "tripStop")
    for route, trip in ((r1, trips[0]), (r1, trips[1])):
        graph.add((trip, pred, route))
        graph.add((trip, link_trip, stops[0]))
        graph.add((trip, link_trip, stops[1]))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["route", "n"],
        triples=[
            shared.Triple(shared.var("trip"), shared.iri(str(pred)),
                          shared.var("route")),
            shared.Triple(shared.var("trip"), shared.iri(str(link_trip)),
                          shared.var("stop")),
        ],
        grouped_count=shared.GroupedCount(
            group_by=("route",), operand="stop", output="n", distinct=True),
    )
    response = execute_query_ir(
        rdf, ir, {"route": {str(r1): ("r1",), str(r2): ("r2",)}},
        timeout_seconds=20,
    )
    assert response["status"] == "ok", response
    assert response["rows"] == [(("r1",), Decimal(2))]


def test_grouped_count_rejects_group_with_no_mandatory_binding():
    ir = shared.QueryIR(
        select=["route", "n"],
        triples=[shared.Triple(
            shared.var("stop"), shared.iri("http://example.org/id"),
            shared.var("x"))],
        grouped_count=shared.GroupedCount(
            group_by=("route",), operand="stop", output="n"),
    )
    with pytest.raises(shared.QueryPlanError, match="mandatory graph-pattern"):
        shared.render_query(ir)


def test_q12_source_aggregation_resists_duplicate_stop_visits(tmp_path):
    import shutil
    root = tmp_path / "sources"
    root.mkdir()
    q = grouped.question()
    for spec in q["source"]["tables"].values():
        shutil.copyfile(grouped.SOURCE / spec["file"], root / spec["file"])
    baseline, _ = grouped.source_oracle(q, root)
    with (root / "stop_times.csv").open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields, records = list(reader.fieldnames), list(reader)
    with (root / "stop_times.csv").open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writerow(records[0])
    mutated, _ = grouped.source_oracle(q, root)
    assert mutated == baseline


def test_q12_unified_rejects_non_sparql_backend(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q12", engine="provenance",
            annotations=grouped.ANNOTATIONS, output=tmp_path)


@pytest.mark.integration
def test_q12_materialized_reference(tmp_path):
    result = grouped.run(out_dir=tmp_path, timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == result["candidate_count"] == 13
    assert result["missing_count"] == result["extra_count"] == 0
