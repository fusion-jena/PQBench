"""Versioned local benchmark contracts; no metric computation or candidate code execution."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, TypeVar

import yaml
from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, JsonValue, model_validator,
)

VERSION = "1.0"
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[str, Field(min_length=1)]
Scenario = Literal["target", "arbitrary"]
Stage = Literal["E1", "M1", "E2", "M2", "E3"]
EvaluationStage = Literal["E1", "E2", "E3"]
Status = Literal["computed", "partial", "not_applicable", "unsupported",
                 "not_implemented", "blocked", "error", "undefined"]
STAGES = {"E1", "M1", "E2", "M2", "E3"}
SOURCE_SUFFIXES = {".csv", ".tsv", ".json", ".xml"}
ONTOLOGY_SUFFIXES = {".ttl", ".rdf", ".owl", ".nt", ".n3", ".jsonld"}
MAPPING_SUFFIXES = {".csv", ".tsv", ".xlsx"}
PREFIX_SUFFIXES = {".json", ".yaml", ".yml"}


class ContractError(ValueError):
    """A contract or referenced file is invalid."""


def portable_path(value: object) -> str:
    """Reject ambiguous, absolute and non-portable paths, on every OS."""
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("Expected a nonempty relative POSIX file path")
    for part in value.split("/"):
        if (part in ("", ".", "..") or part.endswith((" ", "."))
                or re.search(r'[\x00-\x1f\\:<>"|?*]', part)
                or part.split(".")[0].upper() in
                {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                 *(f"LPT{i}" for i in range(1, 10))}):
            raise ValueError(f"Unsafe or non-portable path: {value!r}")
    return value


RelativePath = Annotated[str, BeforeValidator(portable_path)]


def distinct_paths(paths: list[str]) -> None:
    folded = [path.casefold() for path in paths]
    if len(folded) != len(set(folded)):
        raise ValueError("Repeated or case-colliding resource path")


def suffixes(paths: list[str], allowed: set[str]) -> None:
    for path in paths:
        if PurePosixPath(path).suffix.lower() not in allowed:
            raise ValueError(f"Unsupported file extension: {path}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def checked_file(root: Path, relative: str) -> Path:
    """Resolve an explicit regular file, rejecting symlinks and root escapes."""
    relative = portable_path(relative)
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ContractError(f"Resource root is not a directory: {root}")
    path = root
    for part in PurePosixPath(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ContractError(f"Symbolic links are not permitted: {relative}")
    if not path.resolve().is_relative_to(root) or not path.is_file():
        raise ContractError(f"Missing, invalid or out-of-root file: {relative}")
    return path


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Versioned(ContractModel):
    schema_version: Literal["1.0"] = VERSION


class ContextResources(ContractModel):
    metadata: list[RelativePath] = Field(default_factory=list)
    publications: list[RelativePath] = Field(default_factory=list)


class ContextSelection(ContractModel):
    competency_questions: bool = True
    metadata: bool = False
    publications: bool = False
    ontology_documentation: bool = False


class ReferenceArtifacts(ContractModel):
    mapping: RelativePath
    graph: RelativePath | None = None
    executable_mapping: RelativePath | None = None
    provenance: RelativePath | None = None
    status: Literal["provisional", "reviewed"]
    note: str = ""

    @model_validator(mode="after")
    def formats(self):
        suffixes([self.mapping], MAPPING_SUFFIXES)
        if self.executable_mapping:
            suffixes([self.executable_mapping], MAPPING_SUFFIXES)
        if self.graph:
            suffixes([self.graph], ONTOLOGY_SUFFIXES)
        return self


class OntologySet(ContractModel):
    # Optional byte-level packaging contract for archived experimental conditions.
    task_line_endings: dict[RelativePath, Literal["lf", "crlf"]] = Field(default_factory=dict)
    ontologies: list[RelativePath] = Field(min_length=1)
    documentation: list[RelativePath] = Field(default_factory=list)
    reference: ReferenceArtifacts | None = None

    @model_validator(mode="after")
    def formats(self):
        suffixes(self.ontologies, ONTOLOGY_SUFFIXES)
        distinct_paths(self.ontologies + self.documentation)
        return self


class EvaluationResources(ContractModel):
    cq_contract: RelativePath
    reference_dependencies: list[RelativePath] = Field(default_factory=list)
    normalization_policy: RelativePath | None = None
    source_preparation: RelativePath | None = None
    identity_spec: RelativePath | None = None
    population_policy: RelativePath | None = None
    relationship_policy: RelativePath | None = None
    import_registry: RelativePath | None = None
    source_reference_spec: RelativePath | None = None


class DatasetManifest(Versioned):
    id: Identifier
    version: Identifier
    status: Literal["provisional", "released"]
    sources: list[RelativePath] = Field(min_length=1)
    mapping_specification: RelativePath
    context: ContextResources = Field(default_factory=ContextResources)
    ontology_sets: dict[Identifier, OntologySet] = Field(default_factory=dict)
    evaluation: EvaluationResources

    def evaluator_paths(self) -> list[str]:
        paths = [self.evaluation.cq_contract, *self.evaluation.reference_dependencies]
        paths += [p for p in (self.evaluation.normalization_policy,
                              self.evaluation.source_preparation, self.evaluation.identity_spec,
                              self.evaluation.population_policy,
                              self.evaluation.relationship_policy,
                              self.evaluation.import_registry,
                              self.evaluation.source_reference_spec) if p]
        for ontology in self.ontology_sets.values():
            if ontology.reference:
                paths.append(ontology.reference.mapping)
                paths.extend(p for p in (ontology.reference.graph, ontology.reference.executable_mapping,
                                         ontology.reference.provenance) if p)
        return paths

    def candidate_paths(self) -> list[str]:
        paths = self.sources + [self.mapping_specification]
        paths += self.context.metadata + self.context.publications
        for ontology in self.ontology_sets.values():
            paths += ontology.ontologies + ontology.documentation
        return paths

    @model_validator(mode="after")
    def resources(self):
        suffixes(self.sources, SOURCE_SUFFIXES)
        distinct_paths([PurePosixPath(p).name for p in self.sources])
        # Different ontology sets may intentionally reuse the same ontology file.
        public = {p.casefold() for p in self.candidate_paths()}
        private = {p.casefold() for p in self.evaluator_paths()}
        if public & private:
            raise ValueError("Candidate and evaluation-only resources overlap")
        return self


class FileDigest(ContractModel):
    path: RelativePath
    sha256: Digest
    size_bytes: Annotated[int, Field(ge=0)]

    @classmethod
    def from_file(cls, root: Path, path: str) -> FileDigest:
        file = checked_file(root, path)
        return cls(path=path, sha256=sha256_file(file), size_bytes=file.stat().st_size)

    def verify(self, root: Path) -> None:
        if self != self.from_file(root, self.path):
            raise ContractError(f"File fingerprint mismatch: {self.path}")


class TaskInputs(ContractModel):
    data: list[FileDigest] = Field(min_length=1)
    competency_questions: FileDigest | None = None
    ontologies: list[FileDigest] = Field(default_factory=list)
    metadata: list[FileDigest] = Field(default_factory=list)
    publications: list[FileDigest] = Field(default_factory=list)
    ontology_documentation: list[FileDigest] = Field(default_factory=list)

    def files(self) -> list[FileDigest]:
        return (self.data + self.ontologies + self.metadata + self.publications
                + self.ontology_documentation
                + ([self.competency_questions] if self.competency_questions else []))


class TaskManifest(Versioned):
    task_id: Identifier
    dataset_id: Identifier
    dataset_version: Identifier
    scenario: Scenario
    ontology_set: Identifier | None = None
    context: ContextSelection
    inputs: TaskInputs
    mapping_specification: FileDigest
    mapping_format: Literal["blinkg"] = "blinkg"
    mapping_schema_version: Literal["1.0"] = VERSION

    @model_validator(mode="after")
    def configuration(self):
        if self.scenario == "target":
            if not self.ontology_set or not self.inputs.ontologies:
                raise ValueError("Target tasks require a named ontology set and its files")
        elif self.ontology_set is not None or self.inputs.ontologies or self.context.ontology_documentation:
            raise ValueError("Arbitrary tasks cannot supply target ontology resources")
        for name in ("competency_questions", "metadata", "publications", "ontology_documentation"):
            if getattr(self.context, name) != bool(getattr(self.inputs, name)):
                raise ValueError(f"Context selection disagrees with inputs: {name}")
        suffixes([f.path for f in self.inputs.data], SOURCE_SUFFIXES)
        suffixes([f.path for f in self.inputs.ontologies], ONTOLOGY_SUFFIXES)
        distinct_paths([f.path for f in self.inputs.files()] + [self.mapping_specification.path, "task.json"])
        distinct_paths([PurePosixPath(f.path).name for f in self.inputs.data])
        return self

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))

    def verify_files(self, root: Path) -> None:
        for item in self.inputs.files() + [self.mapping_specification]:
            item.verify(root)


class BenchmarkOntologies(ContractModel):
    source: Literal["benchmark"]
    ontology_set: Identifier
    used: list[RelativePath] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self):
        distinct_paths(self.used)
        suffixes(self.used, ONTOLOGY_SUFFIXES)
        return self


class CandidateOntologies(ContractModel):
    source: Literal["candidate"]
    files: list[RelativePath] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self):
        distinct_paths(self.files)
        suffixes(self.files, ONTOLOGY_SUFFIXES)
        return self


OntologySubmission = Annotated[BenchmarkOntologies | CandidateOntologies, Field(discriminator="source")]


class SubmissionManifest(Versioned):
    task_id: Identifier
    task_sha256: Digest
    system_id: Identifier
    mapping: RelativePath
    prefixes: RelativePath | None = None
    ontologies: OntologySubmission
    generation_metadata: RelativePath | None = None
    raw_response: RelativePath | None = None

    @model_validator(mode="after")
    def formats(self):
        suffixes([self.mapping], MAPPING_SUFFIXES)
        if self.prefixes:
            suffixes([self.prefixes], PREFIX_SUFFIXES)
        if self.generation_metadata:
            suffixes([self.generation_metadata], {".json"})
        distinct_paths(self.local_files() + ["submission.json"])
        return self

    def local_files(self) -> list[str]:
        paths = [self.mapping]
        paths += [p for p in (self.prefixes, self.generation_metadata, self.raw_response) if p]
        if isinstance(self.ontologies, CandidateOntologies):
            paths += self.ontologies.files
        return paths

    def verify(self, task: TaskManifest, task_root: Path, submission_root: Path) -> str:
        """Verify binding and files; return fingerprint of manifest + output bytes.

        This checks the submission envelope, not the correctness or executability
        of mapping rows, ontology axioms or claimed ontology use (E1/M1).
        """
        task.verify_files(task_root)
        if self.task_id != task.task_id or self.task_sha256 != task.fingerprint():
            raise ContractError("Submission belongs to a different task or input snapshot")
        if isinstance(self.ontologies, BenchmarkOntologies):
            if task.scenario != "target" or self.ontologies.ontology_set != task.ontology_set:
                raise ContractError("Benchmark ontology set does not match task")
            if not set(self.ontologies.used) <= {f.path for f in task.inputs.ontologies}:
                raise ContractError("Submission references an ontology outside the target set")
        elif task.scenario != "arbitrary":
            raise ContractError("Target tasks require benchmark ontology references")
        files = [FileDigest.from_file(submission_root, path).model_dump(mode="json")
                 for path in sorted(self.local_files())]
        return canonical_sha256({"manifest": self.model_dump(mode="json"), "files": files})


class Outcome(ContractModel):
    status: Status
    reason: Text | None = None
    artifacts: list[RelativePath] = Field(default_factory=list)

    @model_validator(mode="after")
    def diagnostics(self):
        if self.status != "computed" and not self.reason:
            raise ValueError("Non-computed/partial outcomes require a reason")
        distinct_paths(self.artifacts)
        return self


class MetricResult(Outcome):
    metric_id: Identifier
    stage: EvaluationStage
    variant: Identifier = "default"
    value: JsonValue = None

    @model_validator(mode="after")
    def score(self):
        if self.status in ("computed", "partial"):
            if self.value is None:
                raise ValueError("Computed/partial metrics require a value")
            # Also reject nonfinite values nested in structured metric results.
            canonical_sha256(self.value)
        elif self.value is not None:
            raise ValueError("Unavailable metrics must use null, not a score")
        return self


class EvaluationReport(Versioned):
    run_id: Identifier
    task_id: Identifier
    dataset_id: Identifier
    dataset_version: Identifier
    scenario: Scenario
    system_id: Identifier
    task_sha256: Digest
    submission_sha256: Digest
    evaluator_version: Text
    evaluator_commit: Text
    evaluation_profile: Identifier
    profile_sha256: Digest
    modules: dict[Stage, Outcome]
    metrics: list[MetricResult] = Field(default_factory=list)

    @model_validator(mode="after")
    def report_structure(self):
        if set(self.modules) != STAGES:
            raise ValueError("Reports must declare all five M1/M2/E1/E2/E3 outcomes")
        keys = [(m.stage, m.metric_id, m.variant) for m in self.metrics]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate metric/stage/variant result")
        return self


M = TypeVar("M", bound=ContractModel)


def load_manifest(path: Path, model: type[M]) -> M:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
    elif path.suffix.lower() in (".yaml", ".yml"):
        data = yaml.safe_load(text)
    else:
        raise ContractError("Manifest must be JSON or YAML")
    if not isinstance(data, dict) or data.get("schema_version") != VERSION:
        raise ContractError("Missing or unsupported schema_version")
    return model.model_validate(data)


def write_manifest(path: Path, model: ContractModel) -> None:
    path = Path(path)
    data = model.model_dump(mode="json")
    if path.suffix.lower() == ".json":
        text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    elif path.suffix.lower() in (".yaml", ".yml"):
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    else:
        raise ContractError("Manifest must be JSON or YAML")
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
