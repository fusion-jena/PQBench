"""Release invariants that require no development repository or private v1 data."""
import csv
import json
import runpy
import sys
from collections import Counter
from pathlib import Path

import pytest
from rdflib import Graph

from kgc_eval.benchmark_contracts import SubmissionManifest, TaskManifest, load_manifest, sha256_file
from kgc_eval.benchmark_resources import prepare_task
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.cq_pq_candidate import run
from kgc_eval.materialization.morph import materialize_rml
from kgc_eval.rml_compiler.render_rml import render_rml

ROOT = Path(__file__).resolve().parents[1]
PPDS = ROOT / "datasets/ppds_curated_v2"
REFERENCE = PPDS / "reference"
REPLAY = ROOT / "replay"


def test_v2_projection():
    def read(table):
        with (PPDS / "InputData" / table).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    ids = [row["identifier_value"] for row in read("buyer_identifiers.csv")]
    if sorted(ids) != [f"DUMMY-BUYER-ID-{i:03d}" for i in range(1, 20)]:
        pytest.fail("Unexpected buyer identifier projection")
    assert sum("DUMMY-BUYER-ID-" in row["procedure_id"] for row in read("procedures.csv")) == 1
    assert all(set(row) == {"winner_key"} for row in read("winners.csv"))
    assert not list(ROOT.rglob("privacy_projection.json"))


def require_linked_gtfs():
    source = ROOT / "datasets/gtfs_compact/context/04_ontology_documentation.md"
    if not source.exists() and not source.is_symlink():
        pytest.skip("Linked GTFS context absent. See docs/REPRODUCTION.md to restore it.")


def test_archive_inventory_and_mapping_hashes():
    records = json.loads((REPLAY / "expected.json").read_bytes())
    assert Counter(row["task_id"][:4] for row in records) == {"exp1": 10, "exp2": 5, "exp3": 7}
    assert [(row["task_id"], row["system_id"]) for row in records if row["condition"] == "recovered"] == [
        ("exp1-gtfs_madrid_compact-cqs", "apertus70b")
    ]
    assert len({(row["task_id"], row["system_id"]) for row in records}) == 22
    assert sum(len(row["metrics"]) for row in records) == 1509
    for task_file in (REPLAY / "tasks").glob("*.json"):
        task = load_manifest(task_file, TaskManifest)
        assert task_file.stem == task.task_id
        group = [row for row in records if row["task_id"] == task.task_id]
        assert group
        for row in group:
            assert row["task_sha256"] == task.fingerprint()
            folder = REPLAY / "submissions" / task.task_id / row["system_id"]
            sub = load_manifest(folder / "submission.json", SubmissionManifest)
            assert (sub.task_id, sub.task_sha256) == (task.task_id, row["task_sha256"])
            assert sub.system_id == row["system_id"]
            assert sub.local_files() == ["mapping.csv"]
            assert sha256_file(folder / sub.mapping) == row["mapping_sha256"]
    assert {p.stem for p in (REPLAY / "tasks").glob("*.json")} == {r["task_id"] for r in records}


@pytest.mark.parametrize("task_id", sorted(p.stem for p in (REPLAY / "tasks").glob("*.json")))
def test_archived_tasks_and_mapping_envelopes(task_id, tmp_path):
    if task_id == "exp3-gtfs_madrid_compact-context":
        require_linked_gtfs()
    task = load_manifest(REPLAY / "tasks" / f"{task_id}.json", TaskManifest)
    records = json.loads((REPLAY / "expected.json").read_bytes())
    group = [row for row in records if row["task_id"] == task_id]
    directory = tmp_path / task_id
    built = prepare_task(root=ROOT, manifest=group[0]["dataset_manifest"], task_id=task_id,
                         scenario=task.scenario, ontology_set=task.ontology_set,
                         context=task.context, out_dir=directory)
    assert built == task
    for row in group:
        folder = REPLAY / "submissions" / task_id / row["system_id"]
        sub = load_manifest(folder / "submission.json", SubmissionManifest)
        assert sub.verify(task, directory, folder) == row["submission_sha256"]


