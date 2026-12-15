"""CLI contracts on registered resources, including error handling."""
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kgc_eval.benchmark_cli import app
from kgc_eval.benchmark_contracts import SubmissionManifest, TaskManifest, load_manifest, write_manifest

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def invoke(*args):
    return runner.invoke(app, list(map(str, args)))


def payload(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_registry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    info = payload(invoke("datasets", "--root", ROOT, "--verify"))
    assert info["resources_verified"] is True
    dataset = next(d for d in info["datasets"] if d["id"] == "gtfs_madrid_compact")
    assert dataset["source_count"] == 10
    assert dataset["status"] == "provisional"
    assert dataset["ontology_sets"]["gtfs"]["reference_mapping"] == "provisional"
    assert "gold.csv" not in json.dumps(info)


@pytest.fixture
def target(tmp_path):
    out = tmp_path / "task"
    info = payload(invoke("prepare", "gtfs_madrid_compact", "--root", ROOT,
                          "--scenario", "target", "--ontology-set", "gtfs",
                          "--task-id", "cli-test", "--out", out))
    task = load_manifest(out / "task.json", TaskManifest)
    assert info["task_sha256"] == task.fingerprint()
    return out, task


def test_prepare_validate(target, tmp_path):
    out, task = target
    sub = tmp_path / "submission"
    sub.mkdir()
    # Deliberately not an executable mapping: envelope validity is separate.
    (sub / "mapping.csv").write_text("not an executable mapping", encoding="utf-8")
    manifest = SubmissionManifest(
        task_id=task.task_id, task_sha256=task.fingerprint(), system_id="candidate",
        mapping="mapping.csv",
        ontologies={"source": "benchmark", "ontology_set": "gtfs",
                    "used": [f.path for f in task.inputs.ontologies]})
    write_manifest(sub / "submission.json", manifest)
    first = payload(invoke("validate", "--task", out, "--submission", sub))
    assert first["scope"] == "submission_envelope"
    assert first["status"] == "valid"
    second = payload(invoke("validate", "--task", out / "task.json",
                            "--submission", sub / "submission.json"))
    assert first == second
    (sub / "mapping.csv").unlink()
    result = invoke("validate", "--task", out, "--submission", sub)
    assert result.exit_code == 1
    assert "Missing" in result.output


def test_arbitrary_without_cqs(tmp_path):
    out = tmp_path / "arbitrary"
    payload(invoke("prepare", "gtfs_madrid_compact", "--root", ROOT,
                   "--scenario", "arbitrary", "--task-id", "legacy", "--no-cqs",
                   "--out", out))
    task = load_manifest(out / "task.json", TaskManifest)
    assert task.inputs.ontologies == []
    assert task.inputs.competency_questions is None
    assert not (out / "ontologies").exists()
    assert not (out / "questions.json").exists()
    sub = tmp_path / "submission"
    sub.mkdir()
    (sub / "mapping.csv").write_text("example", encoding="utf-8")
    (sub / "ontology.ttl").write_text("# example", encoding="utf-8")
    write_manifest(sub / "submission.json", SubmissionManifest(
        task_id=task.task_id, task_sha256=task.fingerprint(), system_id="candidate",
        mapping="mapping.csv", ontologies={"source": "candidate", "files": ["ontology.ttl"]}))
    assert payload(invoke("validate", "--task", out, "--submission", sub))["status"] == "valid"


@pytest.mark.parametrize("extra, message", [
    (["--metadata"], "unavailable"),
    (["--ontology-set", "missing"], "available target ontology set"),
    (["--scenario", "bad"], "Unknown ontology scenario"),
])
def test_prepare_invalid(tmp_path, extra, message):
    out = tmp_path / "task"
    args = ["prepare", "gtfs_madrid_compact", "--root", ROOT, "--scenario", "target",
            "--ontology-set", "gtfs", "--task-id", "cli-test", "--out", out]
    # Override options without repeating flags.
    for option in ("--scenario", "--ontology-set"):
        if option in extra:
            index = args.index(option)
            del args[index:index+2]
    result = invoke(*args, *extra)
    assert result.exit_code == 1
    assert message in result.output
    assert not out.exists()


def test_unknown_dataset(tmp_path):
    result = invoke("prepare", "missing", "--root", ROOT, "--scenario", "arbitrary",
                    "--task-id", "test", "--out", tmp_path / "task")
    assert result.exit_code == 1
    assert "Unknown dataset" in result.output


def test_duplicate_registry(tmp_path):
    folder = tmp_path / "benchmark_datasets"
    folder.mkdir()
    original = (ROOT / "benchmark_datasets/gtfs_madrid_compact.yaml").read_text(encoding="utf-8")
    for name in ("first.yaml", "second.yaml"):
        (folder / name).write_text(original, encoding="utf-8")
    result = invoke("datasets", "--root", tmp_path)
    assert result.exit_code == 1
    assert "Duplicate registered dataset ID" in result.output
