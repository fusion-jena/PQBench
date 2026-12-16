"""Recreate and verify a single PQBench paper prompt locally. No model calls."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from kgc_eval.benchmark_contracts import TaskManifest, checked_file, load_manifest
from kgc_eval.benchmark_resources import prepare_task
from prompt_ontology import annotation_protection_v2, compact_v2, parse_turtle

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "docs" / "prompts"
# Original Turtle labels for the only file with two auto-generated prefixes.
PREFIXES = {
    "ontologies/tm-organisations.ttl": {
        "ns1": "http://creativecommons.org/ns#",
        "ns2": "https://w3id.org/transmodel/organisations#",
    }
}


def render(task, directory, version):
    template = (PROMPTS / "template.txt").read_text(encoding="utf-8")
    if version == "target-json-pilot-v5-compact":
        start = template.index("=== BEGIN ADDITIONAL_CONTEXT_INSTRUCTIONS")
        end = template.index("=== BEGIN CQ_INSTRUCTIONS")
        template = template[:start] + template[end:]
    elif version != "target-json-pilot-v6-context":
        raise ValueError(f"Unknown prompt version {version}")

    inputs = task.inputs
    groups = {
        "MAPPING_SPECIFICATION": [task.mapping_specification],
        "SOURCE_DATA": inputs.data,
        "TARGET_ONTOLOGY": inputs.ontologies,
        "METADATA": inputs.metadata,
        "PUBLICATION": inputs.publications,
        "ONTOLOGY_DOCUMENTATION": inputs.ontology_documentation,
        "COMPETENCY_QUESTIONS": [inputs.competency_questions],
    }
    files = {f.path: checked_file(directory, f.path).read_bytes()
             for group in groups.values() for f in group}
    graphs = {f.path: parse_turtle(files[f.path], "urn:kgc:ontology:" + f.path)
              for f in inputs.ontologies}
    annotations, protection = annotation_protection_v2(graphs.values())
    pieces = []
    for line in template.splitlines(keepends=True):
        if not line.startswith("{{"):
            pieces.append(line)
            continue
        kind = line.strip()[2:-2]
        sections = []
        for item in groups[kind]:
            raw = files[item.path]
            if kind == "TARGET_ONTOLOGY":
                body, _ = compact_v2(raw, graphs[item.path], annotations, protection,
                                     prefixes=PREFIXES.get(item.path))
            else:
                body = raw.decode("utf-8")
            label = kind + " " + json.dumps(item.path, ensure_ascii=False)
            sections.append(f"=== BEGIN {label} ===\n{body}\n=== END {label} ===\n")
        pieces.append("\n".join(sections))
    return "".join(pieces).encode("utf-8")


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
        prompt = render(task, directory, record["prompt_version"])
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
