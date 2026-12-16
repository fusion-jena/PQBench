"""Convert a local answer to a standard submission without inferring mapping cells."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import re
import shutil

from kgc_eval.benchmark_contracts import (
    ContractError, MAPPING_SUFFIXES, ONTOLOGY_SUFFIXES, SubmissionManifest, TaskManifest,
    checked_file, load_manifest, sha256_file, write_manifest,
)
from kgc_eval.benchmark_experiment import fresh_directory, local_files


def to_csv(answer: str) -> bytes:
    from kgc_eval.evaluation.blinkg import MAPPING_COLUMNS

    header = [*MAPPING_COLUMNS, "Object Term Type"]
    body = answer.strip()
    fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", body, re.DOTALL | re.IGNORECASE)
    if fence:
        body = fence.group(1)

    def unique(pairs):
        row = dict(pairs)
        if len(row) != len(pairs):
            raise ContractError("Duplicate JSON field in model response")
        return row

    rows = json.loads(body, object_pairs_hook=unique)
    if not isinstance(rows, list) or not rows:
        raise ContractError("Expected a non-empty JSON array of mapping rows")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\r\n")
    writer.writeheader()
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != set(header):
            raise ContractError(f"Row {number} must have exactly the eleven fields in the prompt")
        if not all(isinstance(value, str) for value in row.values()):
            raise ContractError(f"Row {number} must contain only strings")
        writer.writerow(row)
    stream.seek(0)
    if list(csv.DictReader(stream, strict=True)) != rows:
        raise ContractError("JSON to CSV round trip failed")
    return stream.getvalue().encode("utf-8")


def verify_experiment(folder: Path, task: TaskManifest):
    summary = json.loads(checked_file(folder, "experiment.json").read_bytes())
    registration = f"evaluator/benchmark_datasets/{task.dataset_id}.json"
    if not isinstance(summary, dict) or not isinstance(summary.get("evaluation_files"), dict):
        raise ContractError("Invalid experiment.json")
    if (summary.get("task_sha256") != task.fingerprint()
            or summary.get("prompt_sha256") != sha256_file(checked_file(folder, "prompt.txt"))
            or summary.get("registration_sha256") != sha256_file(checked_file(folder, registration))):
        raise ContractError("Task, prompt or registration changed. Prepare a fresh experiment.")
    for path, digest in summary["evaluation_files"].items():
        if sha256_file(checked_file(folder / "evaluator", path)) != digest:
            raise ContractError(f"Evaluator resource changed: {path}")


def package(*, task_dir, answer, system_id, out, ontologies=(), prefixes=None, used=()):
    from zipfile import BadZipFile
    from kgc_eval.blinkg_adapter.prefixes import load_prefixes
    from kgc_eval.evaluation.blinkg import load_mapping_table, BlinkgEvaluationError

    task = load_manifest(checked_file(task_dir, "task.json"), TaskManifest)
    task.verify_files(task_dir)
    answer = checked_file(answer.parent, answer.name)
    suffix = answer.suffix.lower()
    if suffix not in MAPPING_SUFFIXES | {".json", ".txt"}:
        raise ContractError("Supply a JSON answer (.json or .txt) or a CSV, TSV or XLSX table")
    if task.scenario == "target" and ontologies:
        raise ContractError("This target task already provides the ontologies")
    if task.scenario == "arbitrary" and (not ontologies or used):
        raise ContractError("Arbitrary submissions require --ontology files and no --used")
    if out.resolve().is_relative_to(task_dir.resolve()):
        raise ContractError("Choose a submission directory outside the task")
    with fresh_directory(out) as stage:
        if suffix in {".json", ".txt"}:
            mapping = stage / "mapping.csv"
            mapping.write_bytes(to_csv(answer.read_text(encoding="utf-8-sig")))
        else:
            mapping = stage / ("mapping" + suffix)
            shutil.copyfile(answer, mapping)
        try:
            rows = load_mapping_table(mapping)
        except (BlinkgEvaluationError, BadZipFile) as exc:
            raise ContractError(str(exc)) from exc
        if rows.empty:
            raise ContractError("Mapping has no rows")
        if task.scenario == "target":
            paths = [item.path for item in task.inputs.ontologies]
            if used:
                paths = [p for p in paths if Path(p).name in used]
                if len(paths) != len(set(used)):
                    raise ContractError("Unknown --used filename. Check task.json.")
            vocabulary = {"source": "benchmark", "ontology_set": task.ontology_set, "used": paths}
        else:
            paths = local_files(ontologies, ONTOLOGY_SUFFIXES - {".jsonld"}, "ontologies", stage, set())
            vocabulary = {"source": "candidate", "files": paths}
        registry = None
        if prefixes:
            source = checked_file(prefixes.parent, prefixes.name)
            load_prefixes(source)
            registry = "prefixes" + source.suffix.lower()
            shutil.copyfile(source, stage / registry)
        sub = SubmissionManifest(system_id=system_id, task_id=task.task_id,
                                 task_sha256=task.fingerprint(), mapping=mapping.name,
                                 prefixes=registry, ontologies=vocabulary)
        write_manifest(stage / "submission.json", sub)
        digest = sub.verify(task, task_dir, stage)
    return {"status": "packaged", "rows": len(rows), "submission": str(out),
            "system_id": system_id, "task_sha256": task.fingerprint(), "submission_sha256": digest}
