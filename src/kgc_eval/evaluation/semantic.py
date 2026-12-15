"""Reference-based SA1 semantic scoring with conservative lexical and hierarchy modes.

No semantic correspondence is inferred from an invalid *existing* ontology URI.
Unresolved labels only receive credit if the gold term is their unique best
candidate in the supplied, typed ontology vocabulary and clears the threshold.
"""
from __future__ import annotations

from collections import defaultdict, deque
from functools import lru_cache
import re

import pandas as pd
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS

from kgc_eval.evaluation.exact import align_mapping_rows

HIERARCHY_COLUMNS = {
    "Entity Class": "class",
    "Related Entity Class": "class",
    "Ontology Property": "property",
}
TERM_COLUMNS = set(HIERARCHY_COLUMNS)
LABEL_PREDICATES = (RDFS.label, SKOS.prefLabel, SKOS.altLabel)


def _uri(node: object) -> str | None:
    return str(node) if isinstance(node, URIRef) else None


def _lexical_form(value: str) -> str:
    """Human-readable fragment from a term, CURIE, or unresolved label."""
    short = re.split(r"[/#:]", value.strip().strip("<>"))[-1]
    short = re.sub(r"([a-z])([A-Z])", r"\1 \2", short)
    short = re.sub(r"[_-]+", " ", short)
    return " ".join(short.lower().split())


