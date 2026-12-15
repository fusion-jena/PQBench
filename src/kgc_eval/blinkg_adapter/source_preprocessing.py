"""Explicit, deterministic source preprocessing for a restricted BLINKG expression.

The original mapping and CSV files are never modified. Supported syntax:
    concat(file.csv ColumnA, file.csv ColumnB[, ...])

The legacy BLINKG Scenario 1 examples use a single space as separator
(e.g. "Sue Jones"). We implement that *documented fixture-specific
convention*, rather than pretending this represents arbitrary FnO functions.
Unsupported expressions raise instead of silently creating incorrect RDF.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pandas as pd

from kgc_eval.blinkg_adapter.references import parse_source_field
from kgc_eval.blinkg_adapter.validation import MappingValidationError

_CONCAT = re.compile(r"^concat\s*\((.*)\)$", flags=re.IGNORECASE | re.DOTALL)


def prepare_source_expressions(
    mapping: pd.DataFrame,
    source_paths: list[Path],
    *,
    working_dir: Path | None,
) -> tuple[pd.DataFrame, list[Path], list[dict[str, object]]]:
    """Replace supported Data Reference expressions with derived CSV columns.

    Returns the modified *in-memory* mapping, source paths, and provenance.
    No output files are written if no concat expressions occur.
    """
    mapping = mapping.copy()
    registry = {source.name: source for source in source_paths}
    transformations: dict[str, dict[str, tuple[str, ...]]] = {}
    provenance: list[dict[str, object]] = []

    for idx, row in mapping.iterrows():
        raw = str(row.get("Data Reference", "")).strip()
        if not raw.lower().startswith("concat("):
            continue
        match = _CONCAT.fullmatch(raw)
        if match is None:
            raise MappingValidationError(f"Row {idx + 2}: malformed concat expression: {raw!r}")
        arguments = [value.strip() for value in match.group(1).split(",")]
        if len(arguments) < 2 or any(not arg for arg in arguments):
            raise MappingValidationError(
                f"Row {idx + 2}: concat requires at least two source-qualified fields."
            )
        try:
            fields = [parse_source_field(arg) for arg in arguments]
        except ValueError as exc:
            raise MappingValidationError(f"Row {idx + 2}: {exc}") from exc
        sources = {field.source for field in fields}
        if len(sources) != 1:
            raise MappingValidationError(
                f"Row {idx + 2}: concat over different input sources is not supported: {sorted(sources)}"
            )
        source = fields[0].source
        if source not in registry:
            raise MappingValidationError(f"Row {idx + 2}: concat source {source!r} does not exist")
        if registry[source].suffix.lower() != ".csv":
            raise MappingValidationError(
                f"Row {idx + 2}: concat preprocessing currently supports CSV only."
            )
        columns = tuple(field.reference for field in fields)
        digest = hashlib.sha256((source + "\0" + "\0".join(columns)).encode("utf-8")).hexdigest()[:12]
        derived = f"__kgc_concat_{digest}"
        transformations.setdefault(source, {})[derived] = columns
        mapping.at[idx, "Data Reference"] = f"{source} {derived}"
        provenance.append({
            "mapping_row": int(idx) + 2,
            "expression": raw,
            "source": source,
            "derived_column": derived,
            "input_columns": list(columns),
            "operation": "join_string_fields",
            "separator": " ",
        })

    if not transformations:
        return mapping, source_paths, provenance

    if working_dir is None:
        raise MappingValidationError(
            "concat expressions require a working_dir for reproducible, "
            "non-destructive source preprocessing."
        )

    working_dir = Path(working_dir)
    working_dir.mkdir(parents=True, exist_ok=True)
    generated = []
    for source_path in source_paths:
        if source_path.name not in transformations:
            generated.append(source_path)
            continue
        table = pd.read_csv(source_path, dtype=str, keep_default_na=False)
        for target, columns in transformations[source_path.name].items():
            missing = sorted(set(columns) - set(table.columns))
            if missing:
                raise MappingValidationError(
                    f"concat references nonexistent columns {missing} in {source_path.name!r}"
                )
            # BLINKG Scenario 1 concatenates first and last names with one space.
            # The expression is evaluated row by row; missing cells become empty.
            table[target] = table.loc[:, list(columns)].apply(
                lambda record: " ".join(str(value) for value in record), axis=1
            )
        output = working_dir / source_path.name
        if output.resolve() == source_path.resolve():
            raise MappingValidationError(
                f"Refusing to overwrite original source: {source_path}"
            )
        table.to_csv(output, index=False)
        generated.append(output)
    return mapping, generated, provenance
