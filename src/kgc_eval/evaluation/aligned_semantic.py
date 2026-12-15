"""Conditional SA2-SA4 diagnostics over a verified one-to-one subject projection.

These are not the manuscript's full-graph metrics. Unaligned endpoints and
object-only IRIs are excluded symmetrically and coverage is always retained.
"""
from __future__ import annotations

from rdflib import Graph, URIRef, Literal, RDF

from kgc_eval.benchmark_contracts import ContractError
from kgc_eval.evaluation.assertions import evaluate_assertions
from kgc_eval.evaluation.entailment import evaluate_entailment
from kgc_eval.evaluation.neighborhoods import evaluate_neighborhoods


def projected_graph(graph: Graph, allowed: set[str]) -> Graph:
    """Keep explicit assertions whose entity endpoints all belong to the scope.

    Type objects are schema terms, not entity endpoints. Literal values and
    predicate/class IRIs remain unchanged. Unknown external object IRIs and
    blank nodes are excluded rather than automatically matched by lexical IRI.
    """
    result = Graph()
    for s, p, o in graph:
        if not isinstance(s, URIRef) or str(s) not in allowed:
            continue
        if p == RDF.type or isinstance(o, Literal) or (
                isinstance(o, URIRef) and str(o) in allowed):
            result.add((s, p, o))
    return result


def scope_graphs(predicted: Graph, reference: Graph, pairs: dict[str, str]):
    """Validate projected IDs and report the amount of graph evidence omitted."""
    p_subjects = {str(s) for s in predicted.subjects() if isinstance(s, URIRef)}
    r_subjects = {str(s) for s in reference.subjects() if isinstance(s, URIRef)}
    p_ids, r_ids = set(pairs), set(pairs.values())
    if (len(r_ids) != len(p_ids) or not p_ids <= p_subjects or not r_ids <= r_subjects):
        raise ContractError("Alignment projection is not an injective observed-subject mapping")
    p, r = projected_graph(predicted, p_ids), projected_graph(reference, r_ids)

    def counts(full, retained, subjects, selected):
        return {
            "full_assertions": len(full),
            "retained_assertions": len(retained),
            "excluded_assertions": len(full) - len(retained),
            "assertion_coverage": len(retained) / len(full) if full else None,
            "full_uri_subjects": len(subjects),
            "aligned_uri_subjects": len(selected),
            "subject_coverage": len(selected) / len(subjects) if subjects else None,
            "retained_type_assertions": sum(1 for _ in retained.triples((None, RDF.type, None))),
        }
    return p, r, {
        "scope": "aligned induced assertion subgraphs; conditional diagnostics only",
        "pairs": len(pairs),
        "candidate": counts(predicted, p, p_subjects, p_ids),
        "reference": counts(reference, r, r_subjects, r_ids),
        "excluded": "All assertions with unaligned entity endpoints, including blank nodes and object-only IRIs.",
        "limitations": [
            "Missing entities, duplicates, collisions, and ambiguous identities are outside this score scope.",
            "Identical IRI spelling alone is not alignment evidence.",
            "SA3 closure is computed on the restricted subgraphs, not the original full graphs.",
            "SA4 neighborhoods are induced by the alignment scope, not complete local neighborhoods.",
            "Conditional scores are not full-graph semantic accuracy and must not be used alone to rank submissions.",
        ],
    }


def score_scoped(metric: str, predicted: Graph, reference: Graph, ontology: Graph,
                 pairs: dict[str, str], *, predicted_consistency: str = "unverified") -> dict:
    if metric == "SA2":
        return evaluate_assertions(predicted, reference, ontology, entity_alignments=pairs)
    if metric == "SA3":
        return evaluate_entailment(predicted, reference, ontology, entity_alignments=pairs,
                                   predicted_consistency=predicted_consistency)
    if metric == "SA4":
        return evaluate_neighborhoods(predicted, reference, ontology, entity_alignments=pairs)
    raise ValueError(f"Unknown semantic metric {metric}")


def values(metric: str, result: dict):
    if metric == "SA2":
        return {f"aligned_{mode}_{aggregate}": result["modes"][mode][aggregate]["f1"]
                for mode in ("raw", "hier") for aggregate in ("micro", "macro")}
    if metric == "SA3":
        return {"aligned_restricted": result["f1"]}
    if metric == "SA4":
        return {f"aligned_{mode}": result["modes"][mode]["score"] for mode in ("raw", "hier")}
    raise ValueError(f"Unknown semantic metric {metric}")
