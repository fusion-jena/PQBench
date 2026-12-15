"""Lower a restricted multi-parent association join to standard RML joins.

An RML rr:RefObjectMap references *one* parent TriplesMap. A BLINKG mapping
row may instead express conjunctions to several source tables, e.g.:

  junction.csv person_id = person.csv id and
  junction.csv sport_id = sport.csv id

When Related Entity Class identifies exactly one parent source (sport.csv),
the other conditions act as existence constraints. We check *all* foreign-key
constraints via a non-destructive semijoin over source rows, and also retain
target-parent conditions in a standard RML parent join.

The accepted syntax is intentionally narrow. Ambiguous target classes or
different child sources are rejected instead of guessing a graph meaning.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pandas as pd

from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import (
    MappingValidationError,
    parse_source_join_conditions,
)


def _named_sources(mapping: pd.DataFrame) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for _, row in mapping.iterrows():
        cls = str(row.get("Entity Class", "")).strip()
        raw = str(row.get("Data Reference", "")).strip()
        if not cls or not raw:
            continue
        try:
            ref = parse_data_reference(raw)
        except ValueError:
            continue
        result[cls].add(ref.source)
    return dict(result)


def _match_existing_parents(
    child: pd.DataFrame,
    parent: pd.DataFrame,
    conditions: list[dict[str, str]],
    *,
    child_source: str,
    parent_source: str,
) -> pd.DataFrame:
    left_cols = [item["child"] for item in conditions]
    right_cols = [item["parent"] for item in conditions]
    missing_child = sorted(set(left_cols) - set(child.columns))
    missing_parent = sorted(set(right_cols) - set(parent.columns))
    if missing_child or missing_parent:
        raise MappingValidationError(
            f"Unsupported association join {child_source} -> {parent_source}: "
            f"missing child columns {missing_child}, parent columns {missing_parent}"
        )
    # Match compound keys as tuples; checking each column independently would
    # incorrectly accept rows where the key values occur on different records.
    parent_keys = {
        tuple(values)
        for values in parent.loc[:, right_cols].itertuples(index=False, name=None)
        if all(value != "" for value in values)
    }
    mask = [
        all(value != "" for value in values) and tuple(values) in parent_keys
        for values in child.loc[:, left_cols].itertuples(index=False, name=None)
    ]
    return child.loc[mask].copy()


def lower_multisource_joins(
    mapping: pd.DataFrame,
    source_paths: list[Path],
    *,
    working_dir: Path | None,
) -> tuple[pd.DataFrame, list[Path], list[dict[str, object]]]:
    """Return mapping and working sources with all association joins prevalidated.

    Only mappings whose Related Entity Class resolves to a *unique* named
    parent source are supported. All parent existence conditions are checked
    by filtering the association source. All original inputs remain intact.
    """
    mapping = mapping.copy()
    registry = {p.name: p for p in source_paths}
    # Preserve legacy column=column joins for a single logical source.
    # A missing source qualifier is only unambiguous with one input source.
    default_source = next(iter(registry)) if len(registry) == 1 else None
    class_sources = _named_sources(mapping)
    # Group constraints by child source so multiple relation rows over the
    # same association source apply as an intersection.
    filters: dict[str, list[tuple[str, list[dict[str, str]], int]]] = defaultdict(list)
    provenance: list[dict[str, object]] = []
    for row_number, row in mapping.iterrows():
        raw = str(row.get("Join", "")).strip()
        if not raw:
            continue
        conditions = parse_source_join_conditions(raw, default_source=default_source)
        by_parent: dict[str, list[dict[str, str]]] = defaultdict(list)
        for item in conditions:
            by_parent[item["parent_source"]].append(item)
        if len(by_parent) <= 1:
            continue
        child_sources = {item["child_source"] for item in conditions}
        if len(child_sources) != 1:
            raise MappingValidationError(
                f"Row {row_number + 2}: association conditions use different child sources: "
                f"{sorted(child_sources)}"
            )
        child_source = next(iter(child_sources))
        target_class = str(row.get("Related Entity Class", "")).strip()
        candidates = sorted(set(by_parent) & class_sources.get(target_class, set()))
        if len(candidates) != 1:
            raise MappingValidationError(
                f"Row {row_number + 2}: cannot uniquely identify parent source for "
                f"Related Entity Class {target_class!r}; candidate sources: {candidates}"
            )
        target_source = candidates[0]
        if child_source not in registry or any(name not in registry for name in by_parent):
            raise MappingValidationError(
                f"Row {row_number + 2}: association join refers to unknown source"
            )
        if any(registry[name].suffix.lower() != ".csv" for name in {child_source, *by_parent}):
            raise MappingValidationError(
                f"Row {row_number + 2}: multi-parent join lowering supports CSV sources only"
            )
        # Replace only the in-memory Join expression. RML sees the target
        # sport parent; the person-parent existence test is enforced in CSV.
        mapping.at[row_number, "Join"] = " and ".join(
            f"{item['child_source']} {item['child']} = "
            f"{item['parent_source']} {item['parent']}"
            for item in by_parent[target_source]
        )
        auxiliary = {name: list(items) for name, items in by_parent.items() if name != target_source}
        # Filter on *all* parents, including the target parent. The RML
        # parentTriplesMap join also checks the target, but doing it here keeps
        # the generated association CSV faithful to both foreign-key tests
        # and removes dangling target IDs from diagnostic working files.
        for name, items in by_parent.items():
            filters[child_source].append((name, list(items), int(row_number) + 2))
        provenance.append({
            "mapping_row": int(row_number) + 2,
            "operation": "association_semijoin",
            "association_source": child_source,
            "target_class": target_class,
            "target_parent_source": target_source,
            "retained_target_conditions": by_parent[target_source],
            "enforced_existence_conditions": auxiliary,
            "enforced_target_existence_conditions": list(by_parent[target_source]),
        })

    if not filters:
        return mapping, source_paths, provenance
    if working_dir is None:
        raise MappingValidationError(
            "Multi-parent association joins require a working_dir for source filtering."
        )

    working_dir = Path(working_dir)
    working_dir.mkdir(parents=True, exist_ok=True)
    output_paths = []
    for path in source_paths:
        if path.name not in filters:
            output_paths.append(path)
            continue
        child = pd.read_csv(path, dtype=str, keep_default_na=False)
        for other_name, conditions, row_no in filters[path.name]:
            parent = pd.read_csv(registry[other_name], dtype=str, keep_default_na=False)
            child = _match_existing_parents(
                child, parent, conditions,
                child_source=path.name, parent_source=other_name,
            )
        target = working_dir / path.name
        if target.resolve() == path.resolve():
            raise MappingValidationError(f"Refusing to overwrite original source: {path}")
        child.to_csv(target, index=False)
        output_paths.append(target)
    return mapping, output_paths, provenance
