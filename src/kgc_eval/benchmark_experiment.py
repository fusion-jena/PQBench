"""Local experiment construction. Separate the candidate bundle from scoring resources."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from kgc_eval.benchmark_contracts import (
    ContextSelection, ContractError, DatasetManifest, OntologySet, TaskManifest,
    checked_file, load_manifest, portable_path, sha256_file, write_manifest,
)
from kgc_eval.benchmark_resources import load_dataset, prepare_task


@contextmanager
def fresh_directory(path: Path):
    """Publish complete results only. Never reuse an earlier experiment."""
    if path.exists() or path.is_symlink():
        raise ContractError(f"Choose a fresh output directory: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        yield stage
        if path.exists() or path.is_symlink():
            raise ContractError(f"Output already exists: {path}")
        stage.rename(path)


def paper_tasks(root):
    return json.loads(checked_file(root, "docs/prompts/fingerprints.json").read_bytes())


def catalog(root, dataset):
    # Discover optional resources without requiring the unselected Linked GTFS file.
    path = f"replay/context/{dataset.id}.json"
    if not (root / path).exists():
        return dataset
    enriched = load_manifest(checked_file(root, path), DatasetManifest)
    if (dataset.id, dataset.version) != (enriched.id, enriched.version):
        raise ContractError("Context registration and dataset differ")
    return enriched


def groups(dataset, target):
    return {
        "metadata": dataset.context.metadata,
        "publications": dataset.context.publications,
        "ontology_documentation": target.documentation if target else [],
    }


def scenarios(root, registry):
    paper = paper_tasks(root)
    result = []
    for key, (_, base) in sorted(registry.items()):
        dataset = catalog(root, base)
        for name, target in [*dataset.ontology_sets.items(), (None, None)]:
            resources = groups(dataset, target)
            result.append({
                "dataset": key, "scenario": "target" if target else "arbitrary",
                "ontology_set": name, "reference": bool(target and target.reference),
                "ontology_files": [Path(p).name for p in target.ontologies] if target else [],
                "context": {kind: [Path(p).name for p in paths]
                            for kind, paths in resources.items() if paths},
                "missing_local_files": [Path(p).name for paths in resources.values()
                                        for p in paths if not (root / p).is_file()],
            })
    presets = []
    for task_id in paper:
        task = load_manifest(checked_file(root, f"replay/tasks/{task_id}.json"), TaskManifest)
        missing = next(item["missing_local_files"] for item in result
                       if item["dataset"] == task.dataset_id and item["ontology_set"] == task.ontology_set)
        presets.append({"id": task_id, "dataset": task.dataset_id, "ontology_set": task.ontology_set,
                        "context": task.context.model_dump(),
                        "missing_local_files": [Path(f.path).name for f in task.inputs.files()
                                                if Path(f.path).name in missing]})
    return {"scenarios": result, "paper_tasks": presets,
            "custom_target": "Use --ontology for local Turtle files. No reference scores."}


def select_context(resources, requested):
    requested = set(requested)
    allowed = {"all"}
    for kind, paths in resources.items():
        if paths:
            allowed.add(kind)
            allowed.update(Path(p).name for p in paths)
    if requested - allowed:
        raise ContractError(f"Unavailable context: {sorted(requested - allowed)}. See kgc-bench scenarios.")
    return {kind: [p for p in paths if "all" in requested or kind in requested
                   or Path(p).name in requested] for kind, paths in resources.items()}


def check_turtle_base(path: Path):
    """A local ontology must identify the same terms wherever it is copied."""
    from rdflib import Literal, URIRef
    from kgc_eval.prompt_ontology import parse_turtle

    raw = path.read_bytes()

    def identifiers(base):
        graph = parse_turtle(raw, base)
        iris = {ns for _, ns in graph.namespaces()}
        for triple in graph:
            for term in triple:
                if isinstance(term, URIRef):
                    iris.add(term)
                elif isinstance(term, Literal) and term.datatype:
                    iris.add(term.datatype)
        return iris

    # Compare resolved IRIs only. Blank node identifiers may change between parses.
    try:
        first = identifiers("https://first.invalid/a/one.ttl")
        second = identifiers("http://second.invalid/b/two.ttl")
    except (ValueError, SyntaxError) as exc:
        raise ContractError(f"Invalid Turtle in {path.name}: {exc}") from exc
    if first != second:
        raise ContractError(f"{path.name} contains location-dependent IRIs. "
                            "Use absolute IRIs or declare an absolute @base in the Turtle file.")


def local_files(files, suffixes, folder, resources, forbidden):
    paths = []
    for file in files:
        source = checked_file(file.parent, file.name)
        if source.suffix.lower() not in suffixes or source.resolve() in forbidden:
            raise ContractError(f"Invalid candidate resource: {file.name}")
        relative = portable_path(f"custom/{folder}/{file.name}")
        dest = resources / relative
        if dest.exists():
            raise ContractError(f"Duplicate local filename: {file.name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        if dest.suffix.lower() == ".ttl":
            check_turtle_base(dest)
        paths.append(relative)
    return paths


def build_experiment(*, root, registry, selection, out, ontology_set=None, arbitrary=False,
                     ontologies=(), only=(), context=(), extra=(), no_cqs=False, task_id=None):
    """Resolve the same registration for prompt construction and later scoring."""
    from kgc_eval.benchmark_evaluate import resource_inventory
    from kgc_eval.benchmark_prompt import render

    root = root.resolve()
    paper = paper_tasks(root)
    frozen = paper.get(selection)
    if frozen:
        if any((ontology_set, arbitrary, ontologies, only, context, extra, no_cqs, task_id)):
            raise ContractError("Paper presets are fixed. Start from the dataset ID to change inputs.")
        archived = load_manifest(checked_file(root, f"replay/tasks/{selection}.json"), TaskManifest)
        task_id, selection, ontology_set = archived.task_id, archived.dataset_id, archived.ontology_set
        context = [k for k in ("metadata", "publications", "ontology_documentation")
                   if getattr(archived.context, k)]
    if not frozen and task_id in paper:
        raise ContractError("Paper task IDs are reserved. Use a new --task-id or the paper preset.")
    if selection not in registry:
        raise ContractError("Unknown dataset or paper task. See kgc-bench scenarios.")
    if sum(map(bool, (ontology_set, arbitrary, ontologies))) != 1 or (only and not ontology_set):
        raise ContractError("Choose one of --ontology-set, --ontology or --arbitrary. "
                            "--only-ontology requires --ontology-set.")
    manifest, _ = registry[selection]
    base = load_dataset(root, manifest)
    dataset = catalog(root, base)
    if ontology_set and ontology_set not in dataset.ontology_sets:
        raise ContractError("Unknown ontology set for this dataset. See kgc-bench scenarios.")
    target = dataset.ontology_sets.get(ontology_set)
    chosen = select_context(groups(dataset, target), context)
    for paths in chosen.values():
        for path in paths:
            if not (root / path).is_file():
                raise ContractError(f"Missing {path}. See docs/REPRODUCTION.md for local reconstruction.")
    inventory = {item["path"] for item in resource_inventory(root, manifest, base)}
    forbidden = {(root / path).resolve() for path in inventory}
    with fresh_directory(out) as stage:
        # Keep locally generated content out of accidental Git staging, even outside out/.
        (stage / ".gitignore").write_text("*\n", encoding="utf-8")
        resources = stage / "evaluator"
        resources.mkdir()
        if ontologies:
            ontology_set = "custom"
            target = OntologySet(ontologies=local_files(
                ontologies, {".ttl"}, "ontologies", resources, forbidden))
        if only:
            selected = [p for p in target.ontologies if Path(p).name in only]
            if len(selected) != len(set(only)):
                raise ContractError("Unknown ontology filename. See kgc-bench scenarios.")
            if selected != target.ontologies:
                ontology_set += "-subset"
                target = target.model_copy(update={"ontologies": selected, "reference": None})
        if target:
            target = target.model_copy(update={"documentation": chosen["ontology_documentation"]})
        chosen["metadata"] += local_files(extra, {".txt", ".md"}, "metadata", resources, forbidden)
        config = base.model_dump(mode="json")
        config["context"] = {k: chosen[k] for k in ("metadata", "publications")}
        config["ontology_sets"] = {ontology_set: target.model_dump(mode="json")} if target else {}
        registration = DatasetManifest.model_validate(config)
        # Keep evaluation-only inputs private. Do not copy entire checkout directories.
        # References for unrelated target sets are not needed even in the private copy.
        excluded = set(base.evaluator_paths()) - set(registration.evaluator_paths())
        private = inventory - {manifest} - excluded
        for path in sorted(private | set(registration.candidate_paths())):
            if path.startswith("custom/"):
                continue
            dest = resources / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checked_file(root, path), dest)
        (resources / "benchmark_datasets").mkdir()
        registration_path = f"benchmark_datasets/{base.id}.json"
        write_manifest(resources / registration_path, registration)
        flags = ContextSelection(competency_questions=not no_cqs,
                                 **{k: bool(paths) for k, paths in chosen.items()})
        task = prepare_task(root=resources, manifest=registration_path, task_id=task_id or "local",
                            scenario="arbitrary" if arbitrary else "target", ontology_set=ontology_set,
                            context=flags, out_dir=stage / "task")
        if task_id is None:
            task = task.model_copy(update={"task_id": f"{base.id}-{ontology_set or 'arbitrary'}-{task.fingerprint()[:12]}"})
            write_manifest(stage / "task" / "task.json", task)
        version = "target-json-pilot-v6-context" if any(chosen.values()) else "target-json-pilot-v5-compact"
        template = checked_file(root, "docs/prompts/template.txt")
        try:
            text = render(task, stage / "task", version, template)
        except (ValueError, SyntaxError) as exc:
            raise ContractError(f"Unable to render the selected prompt resources: {exc}") from exc
        digest = hashlib.sha256(text).hexdigest()
        if frozen and (task != archived or task.fingerprint() != frozen["task_sha256"]
                       or digest != frozen["prompt_sha256"] or version != frozen["prompt_version"]):
            raise ContractError("Paper fingerprint mismatch. Check input files and constraints.")
        (stage / "prompt.txt").write_bytes(text)
        summary = {
            "task_id": task.task_id, "dataset": selection, "scenario": task.scenario,
            "ontology_set": ontology_set, "reference": bool(target and target.reference),
            "context": flags.model_dump(), "task_sha256": task.fingerprint(),
            "paper_preset": task.task_id if frozen else None, "template_sha256": sha256_file(template),
            "candidate_files": [item.path for item in task.inputs.files()] + [task.mapping_specification.path],
            "prompt_sha256": digest, "utf8_bytes": len(text),
            "registration_sha256": sha256_file(resources / registration_path),
            "evaluation_files": {name: sha256_file(resources / name) for name in sorted(private)},
        }
        (stage / "experiment.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
