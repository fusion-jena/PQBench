from __future__ import annotations

import json
import hashlib
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

from kgc_eval.blinkg_adapter.ontology_validation import _rdf_format
from kgc_eval.blinkg_adapter.validation import MappingValidationError


@dataclass(frozen=True)
class ReasonerRun:
    status: str
    reasoner: str
    robot_command: list[str] | None
    robot_version: str | None
    command: list[str] | None
    returncode: int | None
    elapsed_seconds: float | None
    reasoning_input: str | None
    reasoned_output: str | None
    input_files: list[str]
    data_graph: str | None
    stripped_imports: list[str]
    stdout: str
    stderr: str
    unresolved_imports: list[str] | None = None
    preparation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        from kgc_eval.cs2 import summarize_reasoning

        result = asdict(self)
        result["logical_result"] = summarize_reasoning(self)
        result["reasoning_scope"] = (
            "ELK-supported OWL EL reasoning; input profile not validated; "
            "unsupported axioms may not be checked. Success is not a full "
            "OWL DL consistency verdict."
            if self.reasoner.lower() == "elk"
            else "Reasoner probe only; success is not a CS2 score."
        )
        return result


def _resolve_robot_command(robot: str) -> list[str] | None:
    """Resolve either a ROBOT launcher/executable or a local ``robot.jar``."""
    candidate = Path(robot)

    if robot.lower().endswith(".jar"):
        if not candidate.is_file():
            return None
        java = shutil.which("java")
        if java is None:
            return None
        return [java, "-jar", str(candidate.resolve())]

    resolved = shutil.which(robot)
    if resolved is not None:
        return [resolved]

    if candidate.is_file():
        return [str(candidate.resolve())]
    return None


def _robot_version(command_prefix: list[str]) -> str | None:
    try:
        completed = subprocess.run(
            [*command_prefix, "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    text = (completed.stdout or completed.stderr).strip()
    return text.splitlines()[0] if text else None


def prepare_reasoning_input(
    ontology_paths: list[Path] | tuple[Path, ...],
    output_path: Path,
    *,
    data_graph: Path | None = None,
    import_registry: Path | None = None,
) -> dict[str, Any]:
    """Merge local RDF inputs and remove ``owl:imports`` before external reasoning.

    Stripping the import declarations makes the reasoner input closed over the
    benchmark's frozen local files: ROBOT/OWLAPI cannot silently dereference a live
    remote import and change benchmark results over time.
    """
    paths = tuple(sorted({Path(path).resolve() for path in ontology_paths}, key=str))
    if not paths:
        raise MappingValidationError("No ontology files were supplied for reasoning.")

    merged = Graph()
    stripped_imports: set[str] = set()
    inventory = []
    declared = set()
    document_blobs = {}

    for path in paths:
        if not path.is_file():
            raise MappingValidationError(f"Ontology file does not exist: {path}")
        try:
            local = Graph().parse(path, format=_rdf_format(path))
            ids = {s for s in local.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)}
            versions = {v for s in ids for v in local.objects(s, OWL.versionIRI) if isinstance(v, URIRef)}
            declared.update(ids | versions)
            data = path.read_bytes()
            for blob in (data, data.replace(b'\r\n', b'\n')):
                digest = hashlib.sha1(f'blob {len(blob)}\0'.encode() + blob).hexdigest()
                document_blobs.setdefault(digest, set()).add(str(path))
            inventory.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                              "triples": len(local), "ontology_iris": sorted(map(str, ids)),
                              "version_iris": sorted(map(str, versions)),
                              "imports": sorted({str(o) for o in local.objects(None, OWL.imports)})})
            merged += local
        except Exception as exc:
            raise MappingValidationError(f"Could not parse ontology {path}: {exc}") from exc

    resolved_data_graph: Path | None = None
    if data_graph is not None:
        resolved_data_graph = Path(data_graph).resolve()
        if not resolved_data_graph.is_file():
            raise MappingValidationError(f"Data graph does not exist: {resolved_data_graph}")
        try:
            merged.parse(resolved_data_graph, format=_rdf_format(resolved_data_graph))
        except Exception as exc:
            raise MappingValidationError(
                f"Could not parse data graph {resolved_data_graph}: {exc}"
            ) from exc

    # Only exact declared ontology/version IRIs count as locally resolved.
    # Namespace resemblance, file names and undocumented aliases do not.
    # Only supplied ontology documents establish import closure.
    # A candidate graph cannot resolve an import by declaring its IRI.
    aliases = {}
    registry_sha256 = None
    if import_registry is not None:
        raw = Path(import_registry).read_bytes()
        registry_sha256 = hashlib.sha256(raw).hexdigest()
        registry = json.loads(raw)
        if registry.get('schema_version') != '1.0' or not isinstance(registry.get('aliases'), list):
            raise MappingValidationError('Invalid import registry')
        for entry in registry['aliases']:
            iri, digest = entry['import_iri'], entry['git_blob_sha1']
            if not isinstance(iri, str) or not iri or iri in aliases:
                raise MappingValidationError('Invalid or duplicate import alias')
            matches = document_blobs.get(digest, set())
            if len(matches) != 1:
                raise MappingValidationError(f'Import alias {iri} requires exactly one pinned supplied document')
            aliases[iri] = {'document': next(iter(matches)), 'git_blob_sha1': digest}
    resolved_aliases = {}
    unresolved_imports = set()
    for subject, _, obj in list(merged.triples((None, OWL.imports, None))):
        if isinstance(obj, URIRef):
            stripped_imports.add(str(obj))
        if obj not in declared:
            if isinstance(obj, URIRef) and str(obj) in aliases:
                resolved_aliases[str(obj)] = aliases[str(obj)]
            else:
                unresolved_imports.add(str(obj))
        merged.remove((subject, OWL.imports, obj))

    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        merged.serialize(destination=output_path, format="xml")
    except Exception as exc:
        raise MappingValidationError(
            f"Could not serialize closed reasoning input {output_path}: {exc}"
        ) from exc

    return {
        "input_files": [str(path) for path in paths],
        "data_graph": str(resolved_data_graph) if resolved_data_graph is not None else None,
        "reasoning_input": str(output_path),
        "triples": len(merged),
        "stripped_imports": sorted(stripped_imports),
        "unresolved_imports": sorted(unresolved_imports),
        "ontology_inventory": inventory,
        "input_sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
        "data_sha256": hashlib.sha256(resolved_data_graph.read_bytes()).hexdigest()
        if resolved_data_graph is not None else None,
        "policy": "frozen-local-ontology-documents-v3",
        "import_registry_sha256": registry_sha256,
        "resolved_import_aliases": resolved_aliases,
    }


