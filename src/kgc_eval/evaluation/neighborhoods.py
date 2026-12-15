"""SA4: entity-centered one-hop neighborhood semantic accuracy.

SAm4 = mean_e F1_m(N_pred(e), N_reference(e)), m in {raw, hier}.
The entity universe includes aligned entities and predicted/reference-only
entities; unmatched entities receive zero. One-hop neighborhoods include
outgoing rdf:type assertions plus all incoming/outgoing property assertions.

Assertion alignment and hierarchy weights deliberately reuse SA2 to ensure
that SA2 vs SA4 differences arise from entity-level macro-aggregation.
"""
from __future__ import annotations

from collections import defaultdict

from rdflib import BNode, Graph, URIRef
from rdflib.namespace import RDF

from kgc_eval.evaluation.assertions import (
    AssertionEvaluationError,
    _aggregate,
    _assertion_groups,
    _check_alignments,
    _match_groups,
    _node_key,
)
from kgc_eval.evaluation.semantic import OntologyVocabulary


def _entities_and_neighborhoods(
    graph: Graph, side: str, alignments: dict[str, str],
) -> tuple[dict[tuple, str], dict[tuple, dict[str, dict]]]:
    """Index neighborhoods without scanning the RDF graph for every entity.

    Canonicalized entity keys are compatible with SA2's assertion groups.
    Literal objects and rdf:type *objects* are not treated as entities.
    Blank nodes are counted but remain graph-local and cannot be matched by
    coincidentally sharing the same serialized blank-node identifier.
    """
    types, properties, _ = _assertion_groups(graph, side, alignments)
    entities: dict[tuple, str] = {}
    neighborhoods: dict[tuple, dict[str, dict]] = defaultdict(
        lambda: {"types": {}, "properties": {}}
    )

    def register(node):
        if not isinstance(node, (URIRef, BNode)):
            return None
        key = _node_key(node, side, alignments)
        if key not in entities:
            entities[key] = str(node) if isinstance(node, URIRef) else f"_:{node}"
        return key

    # Scan once to collect *actual* entity subjects and non-rdf:type objects.
    for subject, predicate, obj in graph:
        register(subject)
        if predicate != RDF.type:
            register(obj)

    for key, assertions in types.items():
        if key in entities:
            neighborhoods[key]["types"][key] = assertions

    for key, assertions in properties.items():
        subject, obj = key
        # A self-loop appears just once in a given entity's neighborhood.
        for entity in {subject, obj} & entities.keys():
            neighborhoods[entity]["properties"][key] = assertions

    return entities, neighborhoods


def _empty_neighborhood() -> dict[str, dict]:
    return {"types": {}, "properties": {}}


def _entity_id(key: tuple) -> str:
    if key[0] == "entity":
        return key[1]
    if key[0] == "blank":
        return f"_:{key[1]}:{key[2]}"
    return repr(key)


def _score_neighborhood(
    predicted: dict[str, dict],
    reference: dict[str, dict],
    *,
    mode: str,
    vocab: OntologyVocabulary,
    ontology: Graph,
    ancestor_penalty: float,
    descendant_penalty: float,
) -> tuple[dict, dict]:
    criteria = {
        "cinsttype": _match_groups(
            predicted["types"], reference["types"],
            mode=mode, kind="class", vocab=vocab, ontology=ontology,
            ancestor_penalty=ancestor_penalty,
            descendant_penalty=descendant_penalty,
        ),
        "cinstprop": _match_groups(
            predicted["properties"], reference["properties"],
            mode=mode, kind="property", vocab=vocab, ontology=ontology,
            ancestor_penalty=ancestor_penalty,
            descendant_penalty=descendant_penalty,
        ),
    }
    return _aggregate(criteria)["micro"], criteria


