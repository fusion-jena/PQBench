"""Controlled, offline regression tests for benchmark-owned SA1 modes."""

import pandas as pd
import pytest
from rdflib import Graph, Namespace
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.evaluation.exact import evaluate_exact
from kgc_eval.evaluation.semantic import OntologyVocabulary, evaluate_semantic

EX = Namespace("http://example.org/ontology/")


def ontology():
    graph = Graph()
    for term in (EX.Entity, EX.Plant, EX.Tree, EX.Shrub, EX.Animal):
        graph.add((term, RDF.type, OWL.Class))
    graph.add((EX.Tree, RDFS.subClassOf, EX.Plant))
    graph.add((EX.Shrub, RDFS.subClassOf, EX.Plant))
    graph.add((EX.Plant, RDFS.subClassOf, EX.Entity))
    graph.add((EX.height, RDF.type, OWL.DatatypeProperty))
    graph.add((EX.width, RDF.type, OWL.DatatypeProperty))
    graph.add((EX.measurement, RDF.type, RDF.Property))
    graph.add((EX.height, RDFS.subPropertyOf, EX.measurement))
    graph.add((EX.EquivalentTree, OWL.equivalentClass, EX.Tree))
    return graph


def table(*rows):
    return pd.DataFrame(rows, columns=[
        "Data Reference", "Ontology Property", "Entity Class",
        "Related Entity Class", "Subject Generation", "Join",
        "Datatype", "Language Annotations", "Function Name", "Function Output",
    ]).fillna("")


def row(reference, cls, prop=None):
    return [reference, prop or str(EX.height), cls, "", "{id}", "", "", "", "", ""]


def evaluate(pred, gold, mode, **kwargs):
    return evaluate_semantic(table(*pred), table(*gold), ontology(), mode=mode, **kwargs)


def test_hierarchy_ancestor_receives_partial_credit():
    m = evaluate([row("x.csv col", str(EX.Plant))],
                 [row("x.csv col", str(EX.Tree))], "hierraw")
    score = m["Entity Class"]["TP"]
    assert 0 < score < 1
    assert score == pytest.approx(1 / (1 + 1 / 2))  # distance 1, gold depth 2


def test_descendant_penalty_is_stronger():
    ancestor = evaluate([row("a", str(EX.Plant))], [row("a", str(EX.Tree))],
                        "hierraw")["Entity Class"]["TP"]
    descendant = evaluate([row("a", str(EX.Tree))], [row("a", str(EX.Plant))],
                          "hierraw")["Entity Class"]["TP"]
    assert descendant < ancestor


def test_unrelated_and_sibling_terms_get_no_hierarchy_credit():
    for candidate in (EX.Animal, EX.Shrub):
        m = evaluate([row("a", str(candidate))], [row("a", str(EX.Tree))],
                     "hierraw")
        assert m["Entity Class"]["TP"] == 0


def test_explicit_ontology_equivalence_full_credit():
    m = evaluate([row("a", str(EX.EquivalentTree))],
                 [row("a", str(EX.Tree))], "hierraw")
    assert m["Entity Class"]["TP"] == 1


def test_properties_have_their_own_hierarchy():
    m = evaluate([row("a", str(EX.Tree), str(EX.measurement))],
                 [row("a", str(EX.Tree), str(EX.height))], "hierraw")
    assert 0 < m["Ontology Property"]["TP"] < 1


def test_valid_but_wrong_term_cannot_be_repaired_by_lexical_similarity():
    m = evaluate([row("a", str(EX.Shrub))], [row("a", str(EX.Tree))], "sim",
                 threshold=0)
    assert m["Entity Class"]["TP"] == 0


def test_guarded_unresolved_label_with_unique_winner():
    m = evaluate([row("a", "Tree")], [row("a", str(EX.Tree))],
                 "sim")
    assert m["Entity Class"]["TP"] == 1


def test_guarded_label_cannot_override_another_gold_candidate():
    m = evaluate([row("a", "Tree")], [row("a", str(EX.Plant))],
                 "sim", threshold=0)
    assert m["Entity Class"]["TP"] == 0


def test_unknown_absolute_iri_is_not_auto_corrected():
    m = evaluate([row("a", "https://unrelated.example/Tree")],
                 [row("a", str(EX.Tree))], "sim", threshold=0)
    assert m["Entity Class"]["TP"] == 0


def test_duplicate_prediction_is_penalized_with_weighted_matching():
    pred = [row("a", str(EX.Plant)), row("a", str(EX.Plant))]
    gold = [row("a", str(EX.Tree))]
    m = evaluate(pred, gold, "hierraw")
    assert m["Entity Class"]["FP"] > 1
    assert m["Entity Class"]["TP"] < 1


def test_reordering_does_not_change_semantic_score():
    pred = [row("a", str(EX.Plant)), row("b", str(EX.Tree))]
    gold = [row("b", str(EX.Tree)), row("a", str(EX.Tree))]
    expected = evaluate(pred, gold, "hierraw")
    assert evaluate(pred[::-1], gold[::-1], "hierraw") == expected


def test_empty_ontology_is_rejected():
    with pytest.raises(ValueError, match="ontology"):
        evaluate_semantic(table(row("a", str(EX.Tree))),
                          table(row("a", str(EX.Tree))),
                          Graph(), mode="sim")


def test_invalid_penalties_rejected():
    with pytest.raises(ValueError, match="ancestor_penalty"):
        evaluate([row("a", str(EX.Plant))], [row("a", str(EX.Tree))],
                 "hierraw", ancestor_penalty=2, descendant_penalty=1)


def test_exact_mode_unaffected():
    pred = table(row("a", str(EX.Plant)))
    gold = table(row("a", str(EX.Tree)))
    m = evaluate_exact(pred, gold)
    assert m["Entity Class"]["TP"] == 0
    assert m["Entity Class"]["FP"] == m["Entity Class"]["FN"] == 1


@pytest.mark.parametrize("prediction", ["unknown:Tree", "other/Tree", "<urn:Tree>"])
def test_explicit_unresolved_identifiers_never_get_label_credit(prediction):
    result=evaluate([row("a",prediction)],[row("a",str(EX.Tree))],"sim",threshold=0)
    assert result["Entity Class"]["TP"]==0


def test_incompatible_property_hierarchy_shared_guard():
    g=ontology()
    g.add((EX.link,RDF.type,OWL.ObjectProperty))
    g.add((EX.link,RDFS.subPropertyOf,EX.height))
    v=OntologyVocabulary(g)
    assert v.hierarchy_score(str(EX.link),str(EX.height),"property",1,2)==0
    result=evaluate_semantic(table(row("a",str(EX.Tree),str(EX.link))),
                             table(row("a",str(EX.Tree),str(EX.height))),g,mode="hierraw")
    assert result["Ontology Property"]["TP"]==0


def test_conflicting_equivalent_property_kinds_no_hierarchy_credit():
    g=ontology()
    g.add((EX.link,RDF.type,OWL.ObjectProperty))
    g.add((EX.link,OWL.equivalentProperty,EX.height))
    v=OntologyVocabulary(g)
    assert v.hierarchy_score(str(EX.link),str(EX.height),"property",1,2)==0
