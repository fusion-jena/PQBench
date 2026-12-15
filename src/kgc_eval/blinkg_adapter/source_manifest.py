"""Deterministic, auditable CSV source preparation defined by a JSON manifest.

No GTFS case names, predicates, or implicit dataset transformations are used.
Inputs are explicitly named relative to the case directory; outputs are
created under an independent work directory and never overwrite inputs.

CLI:
  python -m kgc_eval.blinkg_adapter.source_manifest \
    --manifest datasets/gtfs_compact/source_preparation.json \
    --source-root datasets/gtfs_compact \
    --out-dir reports/blinkg_scenario2/complete_manifest_run
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kgc_eval.blinkg_adapter.validation import MappingValidationError


def _integer(value: str) -> str:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise MappingValidationError(f"Invalid nonnegative integral sequence: {value!r}") from exc
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise MappingValidationError(f"Invalid nonnegative integral sequence: {value!r}")
    return str(int(number))


def _read(path: Path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise MappingValidationError(f"Invalid or duplicated CSV headers: {path}")
        fields = list(reader.fieldnames)
        rows = list(reader)
    if any(None in row for row in rows):
        raise MappingValidationError(f"Malformed CSV rows in {path}")
    return fields, rows


def _write(path: Path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _fingerprint(path: Path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value: str, label: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value:
        raise MappingValidationError(f"{label} must be a nonempty relative POSIX path")
    path = Path(value)
    if path.is_absolute() or any(part in (".", "..") for part in path.parts):
        raise MappingValidationError(f"Unsafe {label}: {value!r}")
    if path.suffix != ".csv":
        raise MappingValidationError(f"Only CSV {label} is supported: {value!r}")
    return path


def _ensure(fields, columns, label):
    unknown = set(columns) - set(fields)
    if unknown:
        raise MappingValidationError(f"{label}: missing columns {sorted(unknown)}")


def _normalize(op, fields, rows):
    source_field = op["column"]
    integer_field = op["integer_column"]
    iri_field = op.get("iri_column")
    keys = op["unique_key"]
    policy = op.get("missing_policy")
    _ensure(fields, [source_field, *keys], "normalize_integer")
    additions = [integer_field] + ([iri_field] if iri_field else [])
    if len(set(additions)) != len(additions) or set(additions) & set(fields):
        raise MappingValidationError("normalize_integer: derived column collision")
    if policy:
        if policy.get("kind") != "unique_earliest_before_contiguous":
            raise MappingValidationError("Unknown missing-sequence policy")
        if not iri_field or len(keys) != 2 or source_field != keys[1]:
            raise MappingValidationError("Imputation requires IRI column and [group,sequence] key")
        group = policy["group"]
        arrival = policy["order_column"]
        if group != keys[0]:
            raise MappingValidationError("Missing-sequence grouping must match unique_key")
        _ensure(fields, [group, arrival], "imputation")
        fill = policy["fill"]
        if _integer(fill) != "0":
            raise MappingValidationError("Only zero first-sequence imputation is supported")
        grouped = defaultdict(list)
        for lineno, row in enumerate(rows, start=2):
            grouped[row[group]].append((lineno, row))
        defaults = {}
        imputation_audit = []
        for group_value, observations in grouped.items():
            blank = [(line, row) for line, row in observations
                     if not row[source_field].strip()]
            if not blank:
                continue
            others = [row for _, row in observations if row[source_field].strip()]
            numbers = [int(_integer(row[source_field])) for row in others]
            earliest = blank[0][1][arrival]
            if (len(blank) != 1 or not others
                    or sorted(numbers) != list(range(1, len(others)+1))
                    or not earliest or any(not row[arrival] or earliest >= row[arrival]
                                            for row in others)):
                raise MappingValidationError(
                    f"Cannot infer first missing sequence for group {group_value!r}: "
                    "requires unique earliest observation and contiguous 1..N")
            defaults[group_value] = fill
            line, row = blank[0]
            record = {
                "source_csv_line": line,
                group: group_value,
                "source_stop_sequence": "",
                "derived_iri_sequence": fill,
                "derived_integer_sequence": "0",
                "reason": "unique earliest stop; all other stop sequences 1..N",
            }
            # Preserve the reviewed GTFS audit fields without inferring them.
            for field in ("trip_id", "stop_id", "arrival_time"):
                if field in row:
                    record[field] = row[field]
            imputation_audit.append(record)
    else:
        defaults, imputation_audit = {}, []
    seen = set()
    result = []
    for row in rows:
        value = row[source_field]
        if not value.strip():
            if not policy or row[policy["group"]] not in defaults:
                raise MappingValidationError(f"Empty integral sequence for {row!r}")
            value = defaults[row[policy["group"]]]
        normalized = _integer(value)
        key = tuple(row[field] if field != source_field else normalized for field in keys)
        if key in seen:
            raise MappingValidationError(f"Duplicate normalized composite key: {key}")
        seen.add(key)
        transformed = dict(row)
        transformed[integer_field] = normalized
        if iri_field:
            transformed[iri_field] = value
        result.append(transformed)
    return fields + additions, result, imputation_audit


def _apply(op, fields_list):
    kind = op["operation"]
    if kind == "copy_csv":
        fields, rows = fields_list[0]
        return fields, [dict(row) for row in rows], []
    if kind == "normalize_integer":
        fields, rows = fields_list[0]
        return _normalize(op, fields, rows)
    if kind == "filter_equals":
        fields, rows = fields_list[0]
        column = op["column"]
        _ensure(fields, [column], "filter_equals")
        return fields, [dict(row) for row in rows if row[column] == op["value"]], []
    if kind in ("distinct_sorted", "union_distinct_sorted"):
        column = op["column"]
        seen = set()
        for fields, rows in fields_list:
            _ensure(fields, [column], kind)
            seen.update(row[column] for row in rows)
        if "" in seen:
            raise MappingValidationError(f"{kind}: blank {column!r} is not allowed")
        return [column], [{column: value} for value in sorted(seen)], []
    raise MappingValidationError(f"Unsupported preparation operation: {kind!r}")


def prepare_sources(manifest_path: Path, source_root: Path, out_dir: Path):
    """Execute only declared operations, producing sources and a provenance audit.

    Returned output paths are keyed by declared output filename. The manifest
    is versioned beside the mapping reference. The source_root is immutable.
    """
    manifest_path, source_root, out_dir = map(Path, (manifest_path, source_root, out_dir))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise MappingValidationError("Source manifest must have version 1")
    ops = manifest.get("operations")
    if not isinstance(ops, list):
        raise MappingValidationError("Manifest requires nonempty operations list")
    root = source_root.resolve()
    destination_root = (out_dir / "sources").resolve()
    if destination_root == root or root in destination_root.parents or destination_root in root.parents:
        raise MappingValidationError("Derived sources must not be written in the original source tree")
    outputs = {}
    audit = []
    for index, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            raise MappingValidationError("Operations must be JSON objects")
        target = _safe_relative(op.get("output"), "output")
        if len(target.parts) != 1 or target.name in outputs:
            raise MappingValidationError("Each output must have a unique CSV basename")
        given_inputs = op.get("inputs")
        if given_inputs is None:
            given_inputs = [op.get("input")]
        if not isinstance(given_inputs, list) or not given_inputs or any(
                not isinstance(value, str) for value in given_inputs):
            raise MappingValidationError("Operation must declare input or inputs")
        if op.get("operation") != "union_distinct_sorted" and len(given_inputs) != 1:
            raise MappingValidationError("Only union_distinct_sorted supports multiple inputs")
        input_paths = []
        data = []
        for name in given_inputs:
            if name.startswith("@"):
                alias = _safe_relative(name[1:], "derived input")
                if alias.name not in outputs:
                    raise MappingValidationError(f"Undeclared or forward derived input: {name}")
                original = outputs[alias.name]
            else:
                # Allow sibling case data only when the manifest declares
                # a source outside this case but inside its Scenario 2 parent.
                if name.startswith("../") and name.count("../") == 1:
                    rel = _safe_relative(name[3:], "sibling input")
                    original = (root.parent / rel).resolve()
                    allowed = root.parent
                else:
                    rel = _safe_relative(name, "input")
                    original = (root / rel).resolve()
                    allowed = root
                if not original.is_relative_to(allowed):
                    raise MappingValidationError(f"Input escapes source root: {name}")
                if not original.is_file():
                    raise MappingValidationError(f"Missing declared input: {name}")
            input_paths.append(original)
            data.append(_read(original))
        fields, rows, imputed = _apply(op, data)
        destination = destination_root / target
        if destination.resolve() in (p.resolve() for p in input_paths):
            raise MappingValidationError("Refusing in-place overwrite")
        _write(destination, fields, rows)
        outputs[target.name] = destination
        audit.append({
            "operation_index": index, "operation": op["operation"],
            "declaration": op, "inputs": [
                {"path": str(path), "sha256": _fingerprint(path)} for path in input_paths],
            "output": str(destination), "sha256": _fingerprint(destination),
            "rows": len(rows), "imputations": imputed,
        })
    summary = {
        "manifest": str(manifest_path),
        "manifest_sha256": _fingerprint(manifest_path),
        "source_root": str(source_root),
        "outputs": {name: str(path) for name, path in outputs.items()},
        "operations": audit,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "source_preparation_report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    report = prepare_sources(args.manifest, args.source_root, args.out_dir)
    print(json.dumps({"outputs": report["outputs"],
                      "imputations": sum(len(op["imputations"])
                                         for op in report["operations"])}, indent=2))


if __name__ == "__main__":
    main()
