"""OPTIONAL-local rdf:type optimization, preserving zero GROUP BY counts.

The optimizer is intentionally opt-in. A bound rdf:type condition must remain
inside its original OPTIONAL, not become an outer mandatory FILTER EXISTS.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
import yaml
from kgc_eval import cq_grouped_count as grouped
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir
from rdflib import Graph, URIRef
from rdflib.namespace import RDF


def _typed_count_fixture(tmp_path):
    ex = "http://example.org/"
    route_type = URIRef(ex + "Route")
    trip_type = URIRef(ex + "Trip")
    stop_type = URIRef(ex + "Stop")
    stop_location_type = URIRef(ex + "Location")
    route_p = URIRef(ex + "route")
    stop_p = URIRef(ex + "stop")
    accessible_p = URIRef(ex + "wheelchairAccessible")
    yes = URIRef(ex + "yes")
    r1, r2, r3 = (URIRef(ex + n) for n in ("r1", "r2", "r3"))
    t1, t2 = URIRef(ex + "t1"), URIRef(ex + "t2")
    s1, s2 = URIRef(ex + "s1"), URIRef(ex + "s2")
    graph = Graph()
    for route in (r1, r2, r3):
        graph.add((route, RDF.type, route_type))
    for trip in (t1, t2):
        graph.add((trip, RDF.type, trip_type))
        graph.add((trip, route_p, r1))
        graph.add((trip, stop_p, s1))
        graph.add((trip, stop_p, s2))
    graph.add((s1, RDF.type, stop_type))
    graph.add((s1, RDF.type, stop_location_type))
    graph.add((s1, accessible_p, yes))
    graph.add((s2, RDF.type, stop_type))
    graph.add((s2, accessible_p, yes))
    filename = tmp_path / "rdf.ttl"
    graph.serialize(destination=filename, format="turtle")
    t = shared.Triple
    optional = shared.GraphPattern(
        triples=(
            t(
                shared.var("stop"),
                shared.rdf_type(),
                shared.iri(str(stop_location_type)),
            ),
            t(shared.var("stop"), shared.rdf_type(), shared.iri(str(stop_type))),
            t(shared.var("trip"), shared.rdf_type(), shared.iri(str(trip_type))),
            t(shared.var("trip"), shared.iri(str(route_p)), shared.var("route")),
            t(shared.var("trip"), shared.iri(str(stop_p)), shared.var("stop")),
            t(shared.var("stop"), shared.iri(str(accessible_p)), shared.iri(str(yes))),
        )
    )
    ir = shared.QueryIR(
        select=["route", "count"],
        triples=[
            t(shared.var("route"), shared.rdf_type(), shared.iri(str(route_type)))
        ],
        optional_patterns=[optional],
        grouped_count=shared.GroupedCount(
            group_by=("route",), operand="stop", output="count", distinct=True
        ),
    )
    lookups = {
        "route": {
            str(uri): (name,) for uri, name in ((r1, "r1"), (r2, "r2"), (r3, "r3"))
        }
    }
    return filename, ir, lookups


@pytest.mark.integration
def test_optional_local_type_filter_is_bag_equivalent(tmp_path):
    graph, ir, lookups = _typed_count_fixture(tmp_path)
    original = execute_query_ir(graph, ir, lookups, timeout_seconds=20)
    assert original["status"] == "ok", original
    baseline = shared.compare_rows(
        [(("r1",), Decimal(1)), (("r2",), Decimal(0)), (("r3",), Decimal(0))],
        original["rows"],
        distinct=True,
    )
    assert baseline["status"] == "exact_match", baseline

    rewritten = replace(
        ir, triples=list(ir.triples), optional_patterns=list(ir.optional_patterns)
    )
    count = shared.optimize_optional_bound_type_constraints(rewritten)
    assert count == 3
    assert len(rewritten.triples) == len(ir.triples)
    assert len(rewritten.optional_patterns[0].where_conditions) == 3
    query = shared.render_query(rewritten)
    assert query.count("FILTER(EXISTS") == 3
    assert query.index("  OPTIONAL {") < query.index("FILTER(EXISTS")
    assert query.index("FILTER(EXISTS") < query.index("\n  }")
    assert "?route a <http://example.org/Route>" in query
    result = execute_query_ir(graph, rewritten, lookups, timeout_seconds=20)
    assert result["status"] == "ok", result
    assert (
        shared.compare_rows(original["rows"], result["rows"], distinct=True)["status"]
        == "exact_match"
    )
    assert len(result["rows"]) == 3


def test_optimizer_does_not_rewrite_type_only_optional():
    pattern = shared.GraphPattern(
        triples=(
            shared.Triple(
                shared.var("stop"),
                shared.rdf_type(),
                shared.iri("http://example.org/Stop"),
            ),
        )
    )
    ir = shared.QueryIR(
        select=["route"],
        triples=[
            shared.Triple(
                shared.var("route"),
                shared.rdf_type(),
                shared.iri("http://example.org/Route"),
            )
        ],
        optional_patterns=[pattern],
    )
    assert shared.optimize_optional_bound_type_constraints(ir) == 0
    assert ir.optional_patterns == [pattern]


def test_reviewed_q12_uses_guarded_types_inside_optional():
    annotations = yaml.safe_load(grouped.ANNOTATIONS.read_text(encoding="utf-8"))
    q = next(q for q in annotations["questions"] if q["id"] == "Q12")
    _, ir, info = grouped.build_plan(
        q, grouped.MAPPING, grouped.PREFIXES, grouped.MANIFEST
    )
    assert info["rewritten_type_constraints"] >= 3
    assert info["type_optimization_scope"] == "optional_pattern_correlated_EXISTS"
    assert ir.grouped_count is not None
    assert ir.triples
    assert len(ir.optional_patterns) == 1
    assert len(ir.optional_patterns[0].where_conditions) >= 3
    query = shared.render_query(ir)
    assert "GROUP BY ?route" in query
    assert "COUNT(DISTINCT ?stop)" in query
    assert query.count("FILTER(EXISTS") >= 3
