from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pandas as pd
from rdflib import Graph
from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie, expand_iri_template
from kgc_eval.blinkg_adapter.validation import MappingValidationError
from kgc_eval.evaluation.exact import evaluate_exact, precision_recall_f1


BlinkgMetrics = dict[str, dict[str, int | float | None]]

MAPPING_COLUMNS = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
                   "Subject Generation", "Join", "Datatype", "Language Annotations", "Function Name", "Function Output"]
TERM_COLUMNS = ["Ontology Property", "Entity Class", "Related Entity Class", "Datatype"]


class BlinkgEvaluationError(RuntimeError):
    """Raised when BLINKG evaluation cannot be executed."""


def load_mapping_table(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()

    try:
        if suffix in {".csv", ".tsv"}:
            frame = pd.read_csv(path, sep="\t" if suffix == ".tsv" else None,
                                engine="python", dtype=str, keep_default_na=False, encoding="utf-8-sig")
        elif suffix in {".xlsx", ".xls"}:
            frame = pd.read_excel(path, dtype=str, keep_default_na=False)
        else:
            raise BlinkgEvaluationError(f"Unsupported mapping table format: {path}")
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise BlinkgEvaluationError(f"Could not read mapping table {path}: {exc}") from exc
    frame.columns = [str(c).strip() for c in frame.columns]
    if "Data Reference" not in frame.columns or frame.columns.duplicated().any():
        raise BlinkgEvaluationError(f"{path}: expected unique mapping headers including 'Data Reference'.")
    # Supported compiler extension; legacy SA1/CN1/CM1 retain their original projection.
    unknown = set(frame.columns) - set(MAPPING_COLUMNS) - {"Object Term Type"}
    if unknown:
        raise BlinkgEvaluationError(f"{path}: unknown mapping column(s): {sorted(unknown)}")
    return frame.reindex(columns=MAPPING_COLUMNS, fill_value="").fillna("").map(lambda v: str(v).strip())


FUNCTION_OUTPUT_NORMALIZATION = "enum-iri-json-object-v1"


def normalize_function_output(name: str, value: str) -> str:
    """Canonicalize only unambiguous supported enum codebooks for SA1.

    Never reinterpret a code, change an IRI, normalize an unknown function,
    or hide malformed or duplicate-key JSON. Mapping files remain unchanged.
    """
    if name not in {"kgc:enumIRI", "https://example.org/kgc/function/enumIRI"}:
        return value

    def unique_keys(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = item
        return result

    try:
        parsed = json.loads(value, object_pairs_hook=unique_keys)
        if not isinstance(parsed, dict) or not parsed:
            return value
        for iri in parsed.values():
            if not isinstance(iri, str):
                return value
            parts = urlsplit(iri)
            if parts.scheme not in {"http", "https"} or not parts.netloc or any(c.isspace() for c in iri):
                return value
        return json.dumps(parsed, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (ValueError, RecursionError):
        return value


def normalize_mapping_table(frame: pd.DataFrame, ontology: Graph, extra_prefixes: dict | None = None) -> pd.DataFrame:
    namespaces = {str(p): str(ns) for p, ns in ontology.namespaces()
                  if p and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", str(p))}
    prefixes = build_prefix_registry(extra_prefixes={**namespaces, **(extra_prefixes or {})})
    normalized = frame.copy()
    for col in TERM_COLUMNS + ["Subject Generation"]:
        def normalize(value):
            if not value:
                return ""
            try:
                return expand_iri_template(value, prefixes) if col == "Subject Generation" else expand_curie(value, prefixes, field_name=col)
            except MappingValidationError:
                # Invalid predictions still count as predictions, rather than
                # being silently removed. Validity is evaluated separately.
                return value
        normalized[col] = normalized[col].map(normalize)
    normalized["Function Output"] = [normalize_function_output(name, value)
                                     for name, value in zip(normalized["Function Name"], normalized["Function Output"])]
    return normalized


def load_ontology(path: Path | None, ontology_dir: Path | None = None) -> Graph:
    graph = Graph()

    paths = []
    if path is not None:
        paths.append(path)
    if ontology_dir is not None:
        if not ontology_dir.is_dir():
            raise BlinkgEvaluationError(f"Ontology directory does not exist: {ontology_dir}")
        paths.extend(sorted(p for p in ontology_dir.rglob("*")
                            if p.is_file() and p.suffix.lower() in {".ttl", ".nt", ".n3", ".rdf", ".owl", ".xml"}))
    for source in dict.fromkeys(paths):
        if not source.is_file():
            raise BlinkgEvaluationError(f"Ontology file does not exist: {source}")
        try:
            graph.parse(str(source))
        except Exception as exc:
            raise BlinkgEvaluationError(f"Could not parse ontology {source}: {exc}") from exc
    return graph


def evaluate_mapping_tables(
    predictions_path: Path,
    gold_path: Path,
    *,
    ontology_path: Path | None = None,
    ontology_dir: Path | None = None,
    threshold: float = 0.8,
    threshold_per_column: dict[str, float] | None = None,
    evaluator: Callable[..., BlinkgMetrics] | None = None,
    mode: str = "raw",
    extra_prefixes: dict[str, str] | None = None,
    similarity_backend: str = "lexical",
    diagnostics: dict | None = None,
) -> BlinkgMetrics:
    """
    Evaluate a predicted BLINKG-style mapping table against a gold table.

    The default raw mode uses benchmark-owned exact one-to-one matching.
    blinkg-sim explicitly selects upstream BLINKG similarity and its alignment.
    The injected evaluator remains available for wrapper tests.
    """
    predictions = load_mapping_table(predictions_path)
    gold = load_mapping_table(gold_path)
    ontology = load_ontology(ontology_path, ontology_dir)
    if mode not in {"raw", "blinkg-sim", "sim", "hierraw", "hiersim"}:
        raise BlinkgEvaluationError(f"Unknown matching mode: {mode}")
    if not 0 <= threshold <= 1 or any(not 0 <= t <= 1 for t in (threshold_per_column or {}).values()):
        raise BlinkgEvaluationError("Similarity thresholds must be between 0 and 1.")
    predictions = normalize_mapping_table(predictions, ontology, extra_prefixes)
    gold = normalize_mapping_table(gold, ontology, extra_prefixes)
    if evaluator is None and mode == "raw":
        return evaluate_exact(predictions, gold)
    if evaluator is None and mode in {"sim", "hierraw", "hiersim"}:
        from kgc_eval.evaluation.semantic import evaluate_semantic
        try:
            return evaluate_semantic(predictions, gold, ontology, mode=mode,
                                     threshold=threshold, threshold_per_column=threshold_per_column,
                                     similarity_backend=similarity_backend,
                                     diagnostics=diagnostics)
        except ValueError as exc:
            raise BlinkgEvaluationError(str(exc)) from exc
    if evaluator is None and (predictions.empty or gold.empty):
        # Upstream row alignment cannot handle an empty side. There is no
        # similarity to evaluate; exact unmatched-cell accounting is sufficient.
        return evaluate_exact(predictions, gold)

    if evaluator is None:
        try:
            from blinkg import evaluate as blinkg_evaluate
        except (ImportError, OSError) as exc:
            raise BlinkgEvaluationError(
                "BLINKG could not initialize. See the optional BLINKG instructions in README.md. "
                "Its similarity mode also needs the "
                "all-mpnet-base-v2 model available locally or downloadable. "
            ) from exc

        evaluator = blinkg_evaluate

    try:
        return evaluator(predictions, gold, ontology, threshold=threshold,
                         threshold_per_column=threshold_per_column)
    except Exception as exc:
        raise BlinkgEvaluationError(f"BLINKG evaluation failed: {exc}") from exc


def macro_average(metrics: BlinkgMetrics) -> dict[str, float | None]:
    """
    Compute simple macro averages over columns with defined scores.
    """
    out: dict[str, float | None] = {}

    for key in ("precision", "recall", "f1"):
        values = [
            float(column_metrics[key])
            for column_metrics in metrics.values()
            if column_metrics.get(key) is not None
        ]
        out[key] = sum(values) / len(values) if values else None

    return out


def micro_average(metrics: BlinkgMetrics) -> dict[str, float | None]:
    """
    Compute global micro precision/recall/F1 from summed TP/FP/FN.
    """
    tp = sum(m.get("TP") or 0 for m in metrics.values())
    fp = sum(m.get("FP") or 0 for m in metrics.values())
    fn = sum(m.get("FN") or 0 for m in metrics.values())

    return precision_recall_f1(tp, fp, fn)


def summarize_metrics(metrics: BlinkgMetrics) -> dict[str, Any]:
    return {
        "columns": metrics,
        "macro": macro_average(metrics),
        "micro": micro_average(metrics),
    }


def write_metrics_json(path: Path, summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
