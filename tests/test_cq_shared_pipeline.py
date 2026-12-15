import pytest
from kgc_eval import cq_pipeline
from kgc_eval import cq_shared as common
from kgc_eval.cq_grouped_count import ANNOTATIONS


def test_shared_renderer_rejects_unsafe_iris_and_variables():
    with pytest.raises(common.QueryPlanError, match="Unsafe"):
        common.iri("http://example.org/bad> . ?x ?y ?z")
    with pytest.raises(common.QueryPlanError, match="Invalid SPARQL variable"):
        common.var("bad-name")
    ir = common.QueryIR(
        select=["item"],
        triples=[
            common.Triple(
                common.var("item"),
                common.rdf_type(),
                common.iri("http://example.org/Item"),
            ),
        ],
        distinct=True,
        lexical_filters=[common.LexicalEquality("label", 'a"b')],
    )
    result = common.render_query(ir)
    assert "SELECT DISTINCT ?item" in result
    assert 'FILTER(STR(?label) = "a\\"b")' in result


def test_graph_cache_invalidates_if_file_is_rewritten(tmp_path):
    """Q07 negative controls change a Turtle graph in place."""
    from rdflib import Graph, URIRef

    source = tmp_path / "changing.ttl"
    graph = Graph()
    a = URIRef("http://example.org/a")
    p = URIRef("http://example.org/p")
    b = URIRef("http://example.org/b")
    graph.add((a, p, b))
    graph.serialize(destination=source, format="turtle")
    assert (a, p, b) in common.load_graph(str(source))
    graph.remove((a, p, b))
    graph.serialize(destination=source, format="turtle")
    assert len(common.load_graph(str(source))) == 0


def test_shared_comparator_distinguishes_bag_and_set():
    gold = [("s",), ("s",)]
    candidate = [("s",)]
    assert (
        common.compare_rows(gold, candidate, distinct=True)["status"] == "exact_match"
    )
    bag = common.compare_rows(gold, candidate, distinct=False)
    assert bag["status"] == "mismatch"
    assert bag["source_count"] == 2
    assert bag["candidate_count"] == 1


def test_shared_comparator_keeps_order_separate():
    gold = [("s", 1), ("s", 2)]
    candidate = list(reversed(gold))
    comparison = common.compare_rows(
        gold, candidate, distinct=False, order_by=[(1, "asc")]
    )
    assert comparison["missing"] == comparison["extra"] == []
    assert not comparison["order_correct"]
    assert comparison["status"] == "mismatch"


def test_parameter_validation_before_execution():
    with pytest.raises(ValueError, match="requires only"):
        cq_pipeline.run(cq_id="Q07", annotations=ANNOTATIONS)
    with pytest.raises(ValueError, match="takes no parameters"):
        cq_pipeline.run(
            cq_id="Q01", annotations=ANNOTATIONS, parameters={"route_id": "x"}
        )
