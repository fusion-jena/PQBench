"""Public local interface for the mapping-only benchmark."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
import yaml

from kgc_eval.benchmark_contracts import (
    ContextSelection, ContractError, DatasetManifest, SubmissionManifest,
    TaskManifest, checked_file, load_manifest,
)
from kgc_eval.benchmark_resources import load_dataset, prepare_task

app = typer.Typer(no_args_is_help=True, add_completion=False)
RootOption = Annotated[Path, typer.Option("--root", help="Benchmark resource root (default: current directory).")]


def emit(payload: dict) -> None:
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))


def fail(exc: Exception) -> None:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(1)


def registry(root: Path) -> dict[str, tuple[str, DatasetManifest]]:
    """Discover explicit top-level registry files, never source/gold directories."""
    root = root.resolve()
    folder = root / "benchmark_datasets"
    if not folder.is_dir() or folder.is_symlink():
        raise ContractError(f"Missing dataset registry: {folder}")
    entries: dict[str, tuple[str, DatasetManifest]] = {}
    for file in sorted(folder.iterdir(), key=lambda p: p.name):
        if file.suffix.lower() not in {".yaml", ".yml", ".json"}:
            continue
        relative = file.relative_to(root).as_posix()
        manifest = load_manifest(checked_file(root, relative), DatasetManifest)
        if manifest.id in entries:
            raise ContractError(f"Duplicate registered dataset ID: {manifest.id}")
        entries[manifest.id] = (relative, manifest)
    if not entries:
        raise ContractError("Dataset registry is empty")
    return entries


@app.command("datasets")
def datasets(
    root: RootOption = Path("."),
    verify: Annotated[bool, typer.Option("--verify", help="Check registered resources and CQ gold hashes.")] = False,
) -> None:
    """List available datasets, ontology sets and optional context as JSON."""
    try:
        result = []
        for key, (relative, dataset) in sorted(registry(root).items()):
            if verify:
                load_dataset(root, relative)
            result.append({
                "id": key,
                "version": dataset.version,
                "status": dataset.status,
                "source_count": len(dataset.sources),
                "context": {
                    "metadata": bool(dataset.context.metadata),
                    "publications": bool(dataset.context.publications),
                },
                "ontology_sets": {
                    name: {
                        "ontology_count": len(resources.ontologies),
                        "documentation": bool(resources.documentation),
                        "reference_mapping": resources.reference.status if resources.reference else None,
                    }
                    for name, resources in sorted(dataset.ontology_sets.items())
                },
            })
        emit({"datasets": result, "resources_verified": verify})
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


@app.command()
def prepare(
    dataset: Annotated[str, typer.Argument(help="Registered dataset ID.")],
    scenario: Annotated[str, typer.Option("--scenario", help="target or arbitrary.")],
    task_id: Annotated[str, typer.Option("--task-id", help="Unique task identifier.")],
    out: Annotated[Path, typer.Option("--out", help="New candidate task directory.")],
    ontology_set: Annotated[str | None, typer.Option("--ontology-set", help="Required in target scenario.")] = None,
    root: RootOption = Path("."),
    competency_questions: Annotated[bool, typer.Option("--cqs/--no-cqs", help="Expose natural-language CQs (default: yes).")] = True,
    metadata: Annotated[bool, typer.Option("--metadata")] = False,
    publications: Annotated[bool, typer.Option("--publications")] = False,
    ontology_documentation: Annotated[bool, typer.Option("--ontology-documentation")] = False,
) -> None:
    """Export candidate-facing files for a selected experimental condition."""
    try:
        entries = registry(root)
        if dataset not in entries:
            raise ContractError(f"Unknown dataset: {dataset}; use kgc-bench datasets")
        relative, _ = entries[dataset]
        task = prepare_task(
            root=root, manifest=relative, task_id=task_id, scenario=scenario,
            ontology_set=ontology_set, out_dir=out,
            context=ContextSelection(competency_questions=competency_questions,
                                     metadata=metadata, publications=publications,
                                     ontology_documentation=ontology_documentation),
        )
        emit({"status": "prepared", "task_id": task.task_id,
              "task_sha256": task.fingerprint(),
              "task_manifest": str((out / "task.json").resolve())})
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


@app.command()
def validate(
    task: Annotated[Path, typer.Option("--task", help="Trusted task directory or task manifest file.")],
    submission: Annotated[Path, typer.Option("--submission", help="Submission directory or manifest file.")],
) -> None:
    """Check submission envelope and file fingerprints; do not evaluate mapping quality."""
    try:
        task_file = task / "task.json" if task.is_dir() else task
        submission_file = submission / "submission.json" if submission.is_dir() else submission
        task_model = load_manifest(checked_file(task_file.parent, task_file.name), TaskManifest)
        submission_model = load_manifest(
            checked_file(submission_file.parent, submission_file.name), SubmissionManifest)
        fingerprint = submission_model.verify(task_model, task_file.parent, submission_file.parent)
        emit({"status": "valid", "scope": "submission_envelope",
              "task_id": task_model.task_id, "system_id": submission_model.system_id,
              "task_sha256": task_model.fingerprint(), "submission_sha256": fingerprint})
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


@app.command()
def evaluate(
    task: Annotated[Path, typer.Option("--task", help="Evaluator-retained task directory or manifest.")],
    submission: Annotated[Path, typer.Option("--submission", help="Candidate submission directory or manifest.")],
    out: Annotated[Path, typer.Option("--out", help="Fresh evaluation run directory.")],
    run_id: Annotated[str, typer.Option("--run-id")],
    cq_id: Annotated[list[str] | None, typer.Option("--cq-id", help="Repeat to select a CQ subset; default all eligible.")] = None,
    cq_timeout: Annotated[int, typer.Option("--cq-timeout", min=1)] = 180,
    source_preparation: Annotated[Path | None, typer.Option("--source-preparation", help="Evaluator-selected distinct-key preparation for assisted replay.")] = None,
    robot: Annotated[str | None, typer.Option("--robot", help="Optional ROBOT executable or JAR.")] = None,
    reasoner: Annotated[str, typer.Option("--reasoner")] = "HermiT",
    reasoner_timeout: Annotated[int, typer.Option("--reasoner-timeout", min=1)] = 600,
    jena_home: Annotated[str | None, typer.Option("--jena-home", help="Apache Jena distribution; defaults to JENA_HOME.")] = None,
    riot_timeout: Annotated[int, typer.Option("--riot-timeout", min=1)] = 120,
    sa1_threshold: Annotated[float, typer.Option("--sa1-threshold", min=0, max=1)] = 0.8,
    sa1_similarity_backend: Annotated[str, typer.Option("--sa1-similarity-backend", help="lexical or embedding; sim and hiersim only.")] = "lexical",
    m1_profile: Annotated[str, typer.Option("--m1-profile", help="strict (default) or repair; partial reserved.")] = "strict",
    root: RootOption = Path("."),
) -> None:
    """Run the development evaluation profile."""
    from contextlib import redirect_stdout
    import sys
    from kgc_eval.benchmark_evaluate import evaluate_submission

    try:
        task_file = task / "task.json" if task.is_dir() else task
        task_model = load_manifest(checked_file(task_file.parent, task_file.name), TaskManifest)
        entries = registry(root)
        if task_model.dataset_id not in entries:
            raise ContractError(f"Unknown dataset: {task_model.dataset_id}")
        relative, _ = entries[task_model.dataset_id]
        # Existing engines may print logs; keep CLI stdout machine-readable.
        with redirect_stdout(sys.stderr):
            report = evaluate_submission(root=root, dataset_manifest=relative, task=task,
                                         submission=submission, out_dir=out, run_id=run_id,
                                         cq_ids=cq_id or None, cq_timeout=cq_timeout,
                                         source_preparation=source_preparation, robot=robot,
                                         reasoner=reasoner, reasoner_timeout=reasoner_timeout,
                                         jena_home=jena_home, riot_timeout=riot_timeout,
                                         sa1_threshold=sa1_threshold, sa1_similarity_backend=sa1_similarity_backend,
                                         m1_profile=m1_profile)
        emit({"status": "reported", "profile": report.evaluation_profile,
              "modules": {stage: result.status for stage, result in report.modules.items()},
              "report": str((out / "report.json").resolve())})
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


if __name__ == "__main__":
    app()
