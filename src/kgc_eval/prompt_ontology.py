"""Reference-independent compact ontology rendering for English prompts.

Original ontology graphs remain authoritative. Only narrowly allowlisted
documentation assertions are removed; this is not an OWL module extractor
or a logical repair. All other RDF statements survive round-trip validation.
"""
from __future__ import annotations

from collections import Counter
import hashlib

from rdflib import Graph, Literal, URIRef, Namespace, RDF, RDFS, OWL, SKOS, DCTERMS
from rdflib.compare import to_canonical_graph, isomorphic

POLICY_V2 = "english-annotations-v2"
CC = Namespace("http://creativecommons.org/ns#")
DC = Namespace("http://purl.org/dc/elements/1.1/")
TEXT = {RDFS.label, RDFS.comment, SKOS.prefLabel, SKOS.altLabel, SKOS.hiddenLabel,
        SKOS.definition, SKOS.scopeNote, SKOS.example, SKOS.note, SKOS.editorialNote,
        SKOS.historyNote, SKOS.changeNote, DCTERMS.description, DC.description}
HEADER = {DCTERMS.creator, DCTERMS.contributor, DCTERMS.publisher,
          DCTERMS.created, DCTERMS.modified, DCTERMS.issued, DCTERMS.date,
          DCTERMS.rights, DCTERMS.description, DCTERMS.abstract,
          DC.creator, DC.contributor, DC.publisher, DC.date, DC.rights,
          CC.attributionName}
# Protect any documented property that is also used logically, even in a
# different input file (real-world ontologies need not conform to OWL DL).
LOGICAL_TYPES = {OWL.ObjectProperty, OWL.DatatypeProperty, OWL.FunctionalProperty,
                 OWL.InverseFunctionalProperty, OWL.TransitiveProperty,
                 OWL.SymmetricProperty, OWL.AsymmetricProperty,
                 OWL.ReflexiveProperty, OWL.IrreflexiveProperty}
LOGICAL_POSITIONS = {OWL.onProperty, OWL.assertionProperty, OWL.equivalentProperty,
                     OWL.inverseOf, OWL.propertyDisjointWith, RDFS.subPropertyOf,
                     RDFS.domain, RDFS.range}


def parse_turtle(raw, base):
    return Graph().parse(data=raw.decode("utf-8"), format="turtle", publicID=base)


def english_or_untagged(value):
    return isinstance(value, Literal) and (
        value.language is None or value.language.lower().split("-")[0] == "en")


BUILTIN_ANNOTATIONS = {RDFS.label, RDFS.comment, RDFS.seeAlso, RDFS.isDefinedBy,
                       OWL.versionInfo, OWL.deprecated, OWL.priorVersion,
                       OWL.backwardCompatibleWith, OWL.incompatibleWith}
HISTORY = {SKOS.historyNote, SKOS.changeNote}
HEADER_V2 = HEADER - {DCTERMS.description, DC.description, DCTERMS.abstract,
                      DCTERMS.rights, DC.rights}


def annotation_protection_v2(graphs):
    """Distinguish annotation-only hierarchies from ambiguous/logical ones.

    An annotation declaration never overrides a conflicting logical use.
    Unknown endpoints of a subproperty edge are treated conservatively.
    Reified statements are protected globally by predicate.
    """
    annotations = set(BUILTIN_ANNOTATIONS)
    for graph in graphs:
        annotations.update(graph.subjects(RDF.type, OWL.AnnotationProperty))
    reasons = {}
    edges = set()

    def mark(term, why):
        reasons.setdefault(term, set()).add(why)

    for graph in graphs:
        for s, p, o in graph:
            if p == RDF.type and o in LOGICAL_TYPES:
                mark(s, "logical_property_declaration")
            if p == RDFS.subPropertyOf:
                edges.add((s, o))
                if not (s in annotations and o in annotations):
                    mark(s, "ambiguous_or_logical_subproperty")
                    mark(o, "ambiguous_or_logical_subproperty")
            elif p in LOGICAL_POSITIONS:
                mark(s, str(p))
                if p not in {RDFS.domain, RDFS.range}:
                    mark(o, str(p))
            if p == OWL.annotatedProperty or p == RDF.predicate:
                mark(o, "reified_statement")
        for predicate in (OWL.propertyChainAxiom, OWL.hasKey, URIRef(str(OWL) + "onProperties")):
            for head in graph.objects(None, predicate):
                for member in graph.items(head):
                    mark(member, "logical_property_list")
        for node in graph.subjects(RDF.type, OWL.AllDisjointProperties):
            for head in graph.objects(node, OWL.members):
                for member in graph.items(head):
                    mark(member, "disjoint_property_list")
    # Propagate conflict/ambiguity across otherwise annotation-only edges.
    # This never removes the hierarchy statements themselves.
    changed = True
    while changed:
        changed = False
        for a, b in edges:
            if a in reasons and b not in reasons:
                mark(b, "connected_to_protected_subproperty")
                changed = True
            if b in reasons and a not in reasons:
                mark(a, "connected_to_protected_subproperty")
                changed = True
    return annotations, reasons