@lru_cache(maxsize=250000)
def _similarity(a: str, b: str) -> float:
    """Normalized Levenshtein similarity; deterministic and offline."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(current[-1] + 1, previous[j] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return max(0.0, 1.0 - previous[-1] / len(a))


class OntologyVocabulary:
    """Typed named ontology terms and hierarchy over the supplied RDF graph.

    Only explicitly available named axioms are used; there is no OWL reasoning.
    EquivalentClass/EquivalentProperty terms are collapsed to a common node.
    """

    def __init__(self, ontology: Graph) -> None:
        classes: set[str] = set()
        properties: set[str] = set()
        parent_edges: dict[str, set[tuple[str, str]]] = {
            "class": set(), "property": set(),
        }
        equivalents: dict[str, set[tuple[str, str]]] = {
            "class": set(), "property": set(),
        }
        for kind, target, declarations in (
            ("class", classes, (OWL.Class, RDFS.Class)),
            ("property", properties, (RDF.Property, OWL.ObjectProperty,
                                     OWL.DatatypeProperty, OWL.AnnotationProperty)),
        ):
            for declared in declarations:
                target.update(filter(None, (_uri(x) for x in ontology.subjects(RDF.type, declared))))
            hierarchy = RDFS.subClassOf if kind == "class" else RDFS.subPropertyOf
            equiv = OWL.equivalentClass if kind == "class" else OWL.equivalentProperty
            for child, parent in ontology.subject_objects(hierarchy):
                if _uri(child) and _uri(parent):
                    parent_edges[kind].add((str(child), str(parent)))
                    target.update((str(child), str(parent)))
            for a, b in ontology.subject_objects(equiv):
                if _uri(a) and _uri(b):
                    equivalents[kind].add((str(a), str(b)))
                    target.update((str(a), str(b)))

        for predicate in (RDFS.domain, RDFS.range):
            properties.update(filter(None, (_uri(s) for s in ontology.subjects(predicate, None))))

        self.terms = {"class": frozenset(classes), "property": frozenset(properties)}
        self.declared_property_kinds = {
            term: frozenset(name for cls,name in (
                (OWL.ObjectProperty,"object"), (OWL.DatatypeProperty,"datatype"),
                (OWL.AnnotationProperty,"annotation"))
                if (URIRef(term),RDF.type,cls) in ontology)
            for term in properties
        }
        self.labels: dict[str, tuple[str, ...]] = {}
        self.verbalizations: dict[str, tuple[str, ...]] = {}
        for term in classes | properties:
            labels = {_lexical_form(term)}
            labels.update(
                " ".join(str(obj).lower().split())
                for p in LABEL_PREDICATES for obj in ontology.objects(URIRef(term), p)
                if isinstance(obj, Literal) and str(obj).strip()
            )
            self.labels[term] = tuple(sorted(labels - {""}))
            self.verbalizations[term] = tuple(sorted({
                " ".join(str(obj).lower().split())
                for obj in ontology.objects(URIRef(term), RDFS.comment)
                if isinstance(obj, Literal) and str(obj).strip()
            }))

        self.component: dict[str, dict[str, str]] = {}
        self.parents: dict[str, dict[str, frozenset[str]]] = {}
        for kind, terms in self.terms.items():
            leaders = {term: term for term in terms}

            def find(term: str) -> str:
                while leaders[term] != term:
                    leaders[term] = leaders[leaders[term]]
                    term = leaders[term]
                return term

            for a, b in sorted(equivalents[kind]):
                ra, rb = find(a), find(b)
                if ra != rb:
                    leaders[max(ra, rb)] = min(ra, rb)

            component = {term: find(term) for term in terms}
            parents: dict[str, set[str]] = defaultdict(set)
            for child, parent in parent_edges[kind]:
                c, p = component[child], component[parent]
                if c != p:
                    parents[c].add(p)
            self.component[kind] = component
            self.parents[kind] = {k: frozenset(v) for k, v in parents.items()}

    @lru_cache(maxsize=100000)
    def _ancestors(self, kind: str, term: str) -> dict[str, int]:
        """Shortest upward paths, excluding reflexivity."""
        seen: dict[str, int] = {}
        queue = deque([(term, 0)])
        while queue:
            node, dist = queue.popleft()
            for parent in self.parents[kind].get(node, ()):
                if parent not in seen or dist + 1 < seen[parent]:
                    seen[parent] = dist + 1
                    queue.append((parent, dist + 1))
        return seen

    @lru_cache(maxsize=100000)
    def _depth(self, kind: str, term: str) -> int:
        """Shortest distance to an observed root; zero for a root or isolated term."""
        pending = deque([(term, 0)])
        visited = {term}
        while pending:
            node, dist = pending.popleft()
            parents = self.parents[kind].get(node, ())
            if not parents:
                return dist
            for parent in parents:
                if parent not in visited:
                    visited.add(parent)
                    pending.append((parent, dist + 1))
        return 0  # The supplied named hierarchy is cyclic with no observed root.

    @lru_cache(maxsize=100000)
    def property_kinds(self, term: str) -> frozenset[str]:
        """Shared GTFS assertion-scoring rule: prefer local declarations."""
        components = self.component["property"]
        if term not in components:
            return frozenset()
        root = components[term]
        own = frozenset(k for t,leader in components.items() if leader == root
                        for k in self.declared_property_kinds[t])
        if own:
            return own
        ancestors = self._ancestors("property", root)
        return frozenset(k for t,leader in components.items() if leader in ancestors
                         for k in self.declared_property_kinds[t])

    def hierarchy_score(self, prediction: str, gold: str, kind: str,
                        ancestor_penalty: float, descendant_penalty: float) -> float:
        if prediction == gold:
            return 1.0
        comp = self.component[kind]
        if prediction not in comp or gold not in comp:
            return 0.0
        if kind == "property":
            pk, gk = self.property_kinds(prediction), self.property_kinds(gold)
            if (len(pk) > 1 or len(gk) > 1 or
                    (pk and gk and pk.isdisjoint(gk))):
                return 0.0
        a, g = comp[prediction], comp[gold]
        if a == g:
            return 1.0
        gold_ancestors = self._ancestors(kind, g)
        predicted_ancestors = self._ancestors(kind, a)
        if a in gold_ancestors:
            dist, lam = gold_ancestors[a], ancestor_penalty
        elif g in predicted_ancestors:
            dist, lam = predicted_ancestors[g], descendant_penalty
        else:
            return 0.0
        delta = dist / max(1, self._depth(kind, g))
        return 1.0 / (1.0 + lam * delta)

    @lru_cache(maxsize=10000)
    def closest_term(self, prediction: str, kind: str) -> tuple[str | None, float]:
        """Return a term only when it uniquely maximizes lexical similarity.

        Labels of equivalent ontology IRIs are distinct candidates for the guard;
        ambiguous top-scoring IRI candidates yield no winner.
        """
        lexical = _lexical_form(prediction)
        if not lexical:
            return None, 0.0
        top = 0.0
        winners: list[str] = []
        for term in sorted(self.terms[kind]):
            candidate_score = max(
                (_similarity(lexical, label) for label in self.labels[term]),
                default=0.0,
            )
            if candidate_score > top + 1e-12:
                top, winners = candidate_score, [term]
            elif candidate_score > 0 and abs(candidate_score - top) <= 1e-12:
                winners.append(term)
        return (winners[0] if len(winners) == 1 else None), top

    def resolve_plain_label(self, prediction: str, kind: str, resolver=None):
        """Gold-independent retrieval with the production identifier guard."""
        if any(prediction in terms for terms in self.terms.values()):
            return None, 0.0, "explicit_known_identifier"
        if any(c in prediction for c in ":/#<>\\"):
            return None, 0.0, "explicit_unresolved_identifier"
        winner, score = (resolver.closest_term(prediction, kind)
                         if resolver is not None else self.closest_term(prediction, kind))
        return winner, score, "unique_best" if winner is not None else "no_unique_best"

    def guarded_score(self, prediction: str, gold: str, kind: str,
                      threshold: float, resolver=None) -> float:
        if prediction == gold:
            return 1.0
        if gold not in self.terms[kind]:
            return 0.0
        winner, score, _ = self.resolve_plain_label(prediction, kind, resolver)
        return float(winner == gold and score >= threshold)


def _weighted_prf(tp: float, fp: float, fn: float) -> dict:
    return {
        "TP": tp, "FP": fp, "FN": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
    }


def evaluate_semantic(
    predictions: pd.DataFrame,
    gold: pd.DataFrame,
    ontology: Graph,
    *,
    mode: str,
    threshold: float = 0.8,
    threshold_per_column: dict[str, float] | None = None,
    ancestor_penalty: float = 1.0,
    descendant_penalty: float = 2.0,
    similarity_backend: str = "lexical",
    embedding_encoder=None,
    diagnostics: dict | None = None,
) -> dict:
    """Scores aligned cells; unmatched cells remain FP or FN, never free credit.

    The sim modes only perform guarded fuzzy matching for ontology term labels.
    Non-ontology mapping components are conservatively exact-only.
    """
    if mode not in {"sim", "hierraw", "hiersim"}:
        raise ValueError(f"Unsupported SA1 semantic mode: {mode}")
    if not ontology:
        raise ValueError(f"Mode {mode} requires a nonempty --ontology RDF graph.")
    if not (0 <= threshold <= 1):
        raise ValueError("Similarity threshold must be between 0 and 1.")
    if not (0 <= ancestor_penalty < descendant_penalty):
        raise ValueError("Require 0 <= ancestor_penalty < descendant_penalty.")
    if similarity_backend not in {"lexical", "embedding"}:
        raise ValueError("Similarity backend must be lexical or embedding.")
    vocab = OntologyVocabulary(ontology)
    resolver = None
    if similarity_backend == "embedding" and mode in {"sim", "hiersim"}:
        from kgc_eval.evaluation.embedding_similarity import EmbeddingTermResolver
        resolver = EmbeddingTermResolver(vocab, encoder=embedding_encoder)
    pairs = align_mapping_rows(predictions, gold)
    results = {}
    for index, column in enumerate(gold.columns):
        tp = fp = fn = 0.0
        for p, g in pairs:
            a, b = p[index], g[index]
            if not a and not b:
                continue
            score = float(bool(a) and a == b)
            if a and b and score == 0 and column in HIERARCHY_COLUMNS:
                kind = HIERARCHY_COLUMNS[column]
                if mode in ("hierraw", "hiersim"):
                    score = vocab.hierarchy_score(a, b, kind, ancestor_penalty, descendant_penalty)
                if not score and mode in ("sim", "hiersim"):
                    score = vocab.guarded_score(a, b, kind,
                                                (threshold_per_column or {}).get(column, threshold), resolver=resolver)
            tp += score
            fp += float(bool(a)) - score
            fn += float(bool(b)) - score
        results[column] = _weighted_prf(tp, fp, fn)
    if diagnostics is not None:
        diagnostics.update(resolver.diagnostics() if resolver is not None else {
            "model_encode_called": False,
            "encode_calls": 0,
            "texts_encoded": 0,
            "fuzzy_queries_processed": 0,
            "reason": "No embedding resolver selected (lexical or hierarchy-only mode)",
        })
    return results
