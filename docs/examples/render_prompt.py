"""Recreate and verify a single PQBench paper prompt locally. No model calls."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from kgc_eval.benchmark_contracts import TaskManifest, load_manifest
from kgc_eval.benchmark_resources import prepare_task
from kgc_eval.benchmark_prompt import render

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "docs" / "prompts"


def main():
    records = json.loads((PROMPTS / "fingerprints.json").read_bytes())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=sorted(records))
    parser.add_argument("--out", type=Path, help="New UTF-8 prompt file. Omit to verify only.")
    args = parser.parse_args()
    record = records[args.task]
    task = load_manifest(ROOT / "replay/tasks" / (args.task + ".json"), TaskManifest)
    if task.task_id != args.task or task.fingerprint() != record["task_sha256"]:
        parser.error("Archived task fingerprint mismatch")
    rows = json.loads((ROOT / "replay/expected.json").read_bytes())
    manifest, = {r["dataset_manifest"] for r in rows if r["task_id"] == args.task}
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work) / "task"
        rebuilt = prepare_task(root=ROOT, manifest=manifest, task_id=args.task,
                               scenario=task.scenario, ontology_set=task.ontology_set,
                               context=task.context, out_dir=directory)
        if rebuilt != task:
            parser.error("Reconstructed resources differ from the archived task")
        prompt = render(task, directory, record["prompt_version"], PROMPTS / "template.txt")
    digest = hashlib.sha256(prompt).hexdigest()
    if digest != record["prompt_sha256"]:
        parser.error(f"Prompt SHA-256 mismatch ({digest}). Check constraints and input bytes.")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("xb") as stream:
            stream.write(prompt)
    print(f"Verified {args.task} ({len(prompt)} bytes) {digest}")


if __name__ == "__main__":
    main()
