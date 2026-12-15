"""Gold-independent relaxed SV1 over the same applicable checks as raw SV1.

Only unresolved plain ontology labels and column names in an exactly known
source can receive lexical credit. No candidate mapping is rewritten.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
from rdflib import Graph, URIRef
from rdflib.namespace import RDFS, SKOS

from kgc_eval.blinkg_adapter.ontology_validation import OntologyIndex
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import build_source_registry, load_source_columns
from kgc_eval.evaluation.semantic import _lexical_form, _similarity


def unique_best(query: str, candidates: dict[str, tuple[str, ...]], threshold: float):
    if not query or not candidates:
        return None, 0.0, "no eligible candidate"
    scores = {term: max((_similarity(query, label) for label in labels), default=0.0)
              for term, labels in candidates.items()}
    best = max(scores.values())
    winners = sorted(term for term, score in scores.items() if abs(score - best) <= 1e-12)
    if best < threshold or best <= 0:
        return None, best, "below threshold"
    if len(winners) != 1:
        return None, best, "ambiguous best match"
    return winners[0], best, "unique best match"


def similarity_sv1_report(raw: pd.DataFrame, sources: list[Path], index: OntologyIndex,
                          ontology: Graph, *, threshold: float = 0.8) -> pd.DataFrame:
    if not 0 <= threshold <= 1:
        raise ValueError("SV1 threshold must be between 0 and 1")
    registry = build_source_registry(sources)
    default = next(iter(registry)) if len(registry) == 1 else None
    columns = {name: load_source_columns(path) for name, path in registry.items()}
    terms = {"SV-class": index.classes, "SV-prop": index.properties}
    vocab = {}
    for kind, iris in terms.items():
        vocab[kind] = {}
        for iri in iris:
            labels = {_lexical_form(iri)}
            for predicate in (RDFS.label, SKOS.prefLabel, SKOS.altLabel):
                labels.update(" ".join(str(v).lower().split())
                              for v in ontology.objects(URIRef(iri), predicate))
            vocab[kind][iri] = tuple(sorted(labels - {""}))
    result = raw.copy(deep=True)
    result["Raw Status"] = raw["Status"]
    result["Similarity Match"] = ""
    result["Similarity Score"] = None
    result["Similarity Decision"] = "raw pass"
    for i, row in raw.iterrows():
        if row["Status"] == "pass":
            continue
        criterion, value = row["Criterion ID"], str(row["Value"]).strip()
        candidates = {}
        query = ""
        if criterion in terms:
            # Explicit IRI/CURIE choices (including wrong-kind terms and unknown
            # prefixes) are not treated as spelling mistakes in a plain label.
            if any(c in value for c in ":/#<>\\"):
                result.at[i, "Similarity Decision"] = "explicit identifier; exact only"
                continue
            query, candidates = _lexical_form(value), vocab[criterion]
        elif criterion == "SV-src":
            try:
                ref = parse_data_reference(value, default_source=default)
            except ValueError:
                result.at[i, "Similarity Decision"] = "unparseable source reference"
                continue
            if ref.kind != "reference" or ref.source not in columns:
                result.at[i, "Similarity Decision"] = "source identity or constant syntax not relaxed"
                continue
            query = _lexical_form(ref.value)
            candidates = {c: (_lexical_form(c),) for c in columns[ref.source]}
        else:
            result.at[i, "Similarity Decision"] = "criterion remains exact only"
            continue
        match, score, decision = unique_best(query, candidates, threshold)
        result.at[i, "Similarity Score"] = score
        result.at[i, "Similarity Decision"] = decision
        if match is not None:
            result.at[i, "Status"] = "pass"
            result.at[i, "Similarity Match"] = match
    return result
