"""SA3 directed entailment regression tests (restricted named RDFS regime)."""

import pytest
from rdflib import BNode, Graph, Literal, Namespace
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.evaluation.entailment import evaluate_entailment
from kgc_eval.evaluation.assertions import AssertionEvaluationError

EX = Namespace("https://example.org/")


def ontology():
    o = Graph()
    for cls in (EX.City, EX.Place):
        o.add((cls, RDF.type, OWL.Class))
    o.add((EX.City, RDFS.subClassOf, EX.Place))
    o.add((EX.CityAlt, OWL.equivalentClass, EX.City))
    o.add((EX.name, RDF.type, OWL.DatatypeProperty))
    o.add((EX.title, RDF.type, OWL.DatatypeProperty))
    o.add((EX.label, RDF.type, RDF.Property))
    o.add((EX.title, OWL.equivalentProperty, EX.name))
    o.add((EX.name, RDFS.subPropertyOf, EX.label))
    o.add((EX.title, RDFS.domain, EX.City))
    o.add((EX.livesIn, RDF.type, OWL.ObjectProperty))
    o.add((EX.livesIn, RDFS.range, EX.City))
    return o


def compare(pred, gold, **opts):
    return evaluate_entailment(pred, gold, ontology(), **opts)


def test_identical_assertions_perfect():
    g = Graph()
    g.add((EX.a, RDF.type, EX.City))
    g.add((EX.a, EX.title, Literal("Leipzig")))
    r = compare(g, g)
    assert r["precision"] == r["recall"] == r["f1"] == 1
    assert r["score_status"] == "provisional_restricted_entailment"


def test_subproperty_and_equivalence_directions():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.title, Literal("Leipzig")))
    gold.add((EX.a, EX.label, Literal("Leipzig")))
    r = compare(pred, gold)
    assert r["precision"] == 0.0
    assert r["recall"] == 1.0
    assert r["f1"] == 0.0
    assert r["diagnostics"]["cinstprop"]["entailed_reference_assertions"] == 1


def test_subclass_type_direction():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, RDF.type, EX.City))
    gold.add((EX.a, RDF.type, EX.Place))
    r = compare(pred, gold)
    assert r["precision"] == 0
    assert r["recall"] == 1


def test_property_domain_entails_type():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.title, Literal("Leipzig")))
    gold.add((EX.a, RDF.type, EX.Place))
    r = compare(pred, gold)
    assert r["recall"] == 1
    assert r["precision"] == 0


def test_object_range_entails_type():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.livesIn, EX.b))
    gold.add((EX.b, RDF.type, EX.Place))
    assert compare(pred, gold)["recall"] == 1


def test_equivalent_class_full_bidirectional():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, RDF.type, EX.CityAlt))
    gold.add((EX.a, RDF.type, EX.City))
    assert compare(pred, gold)["f1"] == 1


def test_unrelated_property_no_credit():
    pred, gold = Graph(), Graph()
    pred.add((EX.a, EX.other, Literal("Leipzig")))
    gold.add((EX.a, EX.label, Literal("Leipzig")))
    assert compare(pred, gold)["f1"] == 0


def test_alignment_of_nonmatching_entity_iris():
    pred, gold = Graph(), Graph()
    pred.add((EX.pred, RDF.type, EX.City))
    gold.add((EX.ref, RDF.type, EX.City))
    assert compare(pred, gold)["f1"] == 0
    assert compare(pred, gold, entity_alignments={str(EX.pred): str(EX.ref)})["f1"] == 1


def test_blank_nodes_not_aligned():
    pred, gold = Graph(), Graph()
    pred.add((BNode("x"), RDF.type, EX.City))
    gold.add((BNode("x"), RDF.type, EX.City))
    assert compare(pred, gold)["f1"] == 0


def test_inconsistency_forces_zero_even_if_exact():
    graph = Graph()
    graph.add((EX.a, RDF.type, EX.City))
    result = compare(graph, graph, predicted_consistency="inconsistent")
    assert result["precision"] == result["recall"] == result["f1"] == 0
    assert result["score_status"] == "zero_due_to_reported_inconsistency"


def test_inconsistency_is_not_silently_assumed_consistent():
    graph = Graph()
    graph.add((EX.a, RDF.type, EX.City))
    result = compare(graph, graph)
    assert result["predicted_consistency"]["status"] == "unverified"
    assert not result["predicted_consistency"]["complete_reasoning_coverage_verified"]


def test_empty_graphs_and_missing_graph():
    both = compare(Graph(), Graph())
    assert both["f1"] is None
    g = Graph()
    g.add((EX.a, RDF.type, EX.City))
    missing = compare(Graph(), g)
    assert missing["precision"] is None and missing["recall"] == 0 and missing["f1"] == 0


def test_score_total_not_closure_size():
    p, g = Graph(), Graph()
    p.add((EX.a, RDF.type, EX.City))
    g.add((EX.a, RDF.type, EX.City))
    out = compare(p, g)
    assert out["counts"]["predicted_assertions"] == 1
    assert out["diagnostics"]["predicted_closure_size"] > 1


def test_status_and_limits_validation():
    with pytest.raises(AssertionEvaluationError, match="predicted_consistency"):
        compare(Graph(), Graph(), predicted_consistency="perhaps")
    with pytest.raises(AssertionEvaluationError, match="examples_limit"):
        compare(Graph(), Graph(), examples_limit=-1)


