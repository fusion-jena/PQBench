from pathlib import Path
import json

import pytest
from pydantic import ValidationError

from kgc_eval.benchmark_contracts import (
    ContextSelection, ContractError, DatasetManifest, EvaluationReport,
    MetricResult, Outcome, SubmissionManifest, TaskManifest, load_manifest,
    write_manifest,
)
from kgc_eval.benchmark_resources import load_dataset, prepare_task

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "benchmark_datasets/gtfs_madrid_compact.yaml"


@pytest.fixture(scope="module")
def target(tmp_path_factory):
    out = tmp_path_factory.mktemp("benchmark") / "task"
    task = prepare_task(root=ROOT, manifest=MANIFEST, task_id="gtfs-test",
                        scenario="target", ontology_set="gtfs",
                        context=ContextSelection(), out_dir=out)
    return task, out


def test_registered_dataset():
    dataset = load_dataset(ROOT, MANIFEST)
    assert dataset.status == "provisional"
    assert len(dataset.sources) == 10
    assert dataset.ontology_sets["gtfs"].reference.status == "provisional"


def test_target_bundle(target):
    task, out = target
    assert load_manifest(out / "task.json", TaskManifest) == task
    task.verify_files(out)
    assert len(task.inputs.ontologies) == 2
    questions = json.loads((out / "questions.json").read_text(encoding="utf-8"))
    assert len(questions["questions"]) == 17
    assert all(set(q) == {"id", "question"} for q in questions["questions"])
    assert "Q15" not in {q["id"] for q in questions["questions"]}
    expected = {f.path for f in task.inputs.files()} | {"task.json", "mapping_format.md"}
    assert {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} == expected


def test_arbitrary_and_legacy_context(tmp_path):
    out = tmp_path / "arbitrary"
    task = prepare_task(root=ROOT, manifest=MANIFEST, task_id="arbitrary-test",
                        scenario="arbitrary", ontology_set=None,
                        context=ContextSelection(competency_questions=False), out_dir=out)
    assert task.inputs.ontologies == []
    assert task.inputs.competency_questions is None
    assert not (out / "questions.json").exists()
    sub = tmp_path / "submission"
    sub.mkdir()
    (sub / "mapping.csv").write_text("example", encoding="utf-8")
    (sub / "custom.ttl").write_text("# example", encoding="utf-8")
    submission = SubmissionManifest(task_id=task.task_id, task_sha256=task.fingerprint(),
        system_id="test", mapping="mapping.csv",
        ontologies={"source": "candidate", "files": ["custom.ttl"]})
    assert len(submission.verify(task, out, sub)) == 64
    (sub / "custom.ttl").unlink()
    with pytest.raises(ContractError):
        submission.verify(task, out, sub)


def test_submission_binding_and_fingerprint(target, tmp_path):
    task, out = target
    (tmp_path / "mapping.csv").write_text("example", encoding="utf-8")
    submission = SubmissionManifest(task_id=task.task_id, task_sha256=task.fingerprint(),
        system_id="test", mapping="mapping.csv",
        ontologies={"source": "benchmark", "ontology_set": "gtfs",
                    "used": [f.path for f in task.inputs.ontologies]})
    first = submission.verify(task, out, tmp_path)
    (tmp_path / "mapping.csv").write_text("changed", encoding="utf-8")
    assert submission.verify(task, out, tmp_path) != first
    bad = submission.model_copy(update={"task_sha256": "0" * 64})
    with pytest.raises(ContractError, match="different task"):
        bad.verify(task, out, tmp_path)
    bad = submission.model_dump()
    bad["ontologies"]["used"] = ["ontologies/other.ttl"]
    with pytest.raises(ContractError, match="outside"):
        SubmissionManifest.model_validate(bad).verify(task, out, tmp_path)


@pytest.mark.parametrize("path", ["../mapping.csv", "/mapping.csv", r"C:\mapping.csv",
                                  "C:/mapping.csv", "a/../mapping.csv", "a//mapping.csv",
                                  "NUL.csv", "a/mapping.csv "])
def test_invalid_paths(path):
    with pytest.raises(ValidationError):
        SubmissionManifest(task_id="task", task_sha256="0" * 64, system_id="s",
                           mapping=path, ontologies={"source": "candidate", "files": ["o.ttl"]})


def test_unavailable_context_and_no_overwrite(tmp_path, target):
    with pytest.raises(ContractError, match="unavailable"):
        prepare_task(root=ROOT, manifest=MANIFEST, task_id="test", scenario="target",
                     ontology_set="gtfs", context=ContextSelection(publications=True),
                     out_dir=tmp_path / "no")
    assert not (tmp_path / "no").exists()
    with pytest.raises(ContractError, match="already exists"):
        prepare_task(root=ROOT, manifest=MANIFEST, task_id="test", scenario="target",
                     ontology_set="gtfs", context=ContextSelection(), out_dir=target[1])


def test_tampering(target, tmp_path):
    import shutil
    task, out = target
    copied = tmp_path / "copy"
    shutil.copytree(out, copied)
    (copied / "questions.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ContractError, match="fingerprint mismatch"):
        task.verify_files(copied)


def test_report_roundtrip(tmp_path):
    report = EvaluationReport(run_id="run1", task_id="task", dataset_id="gtfs",
        dataset_version="rc1", scenario="target", system_id="system",
        task_sha256="1"*64, submission_sha256="2"*64, evaluator_version="0.1",
        evaluator_commit="test", evaluation_profile="dev", profile_sha256="3"*64,
        modules={stage: Outcome(status="blocked", reason="test")
                 for stage in ("E1", "M1", "E2", "M2", "E3")},
        metrics=[MetricResult(metric_id="PQ3", stage="E3", status="partial",
                              reason="unresolved CQs", value={"f1": 0.8, "evaluated": 7}),
                 MetricResult(metric_id="CS2", stage="E2", status="blocked", reason="no graph")])
    for ext in ("yaml", "json"):
        path = tmp_path / f"report.{ext}"
        write_manifest(path, report)
        assert load_manifest(path, EvaluationReport) == report
    with pytest.raises(ValidationError):
        MetricResult(metric_id="PQ3", stage="E3", status="unsupported", reason="test", value=0)
    with pytest.raises(ValidationError):
        MetricResult(metric_id="PQ3", stage="E3", status="computed")
    with pytest.raises(ValidationError):
        MetricResult(metric_id="PQ3", stage="E3", status="partial", value=1)
    with pytest.raises(ValidationError):
        EvaluationReport.model_validate({**report.model_dump(), "metrics": [report.metrics[0]] * 2})


def test_manifest_version_and_private_overlap(tmp_path):
    raw = load_dataset(ROOT, MANIFEST).model_dump(mode="json")
    raw["context"]["metadata"] = [raw["evaluation"]["cq_contract"]]
    with pytest.raises(ValidationError, match="overlap"):
        DatasetManifest.model_validate(raw)
    path = tmp_path / "dataset.json"
    raw.pop("schema_version")
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ContractError, match="schema_version"):
        load_manifest(path, DatasetManifest)