def run_robot_reasoner(
    ontology_paths: list[Path] | tuple[Path, ...],
    *,
    work_dir: Path,
    data_graph: Path | None = None,
    robot: str = "robot",
    reasoner: str = "ELK",
    timeout: int = 600,
    save_output: bool = True,
    import_registry: Path | None = None,
) -> ReasonerRun:
    """Run a reproducible ROBOT reasoner probe over a closed local ontology set.

    ELK is the provisional default for getting the pipeline running. It does
    not validate the input profile or provide full OWL DL coverage. Unsupported
    axioms may not be checked; the original input and logs are retained.

    The raw status describes process success. The serialized logical_result
    separately interprets supported ROBOT diagnostics for consistency and
    unsatisfiable classes, retaining the provisional coverage limitation.
    """
    paths = tuple(sorted({Path(path).resolve() for path in ontology_paths}, key=str))
    input_names = [str(path) for path in paths]
    data_name = str(Path(data_graph).resolve()) if data_graph is not None else None

    robot_command = _resolve_robot_command(robot)
    if robot_command is None:
        return ReasonerRun(
            status="unavailable",
            reasoner=reasoner,
            robot_command=None,
            robot_version=None,
            command=None,
            returncode=None,
            elapsed_seconds=None,
            reasoning_input=None,
            reasoned_output=None,
            input_files=input_names,
            data_graph=data_name,
            stripped_imports=[],
            stdout="",
            stderr=(
                f"Could not resolve ROBOT from {robot!r}. Provide a ROBOT executable "
                "or a local robot.jar (with Java available on PATH)."
            ),
        )

    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    reasoning_input = work_dir / "reasoning_input.owl"
    reasoned_output = work_dir / "reasoned_output.owl"

    # A previous output must never make a later run appear successful.
    reasoned_output.unlink(missing_ok=True)
    prepared = prepare_reasoning_input(
        paths,
        reasoning_input,
        data_graph=data_graph,
        import_registry=import_registry,
    )
    version = _robot_version(robot_command)
    command = [
        *robot_command,
        "reason",
        "--input",
        str(reasoning_input),
        "--reasoner",
        reasoner,
    ]
    if save_output:
        command.extend(["--output", str(reasoned_output)])

    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        elapsed = time.perf_counter() - started
    except subprocess.TimeoutExpired as exc:
        elapsed = time.perf_counter() - started
        return ReasonerRun(
            status="timeout",
            reasoner=reasoner,
            robot_command=robot_command,
            robot_version=version,
            command=command,
            returncode=None,
            elapsed_seconds=elapsed,
            reasoning_input=str(reasoning_input),
            reasoned_output=None,
            input_files=prepared["input_files"],
            data_graph=prepared["data_graph"],
            stripped_imports=prepared["stripped_imports"],
            unresolved_imports=prepared["unresolved_imports"],
            preparation=prepared,
            stdout=exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else exc.stdout or "",
            stderr=exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr or "",
        )
    except OSError as exc:
        elapsed = time.perf_counter() - started
        return ReasonerRun(
            status="failed",
            reasoner=reasoner,
            robot_command=robot_command,
            robot_version=version,
            command=command,
            returncode=None,
            elapsed_seconds=elapsed,
            reasoning_input=str(reasoning_input),
            reasoned_output=None,
            input_files=prepared["input_files"],
            data_graph=prepared["data_graph"],
            stripped_imports=prepared["stripped_imports"],
            unresolved_imports=prepared["unresolved_imports"],
            preparation=prepared,
            stdout="",
            stderr=str(exc),
        )

    success = completed.returncode == 0 and (not save_output or reasoned_output.is_file())
    return ReasonerRun(
        status="ok" if success else "failed",
        reasoner=reasoner,
        robot_command=robot_command,
        robot_version=version,
        command=command,
        returncode=completed.returncode,
        elapsed_seconds=elapsed,
        reasoning_input=str(reasoning_input),
        reasoned_output=str(reasoned_output) if reasoned_output.is_file() else None,
        input_files=prepared["input_files"],
        data_graph=prepared["data_graph"],
        stripped_imports=prepared["stripped_imports"],
            unresolved_imports=prepared["unresolved_imports"],
            preparation=prepared,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def write_reasoner_run(result: ReasonerRun, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
