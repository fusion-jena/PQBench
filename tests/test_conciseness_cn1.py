"""Controlled CN1 scoring fixtures ported from feature/conciseness."""
import pandas as pd
import pytest
from rdflib import Graph, Namespace

from kgc_eval.evaluation.blinkg import MAPPING_COLUMNS
from kgc_eval.evaluation.conciseness import (
    graph_schema_identifiers, mapping_schema_identifiers, score_cn1,
)

EX = Namespace("http://example.org/")
ONTO = """
@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:A owl:equivalentClass ex:B .
ex:B owl:equivalentClass ex:C .
ex:D rdfs:subClassOf ex:A .
ex:p owl:equivalentProperty ex:q .
ex:r rdfs:subPropertyOf ex:p .
"""


@pytest.fixture
def ontology():
    return Graph().parse(data=ONTO, format="turtle")


def test_cn1_quotient_transitive_and_non_equivalent_hierarchy(ontology):
    result = score_cn1({
        "class": {str(EX.A), str(EX.B), str(EX.C), str(EX.D)},
        "property": {str(EX.p), str(EX.q), str(EX.r)},
    }, ontology)
    assert result["criteria"]["class"]["score"] == pytest.approx(2 / 4)
    assert result["criteria"]["property"]["score"] == pytest.approx(2 / 3)
    assert result["micro"]["score"] == pytest.approx(4 / 7)
    assert result["macro"]["score"] == pytest.approx((.5 + 2/3) / 2)
    assert result["micro"]["redundant_identifiers"] == 3


def test_singletons_and_empty_denominators(ontology):
    result = score_cn1({"class": [str(EX.D)], "property": []}, ontology)
    assert result["micro"]["score"] == 1
    assert result["criteria"]["property"]["score"] is None
    assert result["criteria"]["property"]["status"] == "not_applicable"
    result = score_cn1({"class": [], "property": []}, ontology)
    assert result["micro"]["score"] is None


def test_mapping_curie_normalization_and_incomplete_references(ontology):
    rows = pd.DataFrame([
        {"Data Reference": "s.csv a", "Entity Class": "ex:A",
         "Ontology Property": "ex:p", "Subject Generation": "ex:item/{id}"},
        {"Data Reference": "s.csv b", "Entity Class": "ex:B",
         "Ontology Property": "ex:q", "Subject Generation": "ex:item/{id}"},
    ], columns=MAPPING_COLUMNS).fillna("")
    used, bad = mapping_schema_identifiers(rows, ontology)
    result = score_cn1(used, ontology, unresolved=bad)
    assert result["micro"]["score"] == pytest.approx(0.5)
    rows.loc[1, "Entity Class"] = "bad:Unknown"
    used, bad = mapping_schema_identifiers(rows, ontology)
    assert "bad:Unknown" in bad["class"]
    assert score_cn1(used, ontology, unresolved=bad)["status"] == "partial"


def test_graph_types_properties_and_embedded_tbox(ontology):
    graph = Graph().parse(data="""
        @prefix ex: <http://example.org/> .
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        @prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
        ex:e1 a ex:A ; ex:p "v" .
        ex:e2 a ex:B ; ex:q "v" .
        ex:A a owl:Class ; owl:equivalentClass ex:B .
    """, format="turtle")
    used = graph_schema_identifiers(graph)
    assert used == {
        "class": {str(EX.A), str(EX.B)},
        "property": {str(EX.p), str(EX.q)},
    }
    assert score_cn1(used, ontology)["micro"]["score"] == 0.5


def test_unresolved_only_kind_is_partial(ontology):
    result = score_cn1({"class": [str(EX.A)], "property": []}, ontology,
                       unresolved={"property": ["unknown:p"]})
    assert result["status"] == "partial"
    assert result["micro"]["score"] == 1


def test_mutual_named_subsumption_preserves_one_way_hierarchy():
    o = Graph().parse(data="""
        @prefix ex: <http://example.org/> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        ex:A rdfs:subClassOf ex:B .
        ex:B rdfs:subClassOf ex:C .
        ex:C rdfs:subClassOf ex:A .
        ex:D rdfs:subClassOf ex:A .
        ex:p rdfs:subPropertyOf ex:q .
        ex:q rdfs:subPropertyOf ex:p .
    """, format="turtle")
    result = score_cn1({"class": [str(EX.A),str(EX.C),str(EX.D)],
                        "property": [str(EX.p),str(EX.q)]}, o)
    assert result["criteria"]["class"]["score"] == pytest.approx(2/3)
    assert result["criteria"]["property"]["score"] == .5


def test_conflicting_property_categories_are_not_collapsed_through_bridge():
    o = Graph().parse(data="""
        @prefix ex: <http://example.org/> .
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        ex:p a owl:ObjectProperty ; owl:equivalentProperty ex:bridge .
        ex:q a owl:DatatypeProperty ; owl:equivalentProperty ex:bridge .
    """, format="turtle")
    result = score_cn1({"property": [str(EX.p),str(EX.q)]},o)
    assert result["status"] == "partial"
    assert result["criteria"]["property"]["score"] == 1
    assert len(result["criteria"]["property"]["withheld_conflicting_components"]) == 1


def test_unknown_named_term_is_not_certified_distinct(ontology):
    result = score_cn1({"class": [str(EX.A),str(EX.unknown)]},ontology)
    assert result["status"] == "partial"
    assert result["criteria"]["class"]["unknown_named_identifiers"] == [str(EX.unknown)]
