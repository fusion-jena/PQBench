"""Restricted explicit preparation for assisted replays, not automatic repair."""
import json
from pathlib import Path, PurePosixPath

from kgc_eval.benchmark_contracts import ContractError, TaskManifest, portable_path
from kgc_eval.blinkg_adapter.source_manifest import prepare_sources


def read_preparation(path: Path, task: TaskManifest) -> dict:
    """Accept only distinct key tables from exact task files, with no overwrites."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"version", "operations"} or data["version"] != 1:
        raise ContractError("Expected version 1 source preparation manifest")
    ops = data["operations"]
    if not isinstance(ops, list) or not ops:
        raise ContractError("Preparation requires a nonempty operation list")
    inputs = {f.path for f in task.inputs.data}
    seen = {PurePosixPath(p).name.casefold() for p in inputs}
    for op in ops:
        if (not isinstance(op, dict) or set(op) != {"operation", "input", "output", "column"}
                or op["operation"] != "distinct_sorted"):
            raise ContractError("Only explicit distinct_sorted key preparation is supported")
        source, output = portable_path(op["input"]), portable_path(op["output"])
        if source not in inputs or not source.endswith(".csv"):
            raise ContractError("Preparation input must be a declared task CSV")
        if "/" in output or not output.endswith(".csv") or output.casefold() in seen:
            raise ContractError("Preparation output must be a new unique CSV basename")
        if not isinstance(op["column"], str) or not op["column"].strip():
            raise ContractError("Preparation column must be nonempty")
        seen.add(output.casefold())
    return data


def execute_preparation(data: dict, task_root: Path, m1: Path):
    path = m1 / "source_preparation.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    audit = prepare_sources(path, task_root, m1)
    return path, m1 / "sources", [Path(value) for value in audit["outputs"].values()]
