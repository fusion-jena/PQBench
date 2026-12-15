"""Verified source preparation lineage for identity extraction.

Only evaluator-executed preparation reports are accepted by callers. A
candidate-supplied report is not proof of lineage. The compiler's actual
source rows are checked separately against these prepared rows.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kgc_eval.benchmark_contracts import checked_file, sha256_file
from kgc_eval.evaluation.source_identity import require, records


@dataclass
class PreparedIdentitySource:
    tables: frozenset[str]
    fields: list[str]
    rows: list[dict[str, str]]
    aliases: dict[str, str]
    group_only: bool


def verified_prepared_sources(source_root: Path, report: dict):
    """Bind actual prepared outputs to original CSV inputs and declared ops.

    This supports direct, non-chained operations only. The caller must have
    executed the trusted manifest using prepare_sources during this run.
    """
    result = {}
    source_root = source_root.resolve()
    for item in report["operations"]:
        op = item["declaration"]
        kind = op["operation"]
        require(kind == item["operation"] and kind in {
            "copy_csv", "filter_equals", "normalize_integer",
            "distinct_sorted", "union_distinct_sorted",
        }, "Unsupported preparation operation for identity")
        name = op["output"]
        require(Path(name).name == name and name not in result,
                "Invalid prepared source name")
        declared = op.get("inputs") or [op["input"]]
        require(len(declared) == len(item["inputs"]), "Preparation input count differs")
        tables = set()
        for label, info in zip(declared, item["inputs"]):
            # The actual input must be one of the original fixture CSVs,
            # not a previous derived output or an unrelated table.
            path = Path(info["path"]).resolve()
            original = checked_file(source_root, path.name).resolve()
            require(not label.startswith("@") and path == original and
                    Path(label).name == path.name and sha256_file(path) == info["sha256"],
                    "Preparation input lineage differs")
            tables.add(path.name)
        output = Path(item["output"])
        require(output.resolve() == Path(report["outputs"][name]).resolve() and
                sha256_file(output) == item["sha256"], "Prepared output changed")
        fields, rows = records(output)
        require(len(rows) == item["rows"], "Prepared row count differs")
        aliases = {}
        if kind == "normalize_integer":
            require(len(tables) == 1, "Normalization must have a single original table")
            # Original key columns are retained by the preparation operation.
            # The compiler subject can use a documented derived representation.
            for field in (op["integer_column"], op.get("iri_column")):
                if field:
                    require(field in fields and op["column"] in fields,
                            "Derived identity field absent")
                    aliases[field] = op["column"]
        result[name] = PreparedIdentitySource(
            frozenset(tables), fields, rows, aliases,
            kind in {"distinct_sorted", "union_distinct_sorted"})
    return result
