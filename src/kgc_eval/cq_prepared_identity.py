"""Lossless source-to-prepared-row alignment for candidate KG IRI templates.

This is a provenance utility, not an alternative source oracle. Gold answers
use original source columns; this module only aligns candidate IRIs that were
minted from declared, prepared source columns with original source identities.

It deliberately rejects ambiguous row matching, silent row drops, template
collisions and undeclared derived columns. The original CSV remains untouched.
"""
from __future__ import annotations

from collections import Counter
import csv
import json
from pathlib import Path

from kgc_eval import cq_shared as shared


class PreparationIdentityError(ValueError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PreparationIdentityError(message)


def _csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        _require(bool(reader.fieldnames), f"Missing CSV header: {path}")
        columns = list(reader.fieldnames)
        _require(len(columns) == len(set(columns)),
                 f"Duplicate CSV columns: {path}")
        rows = list(reader)
    return columns, rows


def declared_normalization(manifest: Path, original_file: str) -> dict:
    """Return unique, explicitly declared integer/IRI preparation metadata."""
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    matches = [
        op for op in data.get("operations", [])
        if op.get("operation") == "normalize_integer"
        and Path(op.get("input", "")).name == original_file
    ]
    _require(len(matches) == 1,
             f"Missing or ambiguous normalize_integer provenance for {original_file}")
    op = matches[0]
    _require(bool(op.get("integer_column")) and bool(op.get("iri_column"))
             and bool(op.get("column")) and op.get("output"),
             "Prepared-source IRI normalization is incompletely declared")
    _require(op.get("unique_key") and op["column"] in op["unique_key"],
             "Preparation must declare a source identity containing its source column")
    return op


def original_to_prepared_identity_lookup(
    original_csv: Path,
    prepared_csv: Path,
    *,
    template: str,
    identity_columns: list[str],
    manifest: Path,
) -> tuple[dict[str, tuple[str, ...]], dict]:
    """Align prepared candidate RDF IRIs with unmodified original identities.

    Joins original to prepared rows on the complete ORIGINAL row signature.
    This is intentionally stricter than joining on one FK or row position: it
    protects against reordering, duplicate source events and information loss.
    """
    source_columns, original = _csv(original_csv)
    prepared_columns, prepared = _csv(prepared_csv)
    op = declared_normalization(manifest, Path(original_csv).name)
    _require(Path(op["output"]).name == Path(prepared_csv).name,
             "Prepared filename differs from the declared normalization output")
    _require(set(source_columns) <= set(prepared_columns),
             "Prepared source dropped original source columns")
    _require(set(identity_columns) <= set(source_columns),
             "Identity columns must originate in the original source")
    template_columns = set(shared.TEMPLATE.findall(template))
    _require(template_columns <= set(prepared_columns),
             "Candidate IRI template references missing prepared columns")
    _require(op["iri_column"] in template_columns,
             "Candidate IRI template must use the explicitly declared derived IRI column")
    _require(set(op["unique_key"]) <= set(source_columns),
             "Normalization unique key must be present in original source")
    _require(len(original) == len(prepared),
             "Prepared source must retain exactly the original row count")

    def signature(row: dict[str, str]) -> tuple[str, ...]:
        return tuple(row[col] for col in source_columns)

    source_signatures = Counter(signature(row) for row in original)
    prepared_signatures = Counter(signature(row) for row in prepared)
    _require(source_signatures == prepared_signatures,
             "Prepared source rows do not exactly preserve original CSV rows")
    _require(all(n == 1 for n in source_signatures.values()),
             "Duplicate original rows cannot be aligned uniquely to prepared events")

    originals_by_signature = {signature(row): row for row in original}
    lookup: dict[str, tuple[str, ...]] = {}
    source_identities: set[tuple[str, ...]] = set()
    imputed = 0
    for row in prepared:
        original_row = originals_by_signature[signature(row)]
        identity = tuple(original_row[column] for column in identity_columns)
        _require(identity not in source_identities,
                 "Original composite source identity is not unique")
        source_identities.add(identity)
        _require(all(v != "" for v in (row[column] for column in template_columns)),
                 "Prepared IRI template has a blank required component")
        if not original_row[op["column"]].strip():
            _require(row[op["integer_column"]] != "" and
                     row[op["iri_column"]] != "",
                     "Declared missing sequence imputation was not materialized")
            imputed += 1
        value = shared.TEMPLATE.sub(lambda m: row[m.group(1)], template)
        shared.iri(value)
        _require(value not in lookup,
                 "Candidate IRI template collides for two source events")
        lookup[value] = identity

    return lookup, {
        "status": "aligned",
        "original_rows": len(original),
        "prepared_rows": len(prepared),
        "aligned_iri_count": len(lookup),
        "original_identity_columns": identity_columns,
        "template_variables": sorted(template_columns),
        "declared_preparation": op["operation"],
        "declared_iri_column": op["iri_column"],
        "declared_integer_column": op["integer_column"],
        "source_rows_with_missing_original_sequence": imputed,
        "source_oracle_mutated": False,
        "strategy": "unique_complete_original_row_signature_to_prepared_row",
    }