def evaluate_neighborhoods(
    predicted: Graph,
    gold: Graph,
    ontology: Graph,
    *,
    entity_alignments: dict[str, str] | None = None,
    ancestor_penalty: float = 1.0,
    descendant_penalty: float = 2.0,
    details_limit: int = 50,
) -> dict:
    """Compute SA4_raw and SA4_hier for all local RDF entity neighborhoods.

    Entity E is the union of canonicalized predicted and reference entities,
    including URI subjects, URI property objects and graph-scoped blank nodes.
    RDF class objects and literal values are never neighborhood centers.
    """
    if not ontology:
        raise AssertionEvaluationError("SA4 requires a nonempty target ontology.")
    if not 0 <= ancestor_penalty < descendant_penalty:
        raise AssertionEvaluationError(
            "Require 0 <= ancestor_penalty < descendant_penalty."
        )
    if details_limit < 0:
        raise AssertionEvaluationError("details_limit must be nonnegative.")

    alignment = entity_alignments or {}
    _check_alignments(predicted, alignment)
    vocab = OntologyVocabulary(ontology)
    p_entities, p_neighborhoods = _entities_and_neighborhoods(
        predicted, "pred", alignment
    )
    g_entities, g_neighborhoods = _entities_and_neighborhoods(gold, "gold", {})

    predicted_keys = set(p_entities)
    gold_keys = set(g_entities)
    universe = sorted(predicted_keys | gold_keys)
    matched = predicted_keys & gold_keys
    predicted_only = predicted_keys - gold_keys
    reference_only = gold_keys - predicted_keys
    modes: dict[str, dict] = {}

    for mode in ("raw", "hier"):
        scores: list[float] = []
        per_entity: list[dict] = []

        for key in universe:
            is_matched = key in matched
            predicted_local = p_neighborhoods.get(key, _empty_neighborhood())
            reference_local = g_neighborhoods.get(key, _empty_neighborhood())
            micro, criteria = _score_neighborhood(
                predicted_local, reference_local,
                mode=mode, vocab=vocab, ontology=ontology,
                ancestor_penalty=ancestor_penalty,
                descendant_penalty=descendant_penalty,
            )

            # The manuscript explicitly defines zero for unmatched entities.
            local_f1 = micro["f1"] if is_matched else 0.0
            if local_f1 is None:  # Defensive: an entity should have an edge.
                local_f1 = 0.0
            scores.append(local_f1)
            per_entity.append({
                "entity": _entity_id(key),
                "status": (
                    "matched" if is_matched else
                    "predicted_only" if key in predicted_only else "reference_only"
                ),
                "predicted_iri": p_entities.get(key),
                "reference_iri": g_entities.get(key),
                "f1": local_f1,
                "precision": micro["precision"],
                "recall": micro["recall"],
                "TP": micro["TP"],
                "FP": micro["FP"],
                "FN": micro["FN"],
                "predicted_assertions": (
                    criteria["cinsttype"]["predicted_assertions"]
                    + criteria["cinstprop"]["predicted_assertions"]
                ),
                "reference_assertions": (
                    criteria["cinsttype"]["reference_assertions"]
                    + criteria["cinstprop"]["reference_assertions"]
                ),
            })

        modes[mode] = {
            "score": sum(scores) / len(scores) if scores else None,
            "entities_scored": len(universe),
            "entity_f1_sum": sum(scores),
            "per_entity": per_entity[:details_limit],
            "per_entity_truncated": max(0, len(per_entity) - details_limit),
        }

    return {
        "metric": "SA4",
        "report_version": 1,
        "scope": (
            "One-hop incoming/outgoing explicit rdf:type and property "
            "assertions, with equal weight for every entity in the union."
        ),
        "entity_alignment": {
            "strategy": (
                "Identity for matching IRIs, optionally overridden by "
                "injective predicted-to-reference IRI alignments."
            ),
            "explicit_pairs": len(alignment),
            "blank_nodes": (
                "Graph-local and unmatched across graphs; included as "
                "unmatched neighborhood centers."
            ),
        },
        "entity_counts": {
            "union": len(universe),
            "matched": len(matched),
            "predicted_only": len(predicted_only),
            "reference_only": len(reference_only),
            "predicted_total": len(predicted_keys),
            "reference_total": len(gold_keys),
        },
        "scoring": {
            "raw": "Exact class/property IRI agreement in aligned local contexts.",
            "hier": "SA2 named hierarchy/equivalence partial credit per local assertion.",
            "assignment": "SA2 maximum-weight one-to-one assertion alignment.",
            "aggregation": "Unweighted macro-mean of neighborhood F1 across union of entities.",
            "incoming_and_outgoing": (
                "Every property edge belongs to its URI/blank-node subject's "
                "and object's neighborhoods; self-loop counted once per entity."
            ),
            "unmatched_entities": "Local F1 forced to zero.",
            "ancestor_penalty": ancestor_penalty,
            "descendant_penalty": descendant_penalty,
            "undefined": "Empty entity union produces null SA4 scores.",
        },
        "modes": modes,
    }
