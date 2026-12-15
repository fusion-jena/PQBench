"""Load the dataset contract shared by candidate execution and PQ scoring."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

CONTRACT = Path("datasets/gtfs_compact/cq_contract.json")
PROTOCOL = "pq-rc1-provisional"
SOURCE_FORMATS = {"csv": ",", "tsv": "\t"}
STATUSES = {"answered", "unresolved", "missing_adjudicated"}
CQ_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class ScoreError(ValueError):
    pass


def ensure(value: bool, reason: str) -> None:
    if not value:
        raise ScoreError(reason)


def read(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ScoreError(f"Invalid/missing JSON {path}: {exc}") from exc


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _records(document: dict, label: str) -> dict:
    questions = document["questions"]
    ensure(isinstance(questions, list), f"{label} questions must be an array")
    indexed = {}
    for question in questions:
        key = question["id"]
        ensure(isinstance(key, str) and bool(CQ_ID.fullmatch(key)) and key not in indexed,
               f"{label}: invalid or repeated CQ ID {key!r}")
        indexed[key] = question
    return indexed


@dataclass(frozen=True)
class Planner:
    engine: str = "provenance"
    backend: str = "sparql"
    internal_projection: tuple[str, ...] = ()
    preparation_required: str | None = None


def _planner(options: dict, default: Planner = Planner()) -> Planner:
    ensure(isinstance(options, dict), "Planner configuration must be an object")
    ensure(set(options) <= {"engine", "backend", "internal_projection", "preparation_required"},
           f"Unexpected planner settings: {sorted(options)}")
    engine = options.get("engine", default.engine)
    backend = options.get("backend", default.backend)
    projection = options.get("internal_projection", list(default.internal_projection))
    preparation = options.get("preparation_required", default.preparation_required)
    ensure(engine in ("provenance", "gtfs", "unsupported"), f"Unknown planner {engine!r}")
    ensure(backend in ("indexed", "sparql"), f"Unknown execution backend {backend!r}")
    ensure(isinstance(projection, list) and all(isinstance(x, str) and x for x in projection)
           and len(projection) == len(set(projection)), "Invalid internal query projection")
    ensure(preparation is None or isinstance(preparation, str) and bool(preparation.strip()),
           "Invalid planner preparation requirement")
    return Planner(engine, backend, tuple(projection), preparation)


@dataclass(frozen=True)
class DatasetContract:
    release: str
    eligible: tuple[str, ...]
    gold_root: Path
    annotations: Path
    questions: dict
    instances: dict
    field_semantics: dict
    ordering: dict
    statuses: tuple[str, ...]
    pq6: dict
    source_root: Path | None
    source_format: str
    planners: dict[str, Planner]

    def gold_entries(self) -> dict:
        manifest = read(self.gold_root / "manifest.json")
        try:
            ensure(manifest["release"] == self.release, "Gold-manifest release does not match contract")
            entries = _records(manifest, "Gold manifest")
            valid = {key: entry for key, entry in entries.items() if entry["gold"]}
            ensure(set(valid) == set(self.eligible) and set(entries) <= set(self.questions),
                   "Gold manifest has unexpected CQ set")
            for key, entry in valid.items():
                filename = entry["gold"]
                ensure(isinstance(filename, str) and "/" not in filename and "\\" not in filename
                       and filename.endswith(".json"), f"{key}: invalid gold filename")
            return valid
        except (KeyError, TypeError) as exc:
            raise ScoreError(f"Invalid gold manifest in {self.gold_root}: {exc}") from exc


def load(path: Path, *, root: Path | None = None) -> DatasetContract:
    """Resolve dataset files and check fixed CQ IDs and projections once."""
    path = Path(path)
    data = read(path)
    try:
        ensure(data["protocol"] == PROTOCOL, "Unexpected pragmatic-quality protocol")
        release = data["gold_release"]
        ensure(isinstance(release, str) and bool(release.strip()), "Missing gold release")
        base = (path.resolve().parent / data["path_base"] if "path_base" in data
                else Path(root).resolve() if root is not None else Path.cwd())
        annotation_path = (base / data["annotation_file"]).resolve()
        instance_data = read(base / data["instance_file"])
        annotations = yaml.safe_load(annotation_path.read_text(encoding="utf-8"))
        questions = _records(annotations, "Annotations")
        instances = _records(instance_data, "Instances")
        ensure(instance_data.get("release", release) == release,
               "Instance release does not match contract")
        eligible, excluded = data["eligible_cqs"], data.get("excluded_cqs", [])
        ensure(isinstance(eligible, list) and bool(eligible) and isinstance(excluded, list),
               "Expected nonempty eligible CQ list and an excluded CQ list")
        declared = eligible + excluded
        ensure(all(isinstance(key, str) and CQ_ID.fullmatch(key) for key in declared)
               and len(declared) == len(set(declared)), "Invalid eligible or excluded CQ set")
        ensure(set(questions) == set(instances) == set(declared),
               "Annotations, instances and declared CQs disagree")
        fields = data["field_semantics"]
        ensure(set(fields) == set(eligible), "Field normalization requires the eligible CQ set")
        ordering = data.get("ordering", {})
        ensure(set(ordering) <= set(eligible), "Ordering policy refers to an ineligible CQ")
        statuses = data.get("admissible_statuses", sorted(STATUSES))
        ensure(isinstance(statuses, list) and set(statuses) == STATUSES,
               "Unexpected candidate answer statuses")

        config = data.get("candidate_evaluation", {})
        default = _planner(config.get("default_planner", {}))
        overrides = config.get("planners", {})
        ensure(set(overrides) <= set(eligible), "Planner configuration refers to an ineligible CQ")
        planners = {key: _planner(overrides.get(key, {}), default) for key in eligible}
        for key in eligible:
            answer = questions[key]["answer"]
            select = answer["select"]
            ensure(isinstance(select, list) and bool(select)
                   and all(isinstance(field, str) and field for field in select)
                   and len(select) == len(set(select))
                   and set(fields[key]) == set(select)
                   and all(kind in ("identity", "lexical", "numeric") for kind in fields[key].values()),
                   f"{key}: field normalization contract does not match annotation")
            ensure(not set(planners[key].internal_projection) & set(select),
                   f"{key}: internal projection overlaps the public answer")
            ensure(isinstance(instances[key]["question"], str)
                   and isinstance(instances[key]["primary_parameters"], dict)
                   and set(instances[key]["primary_parameters"]) == set(questions[key].get("parameters", {})),
                   f"{key}: fixed instance does not match the annotated parameters")
            annotated_order = answer.get("order_by", [])
            ensure(bool(annotated_order) == (key in ordering),
                   f"{key}: ordering policy does not match annotation")
            if annotated_order:
                policy = ordering[key]
                keys = policy["key"]
                ensure(isinstance(keys, list) and bool(keys) and len(keys) == len(set(keys))
                       and set(keys) <= set(select)
                       and set(policy.get("numeric_columns", [])) <= set(keys)
                       and keys == [item["by"] for item in annotated_order]
                       and all(item["direction"] == "asc" for item in annotated_order),
                       f"{key}: expected the annotated ascending ordering projection")
                numeric = set(policy.get("numeric_columns", []))
                ensure(all(fields[key][field] == "identity" for field in set(keys) - numeric),
                       f"{key}: nonnumeric ordering keys must be source identities")

        source = data.get("source", {})
        ensure(isinstance(source, dict), "Source configuration must be an object")
        source_format = source.get("format", "csv")
        ensure(source_format in SOURCE_FORMATS, f"Unsupported source format {source_format!r}")
        ensure("root" not in source or isinstance(source["root"], str) and bool(source["root"].strip()),
               "Source root must be a nonempty path")
        source_root = (base / source["root"]).resolve() if "root" in source else None
        return DatasetContract(
            release=release,
            eligible=tuple(eligible),
            gold_root=(base / data["gold_root"]).resolve(),
            annotations=annotation_path,
            questions=questions,
            instances=instances,
            field_semantics=fields,
            ordering=ordering,
            statuses=tuple(statuses),
            pq6=data["pq6"],
            source_root=source_root,
            source_format=source_format,
            planners=planners,
        )
    except ScoreError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OSError, yaml.YAMLError) as exc:
        raise ScoreError(f"Invalid dataset contract {path}: {exc}") from exc
