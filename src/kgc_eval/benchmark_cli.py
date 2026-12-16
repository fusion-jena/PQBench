"""Prepare PQBench experiments and evaluate local predictions."""
from __future__ import annotations

import json
import re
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


@app.command("scenarios")
def list_scenarios(root: RootOption = Path(".")) -> None:
    """List supported scenarios, ontology and context filenames, and paper presets."""
    from kgc_eval.benchmark_experiment import scenarios
    try:
        emit(scenarios(root, registry(root)))
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


@app.command("prompt")
def make_prompt(
    selection: Annotated[str, typer.Argument(help="Dataset ID or exact paper task ID. See scenarios.")],
    out: Annotated[Path, typer.Option(help="New experiment directory. Share only prompt.txt or task/.")],
    ontology_set: Annotated[str | None, typer.Option(help="Named target set.")] = None,
    ontology: Annotated[list[Path] | None, typer.Option(help="Local .ttl target, repeat for dependencies.")] = None,
    arbitrary: Annotated[bool, typer.Option(help="Let the submitting system choose the vocabulary.")] = False,
    only_ontology: Annotated[list[str] | None, typer.Option(help="Retain named target files by basename. Repeatable.")] = None,
    context: Annotated[list[str] | None, typer.Option(help="all, metadata, publications, ontology_documentation or basename. Repeatable.")] = None,
    extra_context: Annotated[list[Path] | None, typer.Option(help="Local .txt or .md background file. Repeatable.")] = None,
    no_cqs: Annotated[bool, typer.Option("--no-cqs", help="Hide question text from the candidate.")] = False,
    task_id: Annotated[str | None, typer.Option(help="Optional task ID. Defaults to a label derived from the inputs.")] = None,
    root: RootOption = Path("."),
) -> None:
    """Create one offline prompt, candidate task and local evaluation resources."""
    from kgc_eval.benchmark_experiment import build_experiment
    try:
        info = build_experiment(root=root, registry=registry(root), selection=selection,
                                out=out, ontology_set=ontology_set, arbitrary=arbitrary,
                                ontologies=ontology or [], only=only_ontology or [],
                                context=context or [], extra=extra_context or [],
                                no_cqs=no_cqs, task_id=task_id)
        out = out.resolve()
        emit({**info, "prompt": str(out / "prompt.txt"), "task": str(out / "task"),
              "private_evaluator": str(out / "evaluator")})
    except (ValueError, OSError, yaml.YAMLError, SyntaxError) as exc:
        fail(exc)


@app.command("submit")
def submit(
    experiment: Annotated[Path, typer.Argument(help="Local prompt workspace, or prepare task with --out.")],
    answer: Annotated[Path, typer.Option("--input", help="Model JSON array or mapping table.")],
    system_id: Annotated[str, typer.Option(help="System identifier for this prediction.")],
    ontology: Annotated[list[Path] | None, typer.Option(help="Required for arbitrary tasks. Repeat for dependencies.")] = None,
    used: Annotated[list[str] | None, typer.Option(help="Declared target basename. Repeatable. Default all.")] = None,
    prefixes: Annotated[Path | None, typer.Option(help="Prefix registry in YAML or JSON.")] = None,
    out: Annotated[Path | None, typer.Option(help="New submission directory. Default submissions/SYSTEM.")] = None,
    score: Annotated[bool, typer.Option("--evaluate", help="Also evaluate in a locally created prompt workspace.")] = False,
    cq_id: Annotated[list[str] | None, typer.Option("--cq-id", help="Optional question subset for --evaluate.")] = None,
    robot: Annotated[str | None, typer.Option(help="ROBOT executable or JAR for --evaluate.")] = None,
    jena_home: Annotated[str | None, typer.Option(help="Jena installation for --evaluate.")] = None,
) -> None:
    """Package one prediction and optionally run the existing strict evaluator."""
    from kgc_eval.benchmark_contracts import portable_path
    from kgc_eval.benchmark_submission import package, verify_experiment
    try:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", system_id):
            raise ContractError("Invalid system ID")
        portable_path(system_id)
        workspace = (experiment / "experiment.json").is_file()
        if not workspace and (out is None or score):
            raise ContractError("For a standalone prepared task specify --out and use evaluate separately")
        if (cq_id or robot or jena_home) and not score:
            raise ContractError("Scoring options require --evaluate")
        task = experiment / "task" if workspace else experiment
        if workspace:
            model = load_manifest(checked_file(task, "task.json"), TaskManifest)
            verify_experiment(experiment, model)
            if cq_id:
                from kgc_eval import cq_dataset
                resources = (experiment / "evaluator").resolve()
                _, dataset = registry(resources)[model.dataset_id]
                contract = cq_dataset.load(checked_file(resources, dataset.evaluation.cq_contract),
                                           root=resources)
                if len(set(cq_id)) != len(cq_id) or not set(cq_id) <= set(contract.eligible):
                    raise ContractError("Invalid or repeated --cq-id")
        dest = out or experiment / "submissions" / system_id
        run = experiment / "runs" / system_id
        if workspace and dest.resolve().is_relative_to((experiment / "evaluator").resolve()):
            raise ContractError("Keep submissions outside the evaluator directory")
        if score and (run.resolve().is_relative_to(dest.resolve()) or dest.resolve().is_relative_to(run.resolve())):
            raise ContractError("Keep the submission separate from its run")
        if score and run.exists():
            raise ContractError("Run already exists. Choose a new --system-id.")
        result = package(task_dir=task, answer=answer, system_id=system_id, out=dest,
                         ontologies=ontology or [], prefixes=prefixes, used=used or [])
        if score:
            evaluate(task=task, submission=dest, out=run, run_id=system_id,
                     root=experiment / "evaluator", cq_id=cq_id, robot=robot, jena_home=jena_home)
        else:
            emit(result)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        fail(exc)


if __name__ == "__main__":
    app()
