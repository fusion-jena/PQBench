"""Development evaluator integration on real task inputs and small mappings."""
import csv
import json
from pathlib import Path

import pytest
from rdflib import Graph, URIRef, RDF
from typer.testing import CliRunner

from kgc_eval.benchmark_cli import app
from kgc_eval.benchmark_contracts import (
    ContextSelection, ContractError, EvaluationReport, SubmissionManifest,
    load_manifest, write_manifest,
)
from kgc_eval.benchmark_resources import prepare_task
from kgc_eval.benchmark_evaluate import evaluate_submission
from kgc_eval.blinkg_adapter.to_triplesmap_ir import REQUIRED_COLUMNS

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "benchmark_datasets/gtfs_madrid_compact.yaml"


def fixture(tmp_path, *, scenario="target", invalid=False):
    task_dir = tmp_path / "task"
    task = prepare_task(root=ROOT, manifest=MANIFEST, task_id="eval-test",
                        scenario=scenario, ontology_set="gtfs" if scenario == "target" else None,
                        context=ContextSelection(), out_dir=task_dir)
    sub = tmp_path / "candidate"
    sub.mkdir()
    with (sub / "mapping.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REQUIRED_COLUMNS)
        writer.writeheader()
        writer.writerow({"Data Reference": "agency.csv missing" if invalid else "agency.csv agency_id",
                         "Ontology Property": "gtfs:id", "Entity Class": "gtfs:Agency",
                         "Subject Generation": "http://example.org/agency/{agency_id}",
                         "Datatype": "xsd:string"})
    if scenario == "target":
        ontologies = {"source": "benchmark", "ontology_set": "gtfs",
                      "used": [f.path for f in task.inputs.ontologies]}
    else:
        (sub / "ontology.ttl").write_text(
            "@prefix gtfs: <http://vocab.gtfs.org/terms#> .\n"
            "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
            "gtfs:Agency a owl:Class . gtfs:id a owl:DatatypeProperty .\n", encoding="utf-8")
        ontologies = {"source": "candidate", "files": ["ontology.ttl"]}
    submission = SubmissionManifest(task_id=task.task_id, task_sha256=task.fingerprint(),
                                    system_id="fixture", mapping="mapping.csv", ontologies=ontologies)
    write_manifest(sub / "submission.json", submission)
    return task_dir, sub


@pytest.mark.integration
def test_real_m1_and_cli(tmp_path):
    task, sub = fixture(tmp_path)
    out = tmp_path / "run"
    original = (sub / "mapping.csv").read_bytes()
    result = CliRunner().invoke(app, ["evaluate", "--root", str(ROOT), "--task", str(task),
                                      "--submission", str(sub), "--run-id", "run1", "--out", str(out), "--cq-id", "Q06"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["modules"]["M1"] == "computed"
    report = load_manifest(out / "report.json", EvaluationReport)
    assert report.modules["E1"].status == "partial"
    assert report.modules["E3"].status == "partial"
    assert all(m.value is not None for m in report.metrics if m.metric_id in {"SV1", "SA1", "CS1", "CN1"} and m.stage == "E1")
    sa1 = {m.variant: m for m in report.metrics if m.metric_id == "SA1"}
    assert set(sa1) == {f"{mode}_{avg}" for mode in ("raw", "sim", "hierraw", "hiersim")
                        for avg in ("micro", "macro")}
    for mode in ("raw", "sim", "hierraw", "hiersim"):
        detail = json.loads((out / f"evaluation/E1/sa1_{mode}.json").read_text())
        assert detail["mode"] == mode
        for avg in ("micro", "macro"):
            assert sa1[f"{mode}_{avg}"].value == detail[avg]["f1"]
    assert report.modules["E2"].status == "partial"
    assert (out / "evaluation/E2/cs2_assertions.json").is_file()
    assert (out / "evaluation/E2/cn1.json").is_file()
    semantic = [m for m in report.metrics if m.metric_id in {"SA2", "SA3", "SA4"}]
    defaults = [m for m in semantic if m.variant == "default"]
    assert len(defaults) == 3 and all(m.status == "blocked" for m in defaults)
    evidence = [m for m in semantic if m.variant.startswith("evidence_full_")]
    assert len(evidence) == 7
    assert all(m.status in {"computed", "partial"} and m.value is not None for m in evidence)
    assert (out / "evaluation/E3/score.json").is_file()
    assert (out / "submission/mapping.csv").read_bytes() == original == (sub / "mapping.csv").read_bytes()
    graph = Graph().parse(out / "processing/M1/graph.ttl", format="turtle")
    assert (None, RDF.type, URIRef("http://vocab.gtfs.org/terms#Agency")) in graph
    assert (out / "processing/M1/triplesmap_ir.json").is_file()
    assert json.loads((out / "processing/M1/materialization.json").read_text())["repair_attempted"] is False
    assert (out / "run_metadata.json").is_file()
    assert len(report.submission_sha256) == 64


@pytest.mark.integration
def test_failed_m1_retains_e1(tmp_path):
    task, sub = fixture(tmp_path, invalid=True)
    out = tmp_path / "run"
    report = evaluate_submission(root=ROOT, dataset_manifest=MANIFEST, task=task,
                                 submission=sub, out_dir=out, run_id="invalid")
    assert report.modules["M1"].status == "error"
    assert len([m for m in report.metrics if m.metric_id == "SA1"]) == 8
    assert all(report.modules[s].status == "blocked" for s in ("E2", "M2", "E3"))
    assert (out / "evaluation/E1/sv1.json").exists()
    assert any(m.metric_id == "SV1" and m.value is not None and m.value < 1 for m in report.metrics)
    assert not (out / "processing/M1/graph.ttl").exists()
    assert (out / "processing/M1/error.json").exists()
    with pytest.raises(ContractError, match="fresh"):
        evaluate_submission(root=ROOT, dataset_manifest=MANIFEST, task=task,
                            submission=sub, out_dir=out, run_id="invalid")


@pytest.mark.integration
def test_arbitrary_reference_not_applicable(tmp_path, monkeypatch):
    task, sub = fixture(tmp_path, scenario="arbitrary")
    # Exercise report applicability separately from Morph-KGC integration above.
    def fake_materialize(mapping, graph):
        graph.write_text("", encoding="utf-8")
        return 0
    monkeypatch.setattr("kgc_eval.benchmark_evaluate.materialize_rml", fake_materialize)
    report = evaluate_submission(root=ROOT, dataset_manifest=MANIFEST, task=task,
                                 submission=sub, out_dir=tmp_path / "run", run_id="arbitrary", cq_ids=[])
    assert report.modules["M1"].status == "computed"
    assert len([m for m in report.metrics if m.metric_id == "SA1"]) == 8
    assert all(m.status == "not_applicable" and m.value is None
               for m in report.metrics if m.metric_id in {"SA1", "SA2", "SA3", "SA4"})


@pytest.mark.integration
def test_changed_task_rejected(tmp_path):
    task, sub = fixture(tmp_path)
    (task / "questions.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "run"
    with pytest.raises(ContractError, match="fingerprint mismatch"):
        evaluate_submission(root=ROOT, dataset_manifest=MANIFEST, task=task,
                            submission=sub, out_dir=out, run_id="tampered")
    assert not out.exists()
