"""Controlled SA2 assertion-level semantic accuracy regression cases."""

import pytest
from rdflib import BNode, Graph, Literal, Namespace
from rdflib.namespace import OWL, RDF, RDFS, XSD

from kgc_eval.evaluation.assertions import (
    AssertionEvaluationError, evaluate_assertions, load_entity_alignments,
)

EX = Namespace("https://example.org/")


def ontology():
    graph = Graph()
    for cls in (EX.Entity, EX.Plant, EX.Tree, EX.Animal):
        graph.add((cls, RDF.type, OWL.Class))
    graph.add((EX.Tree, RDFS.subClassOf, EX.Plant))
    graph.add((EX.Plant, RDFS.subClassOf, EX.Entity))
    graph.add((EX.TreeAlias, OWL.equivalentClass, EX.Tree))
    for prop in (EX.relatedTo, EX.knows, EX.worksWith):
        graph.add((prop, RDF.type, OWL.ObjectProperty))
    graph.add((EX.knows, RDFS.subPropertyOf, EX.relatedTo))
    graph.add((EX.worksWith, RDFS.subPropertyOf, EX.relatedTo))
    graph.add((EX.length, RDF.type, OWL.DatatypeProperty))
    graph.add((EX.badObjectLength, RDF.type, OWL.ObjectProperty))
    graph.add((EX.badObjectLength, RDFS.subPropertyOf, EX.length))
    return graph


def assess(pred, gold, **opts):
    return evaluate_assertions(pred, gold, ontology(), **opts)


def test_identical_types_and_properties_score_perfectly():
    graph = Graph()
    graph.add((EX.a, RDF.type, EX.Tree))
    graph.add((EX.a, EX.knows, EX.b))
    graph.add((EX.a, EX.length, Literal("2.0", datatype=XSD.decimal)))
    scores = assess(graph, graph)
    for mode in ("raw", "hier"):
        assert scores["modes"][mode]["micro"]["TP"] == 3
        assert scores["modes"][mode]["micro"]["f1"] == 1
        assert scores["modes"][mode]["criteria"]["cinsttype"]["TP"] == 1
        assert scores["modes"][mode]["criteria"]["cinstprop"]["TP"] == 2


def test_type_ancestor_partial_hierarchy_credit():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, RDF.type, EX.Plant))
    gold.add((EX.a, RDF.type, EX.Tree))
    result = assess(pred, gold)
    raw = result["modes"]["raw"]["criteria"]["cinsttype"]
    hier = result["modes"]["hier"]["criteria"]["cinsttype"]
    assert raw["TP"] == 0 and raw["FP"] == raw["FN"] == 1
    assert hier["TP"] == pytest.approx(2 / 3)
    assert hier["FP"] == pytest.approx(1 / 3)
    assert result["modes"]["hier"]["micro"]["TP"] == pytest.approx(2 / 3)


def test_equivalent_class_has_full_hierarchy_credit():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, RDF.type, EX.TreeAlias))
    gold.add((EX.a, RDF.type, EX.Tree))
    assert assess(pred, gold)["modes"]["raw"]["criteria"]["cinsttype"]["TP"] == 0
    assert assess(pred, gold)["modes"]["hier"]["criteria"]["cinsttype"]["TP"] == 1


def test_property_hierarchy_requires_aligned_subject_and_object():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.relatedTo, EX.b))
    gold.add((EX.a, EX.knows, EX.b))
    assert assess(pred, gold)["modes"]["hier"]["criteria"]["cinstprop"]["TP"] > 0
    another = Graph()
    another.add((EX.a, EX.knows, EX.c))
    metric = assess(pred, another)["modes"]["hier"]["criteria"]["cinstprop"]
    assert metric["TP"] == 0 and metric["FP"] == metric["FN"] == 1


def test_one_to_one_maximum_weight_property_matching():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.knows, EX.b))
    pred.add((EX.a, EX.relatedTo, EX.b))
    gold.add((EX.a, EX.knows, EX.b))
    gold.add((EX.a, EX.worksWith, EX.b))
    scores = assess(pred, gold)
    assert scores["modes"]["raw"]["criteria"]["cinstprop"]["TP"] == 1
    hier = scores["modes"]["hier"]["criteria"]["cinstprop"]
    assert hier["positive_matches"] == 2
    assert 1 < hier["TP"] < 2


def test_literal_datatype_and_language_identity():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.length, Literal("01", datatype=XSD.integer, normalize=False)))
    gold.add((EX.a, EX.length, Literal("1", datatype=XSD.integer, normalize=False)))
    assert assess(pred, gold)["modes"]["raw"]["criteria"]["cinstprop"]["TP"] == 0
    pred2, gold2 = Graph(), Graph()
    pred2.add((EX.a, RDFS.label, Literal("elm", lang="en")))
    gold2.add((EX.a, RDFS.label, Literal("elm", lang="de")))
    assert assess(pred2, gold2)["modes"]["hier"]["criteria"]["cinstprop"]["TP"] == 0


def test_incompatible_property_kinds_have_zero_hierarchy_credit():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.badObjectLength, EX.b))
    gold.add((EX.a, EX.length, EX.b))
    assert assess(pred, gold)["modes"]["hier"]["criteria"]["cinstprop"]["TP"] == 0


def test_different_entities_require_explicit_alignment():
    pred, gold = Graph(), Graph()
    pred.add((EX.pred1, RDF.type, EX.Tree))
    pred.add((EX.pred1, EX.knows, EX.pred2))
    gold.add((EX.gold1, RDF.type, EX.Tree))
    gold.add((EX.gold1, EX.knows, EX.gold2))
    assert assess(pred, gold)["modes"]["raw"]["micro"]["TP"] == 0
    aligned = {str(EX.pred1): str(EX.gold1), str(EX.pred2): str(EX.gold2)}
    assert assess(pred, gold, entity_alignments=aligned)["modes"]["raw"]["micro"]["TP"] == 2


def test_alignment_collision_rejected():
    pred = Graph()
    pred.add((EX.a, EX.knows, EX.b))
    with pytest.raises(AssertionEvaluationError, match="collision"):
        assess(pred, Graph(), entity_alignments={str(EX.a): str(EX.b)})


def test_blank_node_identifiers_are_graph_local():
    pred, gold = Graph(), Graph()
    pred.add((BNode("same"), RDF.type, EX.Tree))
    gold.add((BNode("same"), RDF.type, EX.Tree))
    assert assess(pred, gold)["modes"]["raw"]["criteria"]["cinsttype"]["TP"] == 0


def test_empty_graph_scores_undefined():
    scores = assess(Graph(), Graph())
    assert scores["modes"]["raw"]["micro"]["f1"] is None
    assert scores["modes"]["hier"]["macro"]["f1"] is None


def test_invalid_ontology_and_penalties_rejected():
    with pytest.raises(AssertionEvaluationError, match="nonempty"):
        evaluate_assertions(Graph(), Graph(), Graph())
    with pytest.raises(AssertionEvaluationError, match="ancestor_penalty"):
        assess(Graph(), Graph(), ancestor_penalty=2, descendant_penalty=1)


def test_entity_alignment_csv_enforces_injectivity(tmp_path):
    path = tmp_path / "ids.csv"
    path.write_text(f"predicted,gold\n{EX.a},{EX.b}\n", encoding="utf-8")
    assert load_entity_alignments(path) == {str(EX.a): str(EX.b)}
    path.write_text(f"predicted,gold\n{EX.a},{EX.b}\n{EX.c},{EX.b}\n", encoding="utf-8")
    with pytest.raises(AssertionEvaluationError, match="one-to-one"):
        load_entity_alignments(path)


