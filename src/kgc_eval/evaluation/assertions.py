"""SA2: raw and named-hierarchy assertion accuracy for materialized RDF graphs.

Entity correspondence is based on identical IRIs or explicit pred->gold links.
Blank nodes remain scoped to their original graphs; no entailment is applied.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF
from scipy.optimize import linear_sum_assignment

from kgc_eval.evaluation.semantic import OntologyVocabulary


class AssertionEvaluationError(ValueError):
    """Invalid assertion input or alignment configuration."""


def load_entity_alignments(path: Path | None) -> dict[str, str]:
    """Load injective alignment from CSV/TSV columns predicted,gold."""
    if path is None:
        return {}
    if path.suffix.lower() not in {".csv", ".tsv"}:
        raise AssertionEvaluationError("Entity alignments must be CSV or TSV.")
    try:
        frame = pd.read_csv(path, sep="\t" if path.suffix.lower() == ".tsv" else None,
                            engine="python", dtype=str, keep_default_na=False,
                            encoding="utf-8-sig")
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise AssertionEvaluationError(f"Cannot read alignment file {path}: {exc}") from exc
    frame.columns = [str(col).strip() for col in frame.columns]
    if set(frame.columns) != {"predicted", "gold"} or len(frame.columns) != 2:
        raise AssertionEvaluationError("Alignment table must have exactly predicted,gold headers.")
    mapping: dict[str, str] = {}
    targets: set[str] = set()
    for predicted, gold in frame[["predicted", "gold"]].itertuples(index=False, name=None):
        predicted, gold = predicted.strip(), gold.strip()
        if not (predicted.startswith(("http://", "https://", "urn:")) and
                gold.startswith(("http://", "https://", "urn:"))):
            raise AssertionEvaluationError("Entity alignment IRIs must be absolute HTTP(S) or URN values.")
        if any(char.isspace() for char in predicted + gold):
            raise AssertionEvaluationError("Entity alignment IRIs must not contain whitespace.")
        if predicted in mapping or gold in targets:
            raise AssertionEvaluationError("Entity alignments must be one-to-one (no duplicate source or target).")
        mapping[predicted] = gold
        targets.add(gold)
    return mapping


def _entity_ids(graph: Graph) -> set[str]:
    """Only individual IDs, never predicates or rdf:type class objects."""
    values: set[str] = set()
    for subject, predicate, obj in graph:
        if isinstance(subject, URIRef):
            values.add(str(subject))
        if predicate != RDF.type and isinstance(obj, URIRef):
            values.add(str(obj))
    return values


def _check_alignments(pred: Graph, mapping: dict[str, str]) -> None:
    """Reject target collisions, including mapped vs identity-aligned IDs."""
    if len(set(mapping.values())) != len(mapping):
        raise AssertionEvaluationError("Two predicted entities cannot map to one reference entity.")
    canonical: dict[str, str] = {}
    for entity in sorted(_entity_ids(pred)):
        target = mapping.get(entity, entity)
        if target in canonical and canonical[target] != entity:
            raise AssertionEvaluationError(
                f"Entity alignment collision: {canonical[target]} and {entity} both map to {target}"
            )
        canonical[target] = entity


def _node_key(node, side: str, alignment: dict[str, str]):
    if isinstance(node, URIRef):
        iri = str(node)
        return ("entity", alignment.get(iri, iri) if side == "pred" else iri)
    if isinstance(node, BNode):
        return ("blank", side, str(node))
    if isinstance(node, Literal):
        return ("literal", str(node), str(node.datatype or ""), node.language or "")
    return ("unknown", side, str(node))


def _assertion_groups(graph: Graph, side: str, alignment: dict[str, str]):
    types: dict[tuple, list[str]] = defaultdict(list)
    properties: dict[tuple, list[str]] = defaultdict(list)
    blanks = 0
    for subject, predicate, obj in graph:
        if isinstance(subject, BNode) or isinstance(obj, BNode):
            blanks += 1
        subject_id = _node_key(subject, side, alignment)
        if predicate == RDF.type:
            class_id = str(obj) if isinstance(obj, URIRef) else f"@{side}:{obj.n3()}"
            types[subject_id].append(class_id)
        else:
            object_id = _node_key(obj, side, alignment)
            properties[(subject_id, object_id)].append(str(predicate))
    return types, properties, blanks


def _property_kinds(term: str, ontology: Graph, vocabulary: OntologyVocabulary) -> set[str]:
    """Compatibility wrapper for the shared vocabulary guard."""
    return set(vocabulary.property_kinds(term))


def _score(predicted_term: str, gold_term: str, *, mode: str,
           kind: str, vocab: OntologyVocabulary, ontology: Graph,
           ancestor_penalty: float, descendant_penalty: float) -> float:
    if predicted_term == gold_term:
        return 1.0
    if mode == "raw":
        return 0.0
    return vocab.hierarchy_score(
        predicted_term, gold_term, kind, ancestor_penalty, descendant_penalty
    )


def _match_groups(pred_groups: dict, gold_groups: dict, *, mode: str,
                  kind: str, vocab: OntologyVocabulary, ontology: Graph,
                  ancestor_penalty: float, descendant_penalty: float) -> dict:
    n_pred = sum(map(len, pred_groups.values()))
    n_gold = sum(map(len, gold_groups.values()))
    tp = 0.0
    matched_assertions = 0
    aligned_groups = 0
    for key in pred_groups.keys() & gold_groups.keys():
        predicted = sorted(pred_groups[key])
        gold = sorted(gold_groups[key])
        if not predicted or not gold:
            continue
        aligned_groups += 1
        weights = np.array([
            [_score(a, b, mode=mode, kind=kind, vocab=vocab, ontology=ontology,
                    ancestor_penalty=ancestor_penalty,
                    descendant_penalty=descendant_penalty) for b in gold]
            for a in predicted
        ], dtype=float)
        pred_ids, gold_ids = linear_sum_assignment(weights, maximize=True)
        for i, j in zip(pred_ids, gold_ids):
            value = float(weights[i, j])
            if value > 0:
                tp += value
                matched_assertions += 1
    fp = n_pred - tp
    fn = n_gold - tp
    return {
        "TP": tp, "FP": fp, "FN": fn,
        "predicted_assertions": n_pred, "reference_assertions": n_gold,
        "positive_matches": matched_assertions, "aligned_groups": aligned_groups,
        "precision": tp / n_pred if n_pred else None,
        "recall": tp / n_gold if n_gold else None,
        "f1": 2 * tp / (n_pred + n_gold) if n_pred + n_gold else None,
    }


def _aggregate(metrics: dict[str, dict]) -> dict:
    tp = sum(m["TP"] for m in metrics.values())
    npred = sum(m["predicted_assertions"] for m in metrics.values())
    ngold = sum(m["reference_assertions"] for m in metrics.values())
    return {
        "micro": {
            "TP": tp, "FP": npred - tp, "FN": ngold - tp,
            "precision": tp / npred if npred else None,
            "recall": tp / ngold if ngold else None,
            "f1": 2 * tp / (npred + ngold) if npred + ngold else None,
        },
        "macro": {
            name: sum(values) / len(values) if values else None
            for name in ("precision", "recall", "f1")
            for values in [[m[name] for m in metrics.values() if m[name] is not None]]
        },
    }


def evaluate_assertions(
    predicted: Graph,
    gold: Graph,
    ontology: Graph,
    *,
    entity_alignments: dict[str, str] | None = None,
    ancestor_penalty: float = 1.0,
    descendant_penalty: float = 2.0,
) -> dict:
    """Compute raw and hierarchy-aware SA2 over explicit RDF assertions only."""
    if not ontology:
        raise AssertionEvaluationError(
            "SA2 requires a nonempty target ontology graph for hierarchy scoring."
        )
    if not 0 <= ancestor_penalty < descendant_penalty:
        raise AssertionEvaluationError("Require 0 <= ancestor_penalty < descendant_penalty.")
    alignment = entity_alignments or {}
    _check_alignments(predicted, alignment)
    vocab = OntologyVocabulary(ontology)
    pred_types, pred_props, pred_blanks = _assertion_groups(predicted, "pred", alignment)
    gold_types, gold_props, gold_blanks = _assertion_groups(gold, "gold", {})
    modes: dict[str, dict] = {}
    for mode in ("raw", "hier"):
        criteria = {
            "cinsttype": _match_groups(
                pred_types, gold_types, mode=mode, kind="class", vocab=vocab,
                ontology=ontology, ancestor_penalty=ancestor_penalty,
                descendant_penalty=descendant_penalty,
            ),
            "cinstprop": _match_groups(
                pred_props, gold_props, mode=mode, kind="property", vocab=vocab,
                ontology=ontology, ancestor_penalty=ancestor_penalty,
                descendant_penalty=descendant_penalty,
            ),
        }
        modes[mode] = {"criteria": criteria, **_aggregate(criteria)}
    return {
        "metric": "SA2", "report_version": 1,
        "scope": "Explicit RDF type and property assertions, not entailed assertions (SA3).",
        "entity_alignment": {
            "strategy": "identical entity IRIs plus optional explicit injective predicted-to-gold URI mappings",
            "explicit_pairs": len(alignment),
            "blank_nodes": "not aligned across the two RDF graphs; their assertions count as unmatched",
            "predicted_blank_node_assertions": pred_blanks,
            "gold_blank_node_assertions": gold_blanks,
        },
        "scoring": {
            "raw": "Identical class/property term IRIs within aligned structural contexts.",
            "hier": "Named subclass/subproperty hierarchy and equivalence-based partial credit; excludes incompatible known property kinds.",
            "ancestor_penalty": ancestor_penalty,
            "descendant_penalty": descendant_penalty,
            "matched_assertions": "Maximum-weight one-to-one assignment within each subject or subject-object group.",
            "unmatched": "Unmatched or partially matched assertions contribute FP/FN; predicted assertions cannot reuse references.",
        },
        "modes": modes,
    }