def test_replay_checks_every_selected_submission_before_scoring(tmp_path, monkeypatch):
    from kgc_eval import benchmark_evaluate

    original = SubmissionManifest.verify
    verified = []

    def mismatch_on_second(sub, *args):
        digest = original(sub, *args)
        verified.append(sub.system_id)
        return digest if len(verified) == 1 else "invalid"

    out = tmp_path / "run"
    script = REPLAY / "run.py"
    monkeypatch.setattr(SubmissionManifest, "verify", mismatch_on_second)
    monkeypatch.setattr(benchmark_evaluate, "evaluate_submission",
                        lambda **kw: pytest.fail("Scoring started before verification finished"))
    monkeypatch.setattr(sys, "argv", [str(script), "--task", "exp1-gtfs_madrid_compact-cqs",
                                      "--out", str(out)])
    with pytest.raises(ValueError, match="Release fingerprint mismatch"):
        runpy.run_path(str(script), run_name="__main__")
    assert len(verified) == 2
    assert not out.exists()


@pytest.mark.integration
def test_ppds_reference_materialization(tmp_path):
    prefixes = {k: str(v) for k, v in Graph().parse(REFERENCE / "prefixes.ttl").namespaces() if k}
    sources = sorted((PPDS / "InputData").glob("*.csv"))
    ir = blinkg_table_to_triplesmap_ir(REFERENCE / "reference_mapping.csv", sources,
        working_dir=tmp_path / "compiler_sources", extra_prefixes=prefixes)
    rml = tmp_path / "mapping.rml.ttl"
    rml.write_text(render_rml(ir), encoding="utf-8")
    graph = tmp_path / "materialized.ttl"
    materialize_rml(rml, graph)
    actual = Graph().parse(graph)
    assert len(actual) == 1776
    assert set(actual) == set(Graph().parse(REFERENCE / "materialized.ttl"))


@pytest.mark.integration
def test_indexed_ppds_answers_against_v2_gold(tmp_path):
    score = run(mapping=REFERENCE / "reference_mapping.csv", graph=REFERENCE / "materialized.ttl",
                prefixes=REFERENCE / "prefixes.ttl", out_dir=tmp_path / "indexed",
                contract_path=PPDS / "contract.json", cq_ids=["Q05", "Q06"], timeout=45)
    results = {q["id"]: q for q in score["questions"]}
    for key, matched in [("Q05", 19), ("Q06", 1)]:
        assert results[key]["status"] == "answered"
        assert results[key]["exact"] and results[key]["matched"] == matched
        cmd = json.loads((tmp_path / "indexed" / key / "invocation.json").read_bytes())["command"]
        assert cmd[cmd.index("--execution-backend") + 1] == "indexed"


@pytest.mark.parametrize("enriched", [False, True], ids=["baseline", "enriched"])
@pytest.mark.parametrize("dataset,required", [
    ("gtfs_madrid_compact", "datasets/gtfs_compact/sampling_report.json"),
    ("epo_ppds_curated", "datasets/ppds_curated_v2/reference/prefixes.ttl"),
])
def test_isolated_resource_closure(dataset, required, enriched, tmp_path):
    """The experiment must run from its declared files without the developer checkout."""
    import shutil

    from kgc_eval.benchmark_contracts import ContractError
    from kgc_eval.benchmark_evaluate import resource_inventory
    from kgc_eval.benchmark_resources import load_dataset

    if enriched and dataset == "gtfs_madrid_compact":
        require_linked_gtfs()
    manifest = f"replay/context/{dataset}.json" if enriched else f"benchmark_datasets/{dataset}.yaml"
    ds = load_dataset(ROOT, manifest)
    bundle = tmp_path / Path(manifest).stem / Path(manifest).suffix[1:]
    resources = {f["path"] for f in resource_inventory(ROOT, manifest, ds)}
    assert required in resources
    assert required not in ds.candidate_paths()
    for name in resources.union(ds.candidate_paths()):
        target = bundle / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    assert load_dataset(bundle, manifest) == ds
    (bundle / required).unlink()
    with pytest.raises(ContractError, match=Path(required).name):
        load_dataset(bundle, manifest)