def compact_v2(raw, graph, annotations, protection, *, prefixes=None):
    """Render a conservative English view with annotation-only hierarchy support."""
    english = {(s, p) for s, p, o in graph if p in TEXT and english_or_untagged(o)}
    ontologies = set(graph.subjects(RDF.type, OWL.Ontology))
    vocabulary = {s for s, _, t in graph.triples((None, RDF.type, None))
                  if t in {OWL.Class, RDFS.Class, OWL.ObjectProperty,
                           OWL.DatatypeProperty, OWL.AnnotationProperty, RDF.Property}}
    counts = Counter()
    blocked = Counter()
    blocked_reasons = Counter()
    removed = set()
    retained = Graph()

    for s, p, o in graph:
        reason = None
        if isinstance(s, URIRef):
            if isinstance(o, Literal):
                if p in HISTORY and p in annotations:
                    reason = "historical_documentation"
                elif p in TEXT and o.language and not english_or_untagged(o) and (s, p) in english:
                    reason = "non_english_with_alternative"
                elif p in HEADER_V2 and s in ontologies:
                    reason = "ontology_header_metadata"
                elif p == RDFS.comment and s in vocabulary and (s, SKOS.definition, o) in graph:
                    reason = "duplicate_comment_definition"
            elif isinstance(o, URIRef) and p in HEADER_V2 and p in annotations and s in ontologies:
                reason = "ontology_header_metadata"
        if reason:
            guards = set(protection.get(p, ()))
            # Preserve the duplicated literal if the alternative predicate is
            # logically ambiguous, or cannot be treated as an annotation.
            if reason == "duplicate_comment_definition" and (
                    SKOS.definition in protection or SKOS.definition not in annotations):
                guards.add("definition_property_not_safe")
            if guards:
                blocked[str(p)] += 1
                for why in guards:
                    blocked_reasons[why] += 1
                reason = None
        if reason:
            removed.add((s, p, o))
            counts[reason] += 1
        else:
            retained.add((s, p, o))

    # Fix generated namespace labels before RDFLib traverses the graph.
    canonical = to_canonical_graph(retained)
    rendering = Graph(bind_namespaces="none")
    for prefix, ns in sorted(graph.namespaces(), key=lambda x: (x[0] or "", str(x[1]))):
        rendering.bind(prefix, ns, replace=True)
    for prefix, ns in (prefixes or {}).items():
        rendering.bind(prefix, Namespace(ns), replace=True)
    for triple in sorted(canonical, key=lambda t: tuple(x.n3() for x in t)):
        rendering.add(triple)
    text = rendering.serialize(format="turtle")
    roundtrip = Graph().parse(data=text, format="turtle")
    if len(graph) != len(retained) + len(removed) or not isomorphic(retained, roundtrip):
        raise ValueError("Ontology prompt compaction failed RDF round-trip verification")
    return text, {"policy": POLICY_V2, "original_triples": len(graph),
                  "rendered_triples": len(roundtrip), "removed_triples": len(removed),
                  "removed_by_rule": dict(sorted(counts.items())),
                  "blocked_by_predicate": dict(sorted(blocked.items())),
                  "blocked_by_protection_reason": dict(sorted(blocked_reasons.items())),
                  "original_bytes": len(raw), "rendered_bytes": len(text.encode("utf-8")),
                  "rendered_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                  "retained_graph_roundtrip_verified": True}
