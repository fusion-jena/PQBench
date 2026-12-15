"""CN1 intensional conciseness of used classes and properties in mappings/RDF.

Named equivalence and mutual named subsumption in supplied ontologies
count. One-way hierarchy relationships do not establish equivalence.
Conflicting declared property categories are not collapsed.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Iterable, Mapping

import pandas as pd
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.evaluation.blinkg import normalize_mapping_table
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from kgc_eval.evaluation.semantic import OntologyVocabulary

_KINDS = ("class", "property")
_IRI_PATTERN = re.compile(r"^(?:https?://|urn:)\S+$")
_META_TYPES = frozenset({
    OWL.Class, RDFS.Class, RDF.Property, OWL.Ontology,
    OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty,
    OWL.Restriction, OWL.DeprecatedClass,
    OWL.DeprecatedProperty, OWL.FunctionalProperty, OWL.InverseFunctionalProperty,
    OWL.TransitiveProperty, OWL.SymmetricProperty, OWL.AsymmetricProperty,
    OWL.ReflexiveProperty, OWL.IrreflexiveProperty,
})
# owl:NamedIndividual is not a user-domain type assertion; the subject remains an ABox entity.
_SCHEMA_PREDICATES = frozenset({
    RDFS.subClassOf, RDFS.subPropertyOf, RDFS.domain, RDFS.range,
    OWL.equivalentClass, OWL.equivalentProperty, OWL.disjointWith,
    OWL.inverseOf, OWL.imports, OWL.propertyChainAxiom,
})


def _valid_iri(value: str) -> bool:
    return bool(_IRI_PATTERN.fullmatch(value)) and not any(
        char in value for char in '<>"{}|\\^'
    )


def mapping_schema_identifiers(
    frame: pd.DataFrame,
    ontology: Graph,
    *,
    prefixes: Mapping[str, str] | None = None,
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Extract actually predicted schema identifiers without requiring sources.

    A property row is active if it has a nonempty Ontology Property. A class
    row is active if it has a nonempty Entity Class and Subject Generation,
    matching the compiler's class-only rows. Rows with a property are also
    active even when their incomplete subject maps will fail in compilation:
    CN1 judges predicted schema identifiers, not mapping validity (D1).
    """
    normalized = normalize_mapping_table(frame, ontology, dict(prefixes or {}))
    used = {kind: set() for kind in _KINDS}
    unresolved = {kind: set() for kind in _KINDS}
    for _, row in normalized.iterrows():
        prop = str(row["Ontology Property"]).strip()
        subject_class = str(row["Entity Class"]).strip()
        related_class = str(row["Related Entity Class"]).strip()
        subject_generation = str(row["Subject Generation"]).strip()
        if not prop and not (subject_class and subject_generation):
            continue
        values = [
            ("class", subject_class),
            ("class", related_class if prop else ""),
            ("property", prop if prop != str(RDF.type) else ""),
        ]
        for kind, term in values:
            if not term:
                continue
            (used if _valid_iri(term) else unresolved)[kind].add(term)
    return used, unresolved


def graph_schema_identifiers(graph: Graph) -> dict[str, set[str]]:
    """Extract ABox-used types and predicates, not ontology declaration IRIs.

    RDF.type is structural and is intentionally not counted as a user-mapped
    property. Explicit schema axioms embedded in an RDF graph are excluded.
    Ideally callers supply materialized data separately from ontology files.
    """
    used = {kind: set() for kind in _KINDS}
    schema_subjects = {
        s for s, _, o in graph.triples((None, RDF.type, None))
        if o in _META_TYPES
    }
    schema_subjects.update({
        s for s, p, _ in graph
        if p in _SCHEMA_PREDICATES
    })
    for s, p, o in graph:
        if s in schema_subjects:
            continue
        if p == RDF.type:
            if isinstance(o, URIRef) and o not in _META_TYPES and o != OWL.NamedIndividual:
                used["class"].add(str(o))
        elif p not in _SCHEMA_PREDICATES:
            used["property"].add(str(p))
    return used


