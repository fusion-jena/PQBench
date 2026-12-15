from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from kgc_eval.blinkg_adapter.references import parse_data_reference, parse_source_field


TEMPLATE_VAR_RE = re.compile(r"\{([^{}]+)\}")


class MappingValidationError(ValueError):
    """Raised when a BLINKG mapping table cannot be compiled safely."""


def clean_cell(value: Any) -> str | None:
    if value is None:
        return None
    if pd.isna(value):
        return None
    text = str(value).strip()
    return text if text else None


def extract_template_variables(template: str) -> set[str]:
    return {match.strip() for match in TEMPLATE_VAR_RE.findall(template) if match.strip()}


def parse_join_conditions(raw_join: str | None) -> list[dict[str, str]]:
    """Parse legacy/unqualified join syntax into child/parent strings."""
    join = clean_cell(raw_join)
    if not join:
        return []

    if join.startswith("{") or join.startswith("["):
        try:
            parsed = json.loads(join)
        except json.JSONDecodeError as exc:
            raise MappingValidationError(f"Invalid JSON join condition: {join!r}") from exc

        items = parsed if isinstance(parsed, list) else [parsed]
        out: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict) or "child" not in item or "parent" not in item:
                raise MappingValidationError(f"Invalid JSON join condition: {item!r}")
            child = str(item["child"]).strip()
            parent = str(item["parent"]).strip()
            if not child or not parent:
                raise MappingValidationError(f"Join condition has empty child or parent: {item!r}")
            out.append({"child": child, "parent": parent})
        return out

    if "child:" in join and "parent:" in join:
        parts = [p.strip() for p in re.split(r"[;,]", join) if p.strip()]
        data: dict[str, str] = {}
        for part in parts:
            if ":" not in part:
                raise MappingValidationError(f"Invalid named join segment: {part!r}")
            key, value = part.split(":", 1)
            data[key.strip()] = value.strip()
        if "child" not in data or "parent" not in data:
            raise MappingValidationError(f"Named join must contain child and parent: {join!r}")
        return [{"child": data["child"], "parent": data["parent"]}]

    out: list[dict[str, str]] = []
    for segment in [s.strip() for s in re.split(r"\s+and\s+|;", join, flags=re.IGNORECASE) if s.strip()]:
        parts = re.split(r"\s*(?:==|=|->)\s*", segment, maxsplit=1)
        if len(parts) != 2:
            raise MappingValidationError(
                f"Could not parse join condition {segment!r}. "
                "Use child=parent, child==parent, child->parent, child:...,parent:..., or JSON."
            )
        child, parent = parts[0].strip(), parts[1].strip()
        if not child or not parent:
            raise MappingValidationError(f"Join condition has empty child or parent: {segment!r}")
        out.append({"child": child, "parent": parent})
    return out


def parse_source_join_conditions(
    raw_join: str | None,
    *,
    default_source: str | None = None,
) -> list[dict[str, str]]:
    """Parse BLINKG joins and retain source identity for both sides."""
    conditions = parse_join_conditions(raw_join)
    out: list[dict[str, str]] = []
    for condition in conditions:
        try:
            child = parse_source_field(condition["child"], default_source=default_source)
            parent = parse_source_field(condition["parent"], default_source=default_source)
        except ValueError as exc:
            raise MappingValidationError(str(exc)) from exc
        out.append(
            {
                "child_source": child.source,
                "child": child.reference,
                "parent_source": parent.source,
                "parent": parent.reference,
            }
        )
    return out


def load_source_columns(source_path: Path) -> set[str]:
    suffix = source_path.suffix.lower()
    if suffix == ".csv":
        return set(pd.read_csv(source_path, nrows=0).columns)
    if suffix == ".tsv":
        return set(pd.read_csv(source_path, sep="\t", nrows=0).columns)
    raise MappingValidationError(
        f"Source/header validation currently supports CSV and TSV only, got: {source_path}"
    )


def build_source_registry(source_paths: list[Path]) -> dict[str, Path]:
    registry: dict[str, Path] = {}
    for source_path in source_paths:
        key = source_path.name
        if key in registry and registry[key].resolve() != source_path.resolve():
            raise MappingValidationError(f"Duplicate source filename in source set: {key}")
        registry[key] = source_path
    return registry


def validate_source_references(
    mapping_df: pd.DataFrame,
    source_paths: list[Path],
    *,
    data_reference_column: str = "Data Reference",
    subject_generation_column: str = "Subject Generation",
) -> None:
    """Validate source-qualified references, subject variables, and joins."""
    registry = build_source_registry(source_paths)
    default_source = next(iter(registry)) if len(registry) == 1 else None
    columns_by_source = {name: load_source_columns(path) for name, path in registry.items()}
    errors: list[str] = []

    for row_index, row in mapping_df.iterrows():
        display_row = row_index + 2
        data_ref_raw = clean_cell(row.get(data_reference_column))
        row_source: str | None = None

        if data_ref_raw:
            try:
                data_ref = parse_data_reference(data_ref_raw, default_source=default_source)
                row_source = data_ref.source
                if data_ref.source not in registry:
                    errors.append(f"Row {display_row}: unknown source {data_ref.source!r}.")
                elif data_ref.kind == "reference" and data_ref.value not in columns_by_source[data_ref.source]:
                    errors.append(
                        f"Row {display_row}: Data Reference {data_ref.value!r} does not exist in "
                        f"{data_ref.source!r} columns {sorted(columns_by_source[data_ref.source])}."
                    )
            except ValueError as exc:
                errors.append(f"Row {display_row}: {exc}")

        join_raw = clean_cell(row.get("Join"))
        if join_raw:
            if not clean_cell(row.get("Related Entity Class")):
                errors.append(
                    f"Row {display_row}: Join is present, but Related Entity Class is empty. "
                    "A join needs an entity-valued object."
                )
            else:
                try:
                    joins = parse_source_join_conditions(join_raw, default_source=row_source or default_source)
                    if joins and row_source is None:
                        row_source = joins[0]["child_source"]
                    for condition in joins:
                        for side in ("child", "parent"):
                            source = condition[f"{side}_source"]
                            reference = condition[side]
                            if source not in registry:
                                errors.append(f"Row {display_row}: unknown {side} source {source!r}.")
                            elif reference not in columns_by_source[source]:
                                errors.append(
                                    f"Row {display_row}: Join {side} column {reference!r} does not exist "
                                    f"in {source!r}."
                                )
                except MappingValidationError as exc:
                    errors.append(f"Row {display_row}: {exc}")

        subject_generation = clean_cell(row.get(subject_generation_column))
        if subject_generation and row_source:
            if row_source in columns_by_source:
                for variable in sorted(extract_template_variables(subject_generation)):
                    if variable not in columns_by_source[row_source]:
                        errors.append(
                            f"Row {display_row}: Subject Generation variable {{{variable}}} does not exist "
                            f"in {row_source!r} columns {sorted(columns_by_source[row_source])}."
                        )
        elif subject_generation and not row_source and len(registry) > 1:
            errors.append(
                f"Row {display_row}: cannot determine logical source for Subject Generation "
                f"{subject_generation!r}; use a source-qualified Data Reference or Join."
            )

    if errors:
        raise MappingValidationError("\n".join(errors))


def validate_join_references(mapping_df: pd.DataFrame, source_path: Path) -> None:
    """Backward-compatible single-source wrapper used by older callers/tests."""
    validate_source_references(mapping_df, [source_path])
