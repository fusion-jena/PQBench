"""SA3: directed entailment-aware accuracy for materialized RDF graphs.

Manuscript: P=|{t in TP : KG + O entails t}|/|TP|;
            R=|{t in TG : KP + O entails t}|/|TG|.
This prototype uses named RDFS/OWL-equivalence consequences only. D3 has not
yet verified full reasoner coverage or KG consistency; scores are provisional.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS

from kgc_eval.evaluation.assertions import AssertionEvaluationError, _check_alignments
from kgc_eval.evaluation.semantic import OntologyVocabulary

NodeKey = tuple[str, ...]
Assertion = tuple


def _node_key(node: Any, side: str, mappings: dict[str, str]) -> NodeKey:
    if isinstance(node, URIRef):
        iri = str(node)
        return ("iri", mappings.get(iri, iri) if side == "predicted" else iri)
    if isinstance(node, BNode):
        return ("bnode", side, str(node))
    if isinstance(node, Literal):
        return ("literal", str(node), str(node.datatype or ""), node.language or "")
    return ("other", side, str(node))


def _explicit_assertions(graph: Graph, side: str, mappings: dict[str, str]) -> set[Assertion]:
    assertions: set[Assertion] = set()
    for subject, predicate, obj in graph:
        s = _node_key(subject, side, mappings)
        if predicate == RDF.type:
            assertions.add(("type", s, str(obj)))
        else:
            assertions.add(("property", s, str(predicate), _node_key(obj, side, mappings)))
    return assertions


@dataclass
class RestrictedEntailment:
    ontology: Graph
    vocab: OntologyVocabulary

    def __post_init__(self) -> None:
        # Equivalent terms share a component; each member is an entailment.
        self._aliases: dict[str, dict[str, set[str]]] = {}
        for kind in ("class", "property"):
            by_root: dict[str, set[str]] = defaultdict(set)
            for iri, component in self.vocab.component[kind].items():
                by_root[component].add(iri)
            self._aliases[kind] = by_root
        self._term_cache: dict[tuple[str, str], frozenset[str]] = {}
        self._domain: dict[str, set[str]] = defaultdict(set)
        self._range: dict[str, set[str]] = defaultdict(set)
        for p, cls in self.ontology.subject_objects(RDFS.domain):
            if isinstance(p, URIRef) and isinstance(cls, URIRef):
                self._domain[str(p)].add(str(cls))
        for p, cls in self.ontology.subject_objects(RDFS.range):
            if isinstance(p, URIRef) and isinstance(cls, URIRef):
                self._range[str(p)].add(str(cls))

    def super_terms(self, kind: str, term: str) -> frozenset[str]:
        key = (kind, term)
        if key in self._term_cache:
            return self._term_cache[key]
        component = self.vocab.component[kind].get(term)
        if component is None:
            result = frozenset({term})
        else:
            roots = {component, *self.vocab._ancestors(kind, component)}
            result = frozenset(
                alias for root in roots for alias in self._aliases[kind].get(root, ())
            )
        self._term_cache[key] = result
        return result

    def closure(self, assertions: set[Assertion]) -> set[Assertion]:
        """Materialize supported named ontology consequences of ABox assertions."""
        inferred: set[Assertion] = set()
        inferred_types: set[tuple[NodeKey, str]] = set()
        for assertion in assertions:
            if assertion[0] == "type":
                _, subject, cls = assertion
                inferred_types.add((subject, cls))
            else:
                _, subject, prop, obj = assertion
                for super_prop in self.super_terms("property", prop):
                    inferred.add(("property", subject, super_prop, obj))
                    for cls in self._domain.get(super_prop, ()):
                        inferred_types.add((subject, cls))
                    if obj[0] in {"iri", "bnode"}:
                        for cls in self._range.get(super_prop, ()):
                            inferred_types.add((obj, cls))
        for subject, cls in inferred_types:
            for super_cls in self.super_terms("class", cls):
                inferred.add(("type", subject, super_cls))
        return inferred


def _prf(entailed_pred: int, total_pred: int, entailed_gold: int, total_gold: int) -> dict:
    p = entailed_pred / total_pred if total_pred else None
    r = entailed_gold / total_gold if total_gold else None
    f1 = 2 * p * r / (p + r) if p is not None and r is not None and p + r else (
        0.0 if total_pred or total_gold else None
    )
    return {
        "predicted_assertions": total_pred,
        "reference_assertions": total_gold,
        "entailed_predicted_assertions": entailed_pred,
        "entailed_reference_assertions": entailed_gold,
        "precision": p,
        "recall": r,
        "f1": f1,
    }


def evaluate_entailment(
    predicted: Graph,
    gold: Graph,
    ontology: Graph,
    *,
    entity_alignments: dict[str, str] | None = None,
    predicted_consistency: str = "unverified",
    examples_limit: int = 10,
) -> dict:
    """Compute provisional directed SA3, with an externally reported inconsistency guard.

    'consistent' and 'inconsistent' are *caller-supplied*. This function does
    not validate logical consistency or claim full D3 reasoning coverage.
    """
    if predicted_consistency not in {"unverified", "consistent", "inconsistent"}:
        raise AssertionEvaluationError(
            "predicted_consistency must be unverified, consistent, or inconsistent"
        )
    if not 0 <= examples_limit <= 100:
        raise AssertionEvaluationError("examples_limit must be between 0 and 100")
    if not ontology:
        raise AssertionEvaluationError("SA3 requires a nonempty target ontology")
    alignment = entity_alignments or {}
    _check_alignments(predicted, alignment)
    predicted_assertions = _explicit_assertions(predicted, "predicted", alignment)
    gold_assertions = _explicit_assertions(gold, "reference", {})
    entailment = RestrictedEntailment(ontology, OntologyVocabulary(ontology))
    closure_gold = entailment.closure(gold_assertions)
    closure_pred = entailment.closure(predicted_assertions)

    supported_predictions = predicted_assertions & closure_gold
    supported_gold = gold_assertions & closure_pred
    if predicted_consistency == "inconsistent":
        supported_predictions = set()
        supported_gold = set()

    def subset(kind: str) -> dict:
        p = {t for t in predicted_assertions if t[0] == kind}
        g = {t for t in gold_assertions if t[0] == kind}
        return _prf(len(p & supported_predictions), len(p),
                    len(g & supported_gold), len(g))

    scores = _prf(len(supported_predictions), len(predicted_assertions),
                  len(supported_gold), len(gold_assertions))
    if predicted_consistency == "inconsistent":
        # The paper defines a zero score for logically inconsistent predictions.
        scores.update(precision=0.0, recall=0.0, f1=0.0)

    missed_prediction = sorted(predicted_assertions - supported_predictions, key=str)
    missed_gold = sorted(gold_assertions - supported_gold, key=str)
    return {
        "metric": "SA3",
        "report_version": 1,
        "score_status": ("zero_due_to_reported_inconsistency"
                         if predicted_consistency == "inconsistent"
                         else "provisional_restricted_entailment"),
        "predicted_consistency": {
            "status": predicted_consistency,
            "source": "caller-supplied; not independently verified",
            "complete_reasoning_coverage_verified": False,
        },
        "reasoning_regime": {
            "name": "local_named_RDFS_plus_OWL_named_equivalence",
            "entailments": [
                "rdfs:subClassOf", "rdfs:subPropertyOf",
                "owl:equivalentClass", "owl:equivalentProperty",
                "rdfs:domain", "rdfs:range (resource objects)",
            ],
            "limitations": [
                "Not the full D3 reasoner regime: OWL EL/DL restrictions, inverse/symmetric/transitive properties, property chains and owl:sameAs are not supported.",
                "Does not independently detect logical inconsistency. An inconsistent prediction must be identified using a separately verified reasoner.",
                "Only explicit RDF type/property assertions are in scoring denominators; ontology assertions are context rather than evaluated targets.",
                "Blank nodes are graph-scoped and not automatically aligned.",
            ],
        },
        "alignment": {
            "strategy": "identical IRIs or injective predicted-to-reference alignments; blank nodes are graph-local",
            "explicit_pairs": len(alignment),
        },
        "precision": scores["precision"],
        "recall": scores["recall"],
        "f1": scores["f1"],
        "counts": {key: val for key, val in scores.items()
                   if key not in {"precision", "recall", "f1"}},
        "diagnostics": {
            "cinsttype": subset("type"),
            "cinstprop": subset("property"),
            "predicted_closure_size": len(closure_pred),
            "reference_closure_size": len(closure_gold),
            "unentailed_predicted_examples": [
                str(t) for t in missed_prediction[:examples_limit]
            ],
            "unentailed_reference_examples": [
                str(t) for t in missed_gold[:examples_limit]
            ],
        },
    }
