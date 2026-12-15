"""The registered target must reproduce the task used by all five saved predictions."""
from pathlib import Path

from kgc_eval.benchmark_contracts import TaskManifest, load_manifest
from kgc_eval.benchmark_resources import prepare_task


def test_transmodel_generation_task(tmp_path):
    root = Path(__file__).resolve().parents[1]
    archive = root / "replay/tasks/exp2-gtfs_madrid_compact-transmodel-cqs.json"
    frozen = load_manifest(archive, TaskManifest)
    task = prepare_task(root=root, manifest="benchmark_datasets/gtfs_madrid_compact.yaml",
                        task_id=frozen.task_id, scenario=frozen.scenario,
                        ontology_set=frozen.ontology_set, context=frozen.context,
                        out_dir=tmp_path / "task")
    assert task == frozen
    assert task.fingerprint() == "bbde5d4b1df2c2772155dfeb357f5c658ae8728a90b8e80cdb5bfc4a42c644cb"
