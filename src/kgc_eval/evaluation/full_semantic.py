"""Full-denominator semantic diagnostics under explicit identity evidence.

No unresolved subject may match by spelling. Resource objects may match by
exact IRI only if both object-only and grounded in the provided ontology's
named individuals/concepts or original source URI values.
"""
from __future__ import annotations

from pathlib import Path
from rdflib import Graph, URIRef, RDF, OWL, SKOS
from kgc_eval.benchmark_contracts import ContractError
from kgc_eval.evaluation.source_identity import records
from kgc_eval.evaluation.aligned_semantic import score_scoped, values


def source_iris(sources):
    result = set()
    for path in sources:
        if Path(path).suffix.lower() != ".csv":
            continue
        _, rows = records(Path(path))
        result.update(v for row in rows for v in row.values()
                      if v.startswith(("http://", "https://", "urn:"))
                      and not any(c.isspace() for c in v))
    return result


def entity_ids(graph):
    subjects = {str(s) for s in graph.subjects() if isinstance(s, URIRef)}
    objects = {str(o) for _, p, o in graph if p != RDF.type and isinstance(o, URIRef)}
    return subjects, subjects | objects


def full_graphs(predicted, reference, pairs, ontology, original_iris=(), *, mapping_iris=()):
    """Construct injective graph-local renamings with shared tokens only for evidence.

    The synthetic IRIs are internal to the diagnostic, never materialized as
    candidate data. Predicates, rdf:type objects and literals are unchanged.
    Distinct unmatched nodes remain distinct even when original IRIs agree.
    """
    ps, pn = entity_ids(predicted)
    gs, gn = entity_ids(reference)
    if (not set(pairs) <= ps or not set(pairs.values()) <= gs or
            len(set(pairs.values())) != len(pairs)):
        raise ContractError("Invalid subject projection")
    known = set(original_iris) | set(mapping_iris) | {
        str(s) for cls in (OWL.NamedIndividual, SKOS.Concept)
        for s in ontology.subjects(RDF.type, cls) if isinstance(s, URIRef)
    }
    shared = (pn - ps) & (gn - gs) & known
    # In the scoring algorithms, individuals are kept separate from
    # class/property terms. Use fresh, deterministic graph-local tokens.
    pmap, gmap = {}, {}
    for i, (p, g) in enumerate(sorted(pairs.items())):
        pmap[p] = gmap[g] = URIRef(f"urn:kgc:alignment:pair:{i}")
    for i, iri in enumerate(sorted(shared)):
        pmap[iri] = gmap[iri] = URIRef(f"urn:kgc:alignment:external:{i}")
    for side, nodes, mapping in (("candidate", pn, pmap), ("reference", gn, gmap)):
        for i, iri in enumerate(sorted(nodes - mapping.keys())):
            mapping[iri] = URIRef(f"urn:kgc:alignment:{side}:{i}")

    def rewrite(graph, mapping):
        result = Graph()
        for s, p, o in graph:
            result.add((mapping[str(s)] if isinstance(s, URIRef) else s, p,
                        mapping[str(o)] if p != RDF.type and isinstance(o, URIRef) else o))
        if len(result) != len(graph):
            raise ContractError("Graph renaming changed the assertion denominator")
        return result

    p, g = rewrite(predicted, pmap), rewrite(reference, gmap)
    scope = {
        "scope": "full graph denominators; evidence-only identity matching; provisional",
        "subject_pairs": len(pairs),
        "entity_tokens": {"candidate": {k: str(v) for k, v in sorted(pmap.items())},
                          "reference": {k: str(v) for k, v in sorted(gmap.items())}},
        "shared_grounded_object_only_iris": sorted(shared),
        "shared_mapping_object_iris": sorted(shared & set(mapping_iris)),
        "candidate": {"assertions": len(predicted), "uri_entities": len(pn),
                      "uri_subjects": len(ps), "unmatched_uri_entities": len(pn) - len(pairs) - len(shared)},
        "reference": {"assertions": len(reference), "uri_entities": len(gn),
                      "uri_subjects": len(gs), "unmatched_uri_entities": len(gn) - len(pairs) - len(shared)},
        "limitations": [
            "Unmatched means no established correspondence, not necessarily incorrect or absent.",
            "Duplicate, colliding, ambiguous and unsupported identities are not credited without isolated evidence.",
            "Shared object-only URI equality is allowed only for ontology named individuals/concepts, original source URI cells or verified explicit object emissions on both sides.",
            "Blank nodes remain graph-local; no blank-node isomorphism or owl:sameAs alignment.",
            "Scores are operational evidence diagnostics, not certified bounds on unrestricted semantic equivalence.",
            "SA3 uses restricted entailment, and SA4 entity union depends on established correspondence."
        ],
    }
    return p, g, scope


def full_values(metric, result):
    return {k.replace("aligned_", "evidence_full_", 1): v for k, v in values(metric, result).items()}


def score_full(metric, predicted, reference, ontology, *, predicted_consistency="unverified"):
    return score_scoped(metric, predicted, reference, ontology, {},
                        predicted_consistency=predicted_consistency)
