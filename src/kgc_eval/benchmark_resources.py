"""Resolve benchmark-owned manifests and prepare isolated candidate task bundles."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from kgc_eval import cq_dataset
from kgc_eval.benchmark_contracts import (
    ContextSelection, ContractError, DatasetManifest, FileDigest,
    TaskInputs, TaskManifest, checked_file, load_manifest, write_manifest,
)


def load_dataset(root: Path, manifest: str) -> DatasetManifest:
    root = Path(root).resolve()
    dataset = load_manifest(checked_file(root, manifest), DatasetManifest)
    for path in dataset.candidate_paths() + dataset.evaluator_paths():
        checked_file(root, path)
    cq_path = checked_file(root, dataset.evaluation.cq_contract)
    cq = cq_dataset.load(cq_path, root=root)
    # The current evaluator contract expects a flat source directory.
    if cq.source_root is None or not cq.source_root.is_relative_to(root):
        raise ContractError("CQ source root must be inside the resource root")
    declared = {checked_file(root, p).resolve() for p in dataset.sources}
    if declared != {p.resolve() for p in cq.source_root.iterdir()
                    if p.is_file() and p.suffix.lower() in {".csv", ".tsv", ".json", ".xml"}}:
        raise ContractError("Manifest source set differs from CQ contract source directory")
    entries = cq.gold_entries()
    private = {cq_path.resolve(), cq.annotations.resolve(),
               (cq.gold_root / "manifest.json").resolve()}
    raw = json.loads(cq_path.read_text(encoding="utf-8"))
    base = cq_path.parent / raw["path_base"] if "path_base" in raw else root
    private.add((base / raw["instance_file"]).resolve())
    for entry in entries.values():
        gold = cq.gold_root / entry["gold"]
        if not gold.resolve().is_relative_to(root):
            raise ContractError("Gold file escapes resource root")
        relative = gold.resolve().relative_to(root).as_posix()
        if FileDigest.from_file(root, relative).sha256 != entry["sha256"]:
            raise ContractError(f"Gold hash mismatch: {relative}")
        private.add(gold.resolve())
    for path in private:
        if not path.is_relative_to(root):
            raise ContractError("CQ contract references files outside resource root")
        checked_file(root, path.relative_to(root).as_posix())
    public = {checked_file(root, p).resolve() for p in dataset.candidate_paths()}
    if private & public:
        raise ContractError("CQ evaluation-only file listed as candidate input")
    return dataset


def prepare_task(*, root: Path, manifest: str, task_id: str, scenario: str,
                 ontology_set: str | None, context: ContextSelection,
                 out_dir: Path, questions_newline: str | None = None) -> TaskManifest:
    """Create a new task directory; never copy the dataset manifest or CQ contract."""
    root = Path(root).resolve()
    dataset = load_dataset(root, manifest)
    if scenario not in ("target", "arbitrary"):
        raise ContractError("Unknown ontology scenario")
    if scenario == "target":
        if ontology_set not in dataset.ontology_sets:
            raise ContractError("Select an available target ontology set")
        selected = dataset.ontology_sets[ontology_set]
    else:
        if ontology_set is not None or context.ontology_documentation:
            raise ContractError("Arbitrary tasks cannot expose target ontology resources")
        selected = None
    groups = {
        "metadata": dataset.context.metadata,
        "publications": dataset.context.publications,
        "ontology_documentation": selected.documentation if selected else [],
    }
    for name, paths in groups.items():
        if getattr(context, name) and not paths:
            raise ContractError(f"Requested context is unavailable: {name}")

    out_dir = Path(out_dir).absolute()
    if out_dir.exists() or out_dir.is_symlink():
        raise ContractError(f"Task output already exists: {out_dir}")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".kgc-task-", dir=out_dir.parent) as temp:
        staging = Path(temp) / "task"
        staging.mkdir()

        line_endings = selected.task_line_endings if selected else {}

        def digest(destination: str) -> FileDigest:
            if destination in line_endings:
                target = staging / destination
                data = target.read_bytes().replace(b"\r\n", b"\n")
                if line_endings[destination] == "crlf":
                    data = data.replace(b"\n", b"\r\n")
                target.write_bytes(data)
            return FileDigest.from_file(staging, destination)

        def copy(path: str, destination: str) -> FileDigest:
            source = checked_file(root, path)
            target = staging / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ContractError(f"Task file collision: {destination}")
            shutil.copyfile(source, target)
            return digest(destination)

        def group(paths: list[str], folder: str) -> list[FileDigest]:
            return [copy(path, f"{folder}/{PurePosixPath(path).name}") for path in paths]

        questions = None
        if context.competency_questions:
            cq = cq_dataset.load(checked_file(root, dataset.evaluation.cq_contract), root=root)
            # Only natural-language fixed instances; omit diagnostic-only questions
            # and all source annotations, parameters and expected answers.
            payload = {"questions": [{"id": key, "question": cq.instances[key]["question"]}
                                     for key in cq.eligible]}
            (staging / "questions.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                newline=questions_newline)
            questions = digest("questions.json")

        task = TaskManifest(
            task_id=task_id, dataset_id=dataset.id, dataset_version=dataset.version,
            scenario=scenario, ontology_set=ontology_set, context=context,
            inputs=TaskInputs(
                data=group(dataset.sources, "data"),
                competency_questions=questions,
                ontologies=group(selected.ontologies, "ontologies") if selected else [],
                **{name: group(paths, name) if getattr(context, name) else []
                   for name, paths in groups.items()},
            ),
            mapping_specification=copy(dataset.mapping_specification, "mapping_format.md"),
        )
        write_manifest(staging / "task.json", task)
        task.verify_files(staging)
        # Publish only a completely prepared bundle.
        if out_dir.exists():
            raise ContractError(f"Task output already exists: {out_dir}")
        staging.rename(out_dir)
        return task
