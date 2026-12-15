import pytest
from kgc_eval import cq_shared as ir


def test_shared_conditional_nodes_render_independent_of_domain_vocabulary():
    date = ir.literal("2017-12-08", "http://www.w3.org/2001/XMLSchema#date")
    trip = ir.var("trip")
    schedule = ir.var("schedule")
    relation = ir.iri("http://example.org/hasPlan")
    pattern = ir.GraphPattern(
        triples=(
            ir.Triple(schedule, relation, ir.var("plan"), mapping_line=23),
            ir.Triple(
                ir.var("plan"),
                ir.iri("http://example.org/onDate"),
                date,
                mapping_line=24,
            ),
        )
    )
    rule = ir.GraphPattern(
        triples=(ir.Triple(schedule, relation, ir.var("rule")),),
        comparisons=(
            ir.Comparison(ir.var("start"), "<=", date),
            ir.Comparison(ir.var("end"), ">=", date),
        ),
    )
    plan = ir.QueryIR(
        select=["trip"],
        distinct=True,
        triples=[ir.Triple(trip, ir.rdf_type(), ir.iri("http://example.org/Journey"))],
        bindings=[ir.AliasBinding("trip", "schedule")],
        condition=ir.AnyOf(
            (
                ir.Exists(pattern),
                ir.AllOf((ir.Exists(pattern, negate=True), ir.Exists(rule))),
            )
        ),
    )
    query = ir.render_query(plan)
    assert "SELECT DISTINCT ?trip" in query
    assert "BIND(?trip AS ?schedule)" in query
    assert "EXISTS {" in query and "NOT EXISTS {" in query
    assert " || " in query and " && " in query
    assert query.index("BIND(") < query.index("FILTER(")
    assert '"2017-12-08"^^<http://www.w3.org/2001/XMLSchema#date>' in query
    assert "FILTER(?start <= " in query
    assert "FILTER(?end >= " in query
    report = ir.to_report(plan)
    assert (
        report["condition"]["clauses"][0]["pattern"]["triples"][0]["mapping_line"] == 23
    )
    assert report["bindings"][0] == {"source": "trip", "target": "schedule"}


def test_conditional_renderer_rejects_unsafe_expressions():
    good = ir.Triple(
        ir.var("subject"), ir.rdf_type(), ir.iri("http://example.org/Entity")
    )
    plan = ir.QueryIR(select=["subject"], triples=[good])
    with pytest.raises(ir.QueryPlanError, match="Empty conditional"):
        ir.render_query(
            ir.QueryIR(select=["subject"], triples=[good], condition=ir.AnyOf(()))
        )
    with pytest.raises(ir.QueryPlanError, match="comparison operator"):
        ir.render_query(
            ir.QueryIR(
                select=["subject"],
                triples=[good],
                condition=ir.Exists(
                    ir.GraphPattern(
                        triples=(good,),
                        comparisons=(
                            ir.Comparison(ir.var("x"), "INJECTION", ir.var("y")),
                        ),
                    )
                ),
            )
        )
    with pytest.raises(ir.QueryPlanError, match="An alias cannot"):
        ir.render_query(
            ir.QueryIR(
                select=["subject"],
                triples=[good],
                bindings=[ir.AliasBinding("subject", "subject")],
            )
        )
    with pytest.raises(ir.QueryPlanError, match="Unsafe RDF IRI"):
        ir.literal("value", "http://example.org/bad>")
    with pytest.raises(ir.QueryPlanError, match="Invalid subject"):
        ir.render_query(
            ir.QueryIR(
                select=["subject"],
                triples=[good],
                condition=ir.Exists(
                    ir.GraphPattern(
                        triples=(
                            ir.Triple(
                                ir.literal("not-iri"),
                                ir.iri("http://example.org/p"),
                                ir.var("o"),
                            ),
                        )
                    )
                ),
            )
        )
    # The legacy renderer still accepts a plain conjunctive plan.
    assert "SELECT ?subject" in ir.render_query(plan)


def test_indexed_conjunctive_executor_rejects_conditional_without_loading_graph(
    tmp_path,
):
    graph_file = tmp_path / "not_even_created.ttl"
    good = ir.Triple(
        ir.var("subject"), ir.rdf_type(), ir.iri("http://example.org/Entity")
    )
    with pytest.raises(ir.QueryPlanError, match="Conditional queries"):
        ir.execute_indexed_ir(
            graph_file,
            ir.QueryIR(
                select=["subject"],
                triples=[good],
                condition=ir.Exists(ir.GraphPattern(triples=(good,))),
            ),
            {},
        )
    with pytest.raises(ir.QueryPlanError, match="Conditional queries"):
        ir.execute_indexed_ir(
            graph_file,
            ir.QueryIR(
                select=["subject"],
                triples=[good],
                bindings=[ir.AliasBinding("subject", "alias")],
            ),
            {},
        )
