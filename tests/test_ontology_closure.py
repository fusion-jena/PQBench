from __future__ import annotations

import json
from pathlib import Path

from kgc_eval.blinkg_adapter.ontology_closure import build_ontology_closure


def write_ttl(path: Path, body: str) -> Path:
    path.write_text(
        "@prefix ex: <http://example.org/> .\n"
        "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        + body,
        encoding="utf-8",
    )
    return path


def test_transitive_hierarchies_and_inherited_domain_range(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:A a owl:Class ; rdfs:subClassOf ex:B .
ex:B a owl:Class ; rdfs:subClassOf ex:C .
ex:C a owl:Class .
ex:D a owl:Class .

ex:p a owl:ObjectProperty ; rdfs:subPropertyOf ex:q .
ex:q a owl:ObjectProperty ; rdfs:subPropertyOf ex:r .
ex:r a owl:ObjectProperty ; rdfs:domain ex:C ; rdfs:range ex:D .
""",
    )

    closure = build_ontology_closure([ontology])

    assert closure.ancestors("http://example.org/A") == frozenset(
        {
            "http://example.org/A",
            "http://example.org/B",
            "http://example.org/C",
        }
    )
    assert closure.superproperty_set("http://example.org/p") == frozenset(
        {
            "http://example.org/p",
            "http://example.org/q",
            "http://example.org/r",
        }
    )
    assert closure.domains("http://example.org/p") == frozenset({"http://example.org/C"})
    assert closure.ranges("http://example.org/p") == frozenset({"http://example.org/D"})
    assert closure.property_kinds("http://example.org/p") == frozenset({"object"})


def test_equivalence_is_treated_as_mutual_hierarchy_edges(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:A a owl:Class ; owl:equivalentClass ex:B .
ex:B a owl:Class ; rdfs:subClassOf ex:C .
ex:C a owl:Class .
ex:p a owl:ObjectProperty ; owl:equivalentProperty ex:q .
ex:q a owl:ObjectProperty ; rdfs:domain ex:C .
""",
    )

    closure = build_ontology_closure([ontology])

    assert "http://example.org/B" in closure.ancestors("http://example.org/A")
    assert "http://example.org/C" in closure.ancestors("http://example.org/A")
    assert "http://example.org/q" in closure.superproperty_set("http://example.org/p")
    assert closure.domains("http://example.org/p") == frozenset({"http://example.org/C"})
    assert closure.property_kinds("http://example.org/p") == frozenset({"object"})


def test_disjointness_is_inherited_through_subclasses_and_all_disjoint(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:Mammal a owl:Class ; owl:disjointWith ex:Plant .
ex:Plant a owl:Class .
ex:Dog a owl:Class ; rdfs:subClassOf ex:Mammal .
ex:Oak a owl:Class ; rdfs:subClassOf ex:Plant .

[] a owl:AllDisjointClasses ;
   owl:members ( ex:Red ex:Green ex:Blue ) .
ex:Red a owl:Class .
ex:Green a owl:Class .
ex:Blue a owl:Class .
""",
    )

    closure = build_ontology_closure([ontology])

    assert closure.are_disjoint("http://example.org/Dog", "http://example.org/Oak")
    assert closure.are_disjoint("http://example.org/Red", "http://example.org/Green")
    assert not closure.are_disjoint("http://example.org/Dog", "http://example.org/Red")


def test_anonymous_domain_and_range_are_counted_not_silently_flattened(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:A a owl:Class .
ex:B a owl:Class .
ex:p a owl:ObjectProperty ;
    rdfs:domain [ a owl:Class ; owl:unionOf ( ex:A ex:B ) ] ;
    rdfs:range [ a owl:Class ; owl:unionOf ( ex:A ex:B ) ] .
""",
    )

    closure = build_ontology_closure([ontology])
    summary = closure.summary()

    assert closure.domains("http://example.org/p") == frozenset()
    assert closure.ranges("http://example.org/p") == frozenset()
    assert summary["anonymous_domain_axioms"] == 1
    assert summary["anonymous_range_axioms"] == 1


def test_property_kind_inherits_from_superproperty(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:p a rdf:Property ; rdfs:subPropertyOf ex:q .
ex:q a owl:DatatypeProperty .
ex:r a rdf:Property .
""",
    )

    closure = build_ontology_closure([ontology])

    assert closure.property_kinds("http://example.org/p") == frozenset({"datatype"})
    assert closure.property_kinds("http://example.org/q") == frozenset({"datatype"})
    assert closure.property_kinds("http://example.org/r") == frozenset()


def test_full_closure_serialization_exposes_inferred_relations(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:A a owl:Class ; rdfs:subClassOf ex:B .
ex:B a owl:Class ; rdfs:subClassOf ex:C ; owl:disjointWith ex:D .
ex:C a owl:Class .
ex:D a owl:Class .
ex:p a owl:ObjectProperty ; rdfs:subPropertyOf ex:q .
ex:q a owl:ObjectProperty ; rdfs:domain ex:C ; rdfs:range ex:D .
""",
    )

    closure = build_ontology_closure([ontology])
    payload = closure.to_dict()

    assert payload["format_version"] == 2
    assert payload["direct_superclasses"]["http://example.org/A"] == [
        "http://example.org/B"
    ]
    assert payload["transitive_superclasses"]["http://example.org/A"] == [
        "http://example.org/B",
        "http://example.org/C",
    ]
    assert payload["transitive_superproperties"]["http://example.org/p"] == [
        "http://example.org/q"
    ]
    assert payload["effective_domains"]["http://example.org/p"] == [
        "http://example.org/C"
    ]
    assert payload["effective_ranges"]["http://example.org/p"] == [
        "http://example.org/D"
    ]
    assert "http://example.org/p" in payload["property_kinds"]["effective_object_properties"]
    assert ["http://example.org/B", "http://example.org/D"] in payload[
        "direct_disjoint_pairs"
    ]
    assert payload["semantics"]["disjointness_materialization"] == "direct_named_pairs_only"

    # The artifact must be directly JSON serializable and deterministic enough for
    # benchmark snapshots/diffs.
    encoded = json.dumps(payload, sort_keys=True)
    assert "transitive_superclasses" in encoded
