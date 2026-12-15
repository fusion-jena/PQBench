"""Run a dataset's fixed CQs on a candidate mapping and graph and score them."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

from kgc_eval import cq_dataset as dataset
from kgc_eval import cq_pq_scoring as pq

RESULT_FILE = "06_comparison.json"
ANSWER_FILE = "04_candidate_answers.json"


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def unresolved(cq_id: str, reason: str, stage: str, details: str,
               artifact: Path | None = None) -> dict:
    return {
        "id": cq_id, "status": "unresolved", "reason_kind": reason,
        "stage": stage, "details": details,
        "artifact": str(artifact) if artifact else None,
    }


class IdentityAlignmentError(ValueError):
    pass


def answer_rows(folder: Path, cq_id: str, spec: dict, kinds: dict,
                planner: dataset.Planner) -> list:
    projection = pq.read(folder / "02b_query_ir.json")["select"]
    fields = spec["select"]
    expected = [*fields, *planner.internal_projection]
    pq.ensure(projection == expected, f"{cq_id}: unexpected execution projection")
    answers = pq.read(folder / ANSWER_FILE)
    pq.ensure(isinstance(answers, list), "Expected candidate binding records")
    rows = []
    for answer in answers:
        row = answer["normalized_row"]
        bindings = answer["rdf_bindings"]
        lexical = answer.get("source_lexical_values", {})
        pq.ensure(isinstance(row, list) and len(row) == len(projection)
                  and isinstance(bindings, dict) and set(bindings) == set(projection)
                  and isinstance(lexical, dict), "Incomplete execution bindings")
        projected = []
        for name, value in zip(projection, row):
            marker = value[0] if isinstance(value, list) and value else None
            if marker in (
                "__unmatched_candidate_iri__", "__unmatched_prepared_value_subject__",
            ):
                pq.ensure(len(value) > 1, f"{name}: incomplete identity diagnostic")
                raise IdentityAlignmentError(f"{name}: cannot align {value[1]} to a source key")
            if name not in kinds:
                continue
            if marker in ("__mismatched_prepared_value__", "__unmapped_candidate_code_iri__"):
                value = {"invalid_candidate_value": value}
            elif kinds[name] == "lexical" and isinstance(value, str):
                # Preserve observed lexical forms for direct literals, and use
                # the verified inverse when the evaluator decoded a transform.
                term = bindings[name]
                if name in lexical:
                    value = lexical[name]
                elif isinstance(term, dict) and term["kind"] == "literal":
                    value = term["value"]
                elif planner.engine == "provenance" and isinstance(term, str):
                    # The generic executor checks RDF term kinds before serializing bindings.
                    value = term
            projected.append(value)
        # Validate before scoring so a malformed result affects only this CQ.
        rows.append(projected)
    keys = pq.canonical_rows(rows, spec, kinds, candidate=True)
    if planner.internal_projection and spec.get("distinct"):
        # Apply DISTINCT to the public answer after removing internal bindings.
        return list(dict(zip(keys, rows)).values())
    return rows


def run_question(cq_id: str, parameters: dict, folder: Path, spec: dict,
                 kinds: dict, config: dict, timeout: int,
                 planner: dataset.Planner, source_format: str = "csv") -> dict:
    if planner.engine == "unsupported":
        return unresolved(cq_id, "planner_unsupported", "query_planning",
                          "This release has no candidate query planner for this CQ")
    command = [sys.executable, "-m"]
    if planner.engine == "gtfs":
        command.extend(["kgc_eval.cq_pipeline", "--engine", "provenance",
                        "--sparql-timeout", str(timeout)])
    else:
        command.extend(["kgc_eval.cq_provenance", "--source-format", source_format])
    command.extend(["--cq-id", cq_id, "--execution-backend", planner.backend,
                    "--out-dir", str(folder)])
    for option, path in config.items():
        if option == "executed-ir" and planner.engine != "provenance":
            continue
        if path is not None and (option not in {"prepared-root", "gold-manifest"} or planner.engine == "gtfs"):
            command.extend(["--" + option, str(path)])
    for name, value in sorted(parameters.items()):
        command.extend(["--param", f"{name}={value}"])
    write(folder / "invocation.json", {"command": command, "parameters": parameters})
    log = folder / "console.txt"
    try:
        with log.open("wb") as stream:
            process = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                     timeout=max(timeout * 2, timeout + 60), check=False)
    except subprocess.TimeoutExpired:
        return unresolved(cq_id, "query_timeout", "evaluator_process",
                          "CQ evaluator process exceeded its time limit", log)
    except OSError as exc:
        return unresolved(cq_id, "execution_error", "evaluator_process", str(exc), log)

    comparison = folder / RESULT_FILE
    if not comparison.is_file():
        return unresolved(cq_id, "execution_error", "evaluator_process",
                          f"Exit {process.returncode} with no comparison artifact", log)
    try:
        report = pq.read(comparison)
        pq.ensure(report["cq_id"] == cq_id, "Comparison CQ ID differs")
        status = report["status"]
        pq.ensure(isinstance(status, str), "Invalid comparison status")
    except (pq.ScoreError, KeyError, TypeError) as exc:
        return unresolved(cq_id, "normalization_error", "answer_export",
                          str(exc), comparison)
    reason = str(report.get("reason", status))
    if report.get("error_stage") == "identity_alignment":
        return unresolved(cq_id, "identity_alignment_failed", "identity_alignment",
                          reason, comparison)
    if status in {"ambiguous", "unsupported"}:
        return unresolved(cq_id, f"planner_{status}", "query_planning",
                          reason, comparison)
    if status == "timeout":
        return unresolved(cq_id, "query_timeout", "query_execution",
                          reason, comparison)
    if status == "error":
        for name in ("07_execution_diagnostics.json", "07_evaluation_diagnostics.json"):
            diagnostic = folder / name
            if not diagnostic.is_file():
                continue
            try:
                stage = pq.read(diagnostic).get("error_stage")
            except (pq.ScoreError, AttributeError):
                return unresolved(cq_id, "normalization_error", "answer_export",
                                  "Invalid evaluator diagnostics", diagnostic)
            if stage:
                return unresolved(cq_id, "normalization_error", stage, reason, diagnostic)
    if (status, process.returncode) not in {("exact_match", 0), ("mismatch", 2)}:
        return unresolved(cq_id, "execution_error", "query_execution",
                          f"{reason} (exit {process.returncode})", comparison)

    artifact = folder / ANSWER_FILE
    try:
        rows = answer_rows(folder, cq_id, spec, kinds, planner)
    except IdentityAlignmentError as exc:
        return unresolved(cq_id, "identity_alignment_failed", "identity_alignment",
                          str(exc), artifact)
    except (pq.ScoreError, KeyError, TypeError) as exc:
        return unresolved(cq_id, "normalization_error", "answer_export",
                          str(exc), artifact)
    return {"id": cq_id, "status": "answered", "rows": rows, "artifact": str(artifact)}


def execute(*, mapping: Path, graph: Path, prefixes: Path, out_dir: Path,
        contract: dataset.DatasetContract, source_root: Path | None = None,
        manifest: Path | None = None,
        prepared_root: Path | None = None, cq_ids: list[str] | None = None,
        timeout: int = 180, unsupported_reason: str | None = None,
        allow_required_preparation: bool = True, gold_manifest: Path | None = None,
        executed_ir: Path | None = None) -> Path:
    pq.ensure(timeout > 0, "Timeout must be positive")
    pq.ensure(contract.source_root is not None, "Candidate evaluation requires source.root")
    config = {
        "mapping": mapping.resolve(), "graph": graph.resolve(),
        "prefixes": prefixes.resolve(),
        "source-root": source_root.resolve() if source_root is not None else contract.source_root,
        "manifest": manifest.resolve() if manifest else None,
        "gold-manifest": gold_manifest.resolve() if gold_manifest else None,
        "prepared-root": prepared_root.resolve() if prepared_root else None,
        "executed-ir": executed_ir.resolve() if executed_ir else None,
    }
    for option in ("mapping", "graph", "prefixes", "manifest", "gold-manifest", "executed-ir"):
        path = config[option]
        pq.ensure(path is None or path.is_file(), f"Missing {option}: {path}")
    for option in ("source-root", "prepared-root"):
        path = config[option]
        pq.ensure(path is None or path.is_dir(), f"Missing {option}: {path}")

    eligible = contract.eligible
    selected = list(eligible) if cq_ids is None else cq_ids
    pq.ensure(len(selected) == len(set(selected)) and set(selected) <= set(eligible),
              "Unknown, excluded or repeated CQ ID")
    pq.ensure(contract.source_format == "csv" or
              all(contract.planners[key].engine != "gtfs" for key in selected),
              "The GTFS planners require CSV sources")
    config["annotations"] = contract.annotations

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=False)
    if manifest is None:
        config["manifest"] = out_dir / "empty_preparation.json"
        write(config["manifest"], {"operations": []})
    if prepared_root is None:
        config["prepared-root"] = out_dir / "prepared"
        config["prepared-root"].mkdir()
    candidate_dir = out_dir / "source_aligned"
    candidate_dir.mkdir()
    for cq_id in eligible:
        folder = out_dir / cq_id
        planner = contract.planners[cq_id]
        if cq_id not in selected:
            record = unresolved(cq_id, "no_candidate_result", "input_collection",
                                "CQ omitted by the requested subset")
        elif unsupported_reason:
            record = unresolved(cq_id, "planner_unsupported", "provenance_resolution", unsupported_reason)
        elif planner.preparation_required and (manifest is None or not allow_required_preparation):
            record = unresolved(cq_id, "mapping_evidence_insufficient", "provenance_resolution",
                                planner.preparation_required)
        else:
            folder.mkdir()
            record = run_question(cq_id, contract.instances[cq_id]["primary_parameters"], folder,
                                  contract.questions[cq_id]["answer"],
                                  contract.field_semantics[cq_id], config, timeout, planner,
                                  contract.source_format)
        write(candidate_dir / f"{cq_id}.json", record)
        print(f"{cq_id}: {record['status']}", flush=True)
    return candidate_dir


def run(*, mapping: Path, graph: Path, prefixes: Path, out_dir: Path,
        manifest: Path | None = None,
        prepared_root: Path | None = None, cq_ids: list[str] | None = None,
        timeout: int = 180, contract_path: Path = pq.CONTRACT) -> dict:
    """Backwards-compatible standalone execution and scoring interface."""
    contract = dataset.load(contract_path)
    candidate_dir = execute(mapping=mapping, graph=graph, prefixes=prefixes,
                            out_dir=out_dir, contract=contract, manifest=manifest,
                            prepared_root=prepared_root, cq_ids=cq_ids, timeout=timeout)
    return pq.score_dataset(contract, candidate_dir, out_dir / "score.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("mapping", "graph", "prefixes", "out-dir"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--prepared-root", type=Path)
    parser.add_argument("--cq-id", dest="cq_ids", action="append")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--contract", dest="contract_path", type=Path, default=pq.CONTRACT)
    args = parser.parse_args()
    try:
        result = run(**vars(args))
    except (pq.ScoreError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({
        "denominators": result["denominators"],
        "coverage_diagnostics": result["coverage_diagnostics"],
        "score_file": str(args.out_dir / "score.json"),
    }, indent=2))


if __name__ == "__main__":
    main()
