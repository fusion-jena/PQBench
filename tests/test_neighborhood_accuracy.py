"""SA4 entity-centered neighborhood regression tests."""

import pytest
from rdflib import BNode, Graph, Literal, Namespace
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.evaluation.neighborhoods import evaluate_neighborhoods

EX = Namespace("https://example.org/")


def ontology():
    graph = Graph()
    for cls in (EX.Place, EX.City):
        graph.add((cls, RDF.type, OWL.Class))
    graph.add((EX.City, RDFS.subClassOf, EX.Place))
    for prop in (EX.knows, EX.relatedTo, EX.label):
        graph.add((prop, RDF.type, RDF.Property))
    graph.add((EX.knows, RDFS.subPropertyOf, EX.relatedTo))
    return graph


def score(pred, gold, **kwargs):
    return evaluate_neighborhoods(pred, gold, ontology(), **kwargs)


def test_identical_graph_perfect_both_modes():
    graph = Graph()
    graph.add((EX.a, RDF.type, EX.City))
    graph.add((EX.a, EX.knows, EX.b))
    graph.add((EX.b, EX.label, Literal("B")))
    result = score(graph, graph)
    assert result["entity_counts"]["matched"] == 2
    assert result["entity_counts"]["union"] == 2
    assert result["modes"]["raw"]["score"] == 1
    assert result["modes"]["hier"]["score"] == 1


def test_macro_entity_weighting_not_assertion_micro():
    pred, gold = Graph(), Graph()
    for i in range(8):
        pred.add((EX.a, EX.label, Literal(str(i))))
        gold.add((EX.a, EX.label, Literal(str(i))))
    pred.add((EX.b, RDF.type, EX.Place))
    gold.add((EX.b, RDF.type, EX.City))
    result = score(pred, gold)
    assert result["modes"]["raw"]["score"] == pytest.approx(.5)
    assert .5 < result["modes"]["hier"]["score"] < 1


def test_incoming_and_outgoing_property_are_in_both_neighborhoods():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.knows, EX.b))
    gold.add((EX.a, EX.relatedTo, EX.b))
    result = score(pred, gold)
    assert result["entity_counts"]["union"] == 2
    assert result["modes"]["raw"]["score"] == 0
    assert result["modes"]["hier"]["score"] > 0
    for entity in result["modes"]["raw"]["per_entity"]:
        assert entity["predicted_assertions"] == entity["reference_assertions"] == 1


def test_unmatched_predicted_and_gold_entities_score_zero():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, RDF.type, EX.City))
    pred.add((EX.extra, RDF.type, EX.City))
    gold.add((EX.a, RDF.type, EX.City))
    gold.add((EX.missing, RDF.type, EX.City))
    result = score(pred, gold)
    assert result["entity_counts"] == {
        "union": 3, "matched": 1, "predicted_only": 1,
        "reference_only": 1, "predicted_total": 2, "reference_total": 2,
    }
    assert result["modes"]["raw"]["score"] == pytest.approx(1 / 3)
    assert sorted(x["f1"] for x in result["modes"]["raw"]["per_entity"]) == [0, 0, 1]


def test_alignment_restores_entity_matching():
    pred, gold = Graph(), Graph()
    pred.add((EX.pred, RDF.type, EX.City))
    gold.add((EX.ref, RDF.type, EX.City))
    assert score(pred, gold)["modes"]["raw"]["score"] == 0
    aligned = score(pred, gold, entity_alignments={str(EX.pred): str(EX.ref)})
    assert aligned["entity_counts"]["matched"] == 1
    assert aligned["modes"]["raw"]["score"] == 1


def test_uri_object_without_subject_counts_as_neighborhood_center():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.knows, EX.b))
    gold.add((EX.a, EX.knows, EX.b))
    result = score(pred, gold)
    assert result["entity_counts"]["union"] == 2
    assert result["modes"]["raw"]["score"] == 1


def test_literal_and_type_objects_are_not_entities():
    graph = Graph()
    graph.add((EX.a, RDF.type, EX.City))
    graph.add((EX.a, EX.label, Literal("City")))
    assert score(graph, graph)["entity_counts"]["union"] == 1


def test_self_loop_only_once_per_entity():
    graph = Graph()
    graph.add((EX.a, EX.knows, EX.a))
    result = score(graph, graph)
    assert result["entity_counts"]["union"] == 1
    assert result["modes"]["raw"]["per_entity"][0]["predicted_assertions"] == 1


def test_blank_node_ids_do_not_match_across_graphs():
    pred, gold = Graph(), Graph()
    pred.add((BNode("same"), RDF.type, EX.City))
    gold.add((BNode("same"), RDF.type, EX.City))
    result = score(pred, gold)
    assert result["entity_counts"]["union"] == 2
    assert result["entity_counts"]["matched"] == 0
    assert result["modes"]["raw"]["score"] == 0


def test_empty_graph_undefined_scores():
    result = score(Graph(), Graph())
    assert result["entity_counts"]["union"] == 0
    assert result["modes"]["raw"]["score"] is None
    assert result["modes"]["hier"]["score"] is None


def test_truncated_detail_does_not_change_score():
    graph = Graph()
    for entity in (EX.a, EX.b, EX.c):
        graph.add((entity, RDF.type, EX.City))
    result = score(graph, graph, details_limit=1)
    assert result["modes"]["raw"]["score"] == 1
    assert len(result["modes"]["raw"]["per_entity"]) == 1
    assert result["modes"]["raw"]["per_entity_truncated"] == 2


def test_invalid_penalties_rejected():
    with pytest.raises(ValueError, match="ancestor_penalty"):
        score(Graph(), Graph(), ancestor_penalty=3, descendant_penalty=2)
    with pytest.raises(ValueError, match="details_limit"):
        score(Graph(), Graph(), details_limit=-1)