def named_equivalence(ontology, vocabulary, kind):
    """Reuse the shared vocabulary inventory; compute named mutual reachability.

    Equivalent axioms are two directed edges. A strongly connected component
    of named subclass/subproperty edges entails mutual inclusion, whereas
    a single superclass or subproperty edge does not. Do not reuse the
    vocabulary's already-collapsed property groups: inspect conflicting
    property categories before accepting any equivalence component.
    """
    hierarchy, equivalent = ((RDFS.subClassOf, OWL.equivalentClass)
                             if kind == "class" else
                             (RDFS.subPropertyOf, OWL.equivalentProperty))
    terms = sorted(vocabulary.terms[kind])
    if not terms:
        return {}, []
    index = {term: i for i, term in enumerate(terms)}
    arcs = set()
    for predicate in (hierarchy, equivalent):
        for a,b in ontology.subject_objects(predicate):
            if isinstance(a, URIRef) and isinstance(b, URIRef) and str(a) in index and str(b) in index:
                i,j = index[str(a)], index[str(b)]
                arcs.add((i,j))
                if predicate == equivalent:
                    arcs.add((j,i))
    rows, cols = zip(*sorted(arcs)) if arcs else ([], [])
    adjacency = csr_matrix(([1]*len(rows), (list(rows), list(cols))), shape=(len(terms),len(terms)))
    _, labels = connected_components(adjacency, directed=True, connection="strong")
    groups = defaultdict(list)
    for term,label in zip(terms,labels):
        groups[int(label)].append(term)
    components, conflicts = {}, []
    for group in groups.values():
        kinds = {str(cls) for term in group for cls in
                 (OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty)
                 if (URIRef(term), RDF.type, cls) in ontology} if kind == "property" else set()
        if len(kinds) > 1:
            conflicts.append({"terms": group, "declared_property_categories": sorted(kinds)})
            components.update((term, term) for term in group)
        else:
            components.update((term, group[0]) for term in group)
    return components, sorted(conflicts, key=lambda x:x["terms"])


def score_cn1(
    used: Mapping[str, Iterable[str]],
    ontology: Graph,
    *,
    unresolved: Mapping[str, Iterable[str]] | None = None,
    evidence_available: bool = True,
) -> dict:
    """Score per-kind quotient cardinality, element-weighted micro and macro.

    Empty kinds are not applicable and excluded from averages. No supplied
    equivalence evidence yields an unavailable result rather than a false
    perfect score. Unresolved identifiers produce partial scores for the
    successfully normalized subset.
    """
    vocabulary = OntologyVocabulary(ontology) if evidence_available else None
    criteria: dict[str, dict] = {}
    for kind in _KINDS:
        terms = sorted(set(used.get(kind, ())))
        invalid = sorted(set((unresolved or {}).get(kind, ())))
        if not evidence_available:
            status = "unavailable"
        elif invalid:
            status = "partial" if terms else "unavailable"
        elif not terms:
            status = "not_applicable"
        else:
            status = "ok"

        groups: dict[str, list[str]] = defaultdict(list)
        conflicts, unknown = [], []
        if vocabulary is not None:
            components, all_conflicts = named_equivalence(ontology, vocabulary, kind)
            conflicts = [group for group in all_conflicts if set(group["terms"]) & set(terms)]
            unknown = sorted(set(terms) - vocabulary.terms[kind])
            if (conflicts or unknown) and status == "ok":
                status = "partial"
            for term in terms:
                groups[components.get(term, term)].append(term)
        redundant_groups = [
            sorted(members) for members in groups.values() if len(members) > 1
        ]
        numerator = len(groups)
        denominator = len(terms)
        score = numerator / denominator if status in {"ok", "partial"} and denominator else None
        criteria[kind] = {
            "status": status,
            "score": score,
            "distinct_identifiers": denominator,
            "equivalence_classes": numerator if evidence_available else None,
            "redundant_identifiers": denominator - numerator if evidence_available else None,
            "redundant_equivalence_groups": sorted(redundant_groups),
            "unresolved_identifiers": invalid,
            "unknown_named_identifiers": unknown,
            "withheld_conflicting_components": conflicts,
        }

    included = [item for item in criteria.values() if item["score"] is not None]
    total_elements = sum(item["distinct_identifiers"] for item in included)
    total_classes = sum(item["equivalence_classes"] for item in included)
    any_partial = any(item["status"] in {"partial", "unavailable"} for item in criteria.values())
    status = ("partial" if any_partial and included else
              "ok" if included else
              "unavailable" if any(item["status"] == "unavailable" for item in criteria.values())
              else "not_applicable")
    return {
        "metric": "CN1",
        "status": status,
        "criteria": criteria,
        "micro": {
            "score": total_classes / total_elements if total_elements else None,
            "equivalence_classes": total_classes if included else None,
            "distinct_identifiers": total_elements if included else None,
            "redundant_identifiers": total_elements - total_classes if included else None,
        },
        "macro": {
            "score": sum(item["score"] for item in included) / len(included)
            if included else None,
            "applicable_kinds": len(included),
        },
        "equivalence_semantics": (
            "Named owl:equivalentClass/owl:equivalentProperty plus mutual named "
            "subsumption; no one-way hierarchy collapsing; incompatible declared "
            "property-category components withheld; no remote imports or full OWL reasoning"
        ),
    }
