"""Bounded indexed scalar COUNT(DISTINCT) parity with SPARQL."""
from decimal import Decimal

import pytest
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import XSD

from kgc_eval import cq_shared as shared

NS = Namespace("https://example.org/count/")


@pytest.mark.parametrize("cutoff,expected", [
    ("2021-01-01T00:00:00", 2),
    ("2020-12-01T00:00:00", 0),
])
def test_count_distinct_after_temporal_and_lexical_filters(tmp_path, cutoff, expected):
    graph = Graph()
    # Two qualifying results refer to the same entity. An additional
    # qualifying result refers to a different entity. Other results must
    # be removed by one of the two filter kinds before counting.
    for index, (winner, stamp, flag) in enumerate([
        ("w1", "2020-12-01T00:00:00", True),
        ("w1", "2020-12-15T00:00:00", True),
        ("w2", "2020-12-31T23:59:59", True),
        ("w3", "2020-12-10T00:00:00", False),
        ("w4", "2021-01-01T00:00:00", True),
        ("w5", "2020-11-30T23:59:59", True),
    ]):
        result = NS[f"r{index}"]
        graph.add((result, NS.winner, NS[winner]))
        graph.add((result, NS.stamp, Literal(stamp, datatype=XSD.dateTime)))
        graph.add((result, NS.flag, Literal(flag)))
    path = tmp_path / "graph.ttl"
    graph.serialize(destination=path, format="turtle")
    ir = shared.QueryIR(
        select=["total"],
        triples=[
            shared.Triple(shared.var("result"), shared.iri(str(NS.winner)), shared.var("winner")),
            shared.Triple(shared.var("result"), shared.iri(str(NS.stamp)), shared.var("stamp")),
            shared.Triple(shared.var("result"), shared.iri(str(NS.flag)), shared.var("flag")),
        ],
        comparisons=[
            shared.Comparison(shared.var("stamp"), ">=",
                              shared.literal("2020-12-01T00:00:00", str(XSD.dateTime))),
            shared.Comparison(shared.var("stamp"), "<",
                              shared.literal(cutoff, str(XSD.dateTime))),
        ],
        lexical_filters=[shared.LexicalEquality("flag", "true")],
        aggregate=shared.Aggregate("total", "count", "winner", distinct=True),
    )
    actual, details = shared.execute_indexed_ir(path, ir, {})
    # The equal-bound case exercises the empty result sequence.
    assert actual == [(Decimal(expected),)]
    assert details == [{"rdf_bindings": {"total": str(expected)}, "normalized_row": (Decimal(expected),)}]
    assert shared.execute_rows(path, shared.render_query(ir), ["total"], {}) == (actual, details)


def test_count_distinct_does_not_normalize_operand_terms(tmp_path):
    graph = Graph()
    graph.add((NS.r, NS.value, Literal("01", datatype=XSD.string)))
    graph.add((NS.r, NS.value, Literal("1", datatype=XSD.string)))
    path = tmp_path / "graph.ttl"
    graph.serialize(destination=path, format="turtle")
    ir = shared.QueryIR(
        select=["total"],
        triples=[shared.Triple(shared.iri(str(NS.r)), shared.iri(str(NS.value)), shared.var("v"))],
        aggregate=shared.Aggregate("total", "count", "v", distinct=True),
    )
    assert shared.execute_indexed_ir(path, ir, {})[0] == [(Decimal(2),)]
    assert shared.execute_rows(path, shared.render_query(ir), ["total"], {})[0] == [(Decimal(2),)]


@pytest.mark.parametrize("operand,distinct", [("missing", True), ("v", False)])
def test_unsupported_aggregate_rejected_before_execution(tmp_path, operand, distinct):
    ir = shared.QueryIR(
        select=["total"],
        triples=[shared.Triple(shared.iri(str(NS.r)), shared.iri(str(NS.value)), shared.var("v"))],
        aggregate=shared.Aggregate("total", "count", operand, distinct=distinct),
    )
    with pytest.raises(shared.QueryPlanError, match="scalar COUNT"):
        shared.execute_indexed_ir(tmp_path / "unused.ttl", ir, {})
