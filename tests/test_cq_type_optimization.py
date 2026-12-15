"""RDF type join optimization: semantic equivalence and safe non-rewriting.

Run these tests without the GTFS materialization. The optimization operates
on shared QueryIR, not on ontology-specific query strings.
"""
from __future__ import annotations
import pytest

from dataclasses import replace

from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from kgc_eval import cq_shared as shared
from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_provenance as provenance
from kgc_eval.cq_sparql_executor import execute_query_ir


@pytest.mark.integration
def test_bound_type_exists_rewrite_keeps_bag_results(tmp_path):
    ex = "http://example.org/"
    person = URIRef(ex + "Person")
    trip_type = URIRef(ex + "Trip")
    relation = URIRef(ex + "journey")
    graph = Graph()
    for name in ("A", "B"):
        node = URIRef(ex + name)
        graph.add((node, RDF.type, person))
    for name, owner, valid_type in (
        ("t1", "A", True), ("t2", "A", True),
        ("t3", "B", False),
    ):
        node = URIRef(ex + name)
        graph.add((node, relation, URIRef(ex + owner)))
        if valid_type:
            graph.add((node, RDF.type, trip_type))
    rdf = tmp_path / "small.ttl"
    graph.serialize(destination=rdf, format="turtle")
    base = shared.QueryIR(
        select=["person", "trip"], distinct=False,
        triples=[
            shared.Triple(shared.var("person"), shared.rdf_type(),
                          shared.iri(str(person))),
            shared.Triple(shared.var("trip"), shared.rdf_type(),
                          shared.iri(str(trip_type))),
            shared.Triple(shared.var("trip"), shared.iri(str(relation)),
                          shared.var("person")),
        ],
    )
    lookups = {
        "person": {
            ex + name: (name,) for name in ("A", "B")
        },
        "trip": {
            ex + name: (name,) for name in ("t1", "t2", "t3")
        },
    }
    before = execute_query_ir(rdf, base, lookups, timeout_seconds=20)
    optimized = replace(base, triples=list(base.triples),
                        where_conditions=list(base.where_conditions))
    rewritten = shared.optimize_bound_type_constraints(optimized)
    assert rewritten == 2
    query = shared.render_query(optimized)
    assert query.count("FILTER(EXISTS") == 2
    assert "?trip <http://example.org/journey> ?person" in query
    after = execute_query_ir(rdf, optimized, lookups, timeout_seconds=20)
    assert before["status"] == after["status"] == "ok"
    assert shared.compare_rows(
        before["rows"], after["rows"], distinct=False)["status"] == "exact_match"
    assert len(after["rows"]) == 2


@pytest.mark.integration
def test_optimization_never_removes_type_only_binding():
    ir = shared.QueryIR(
        select=["resource"],
        triples=[
            shared.Triple(
                shared.var("resource"), shared.rdf_type(),
                shared.iri("http://example.org/Entity")),
        ],
    )
    assert shared.optimize_bound_type_constraints(ir) == 0
    assert not ir.where_conditions
    assert " a <http://example.org/Entity>" in shared.render_query(ir)


@pytest.mark.integration
def test_optimization_retains_isolated_type_variable():
    ir = shared.QueryIR(
        select=["bound", "isolated"],
        triples=[
            shared.Triple(
                shared.var("bound"), shared.rdf_type(),
                shared.iri("http://example.org/Bound")),
            shared.Triple(
                shared.var("isolated"), shared.rdf_type(),
                shared.iri("http://example.org/Isolated")),
            shared.Triple(
                shared.var("bound"), shared.iri("http://example.org/key"),
                shared.literal("x")),
        ],
    )
    assert shared.optimize_bound_type_constraints(ir) == 1
    assert any(t.subject.value == "isolated" for t in ir.triples)
    assert " ?isolated a <http://example.org/Isolated>" in shared.render_query(ir)


@pytest.mark.integration
def test_q08_all_type_patterns_rewritten_without_changing_projection():
    q = multihop.get_annotation()
    mappings = shared.mapping_rows(multihop.MAPPING)
    plan = provenance.resolve(
        q, mappings, shared.rdf_prefixes(multihop.PREFIXES),
        provenance.load_lineage(multihop.MANIFEST), {},
        source_manifest=multihop.MANIFEST,
    )
    ir = provenance.build_query_ir(q, plan)
    original_projection = list(ir.select)
    original_distinct = ir.distinct
    original_edges = [
        t for t in ir.triples if t.predicate.kind != "rdf_type"
    ]
    count = shared.optimize_bound_type_constraints(ir)
    assert count == 6
    assert not any(t.predicate.kind == "rdf_type" for t in ir.triples)
    assert ir.triples == original_edges
    assert ir.select == original_projection
    assert ir.distinct is original_distinct is False
    assert len(ir.where_conditions) == 6
    query = shared.render_query(ir)
    assert query.count("FILTER(EXISTS") == 6
    assert query.startswith("#") is False
    assert "SELECT DISTINCT" not in query
