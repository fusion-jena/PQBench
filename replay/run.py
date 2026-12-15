"""Rebuild archived task envelopes and optionally evaluate saved mappings locally."""
import argparse
import json
import math
import tempfile
from pathlib import Path

from kgc_eval.benchmark_contracts import ContractError, SubmissionManifest, TaskManifest, load_manifest, sha256_file
from kgc_eval.benchmark_evaluate import evaluate_submission
from kgc_eval.benchmark_resources import prepare_task

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "replay"


def same(a, b):
    if type(a) in (float, int) and type(b) in (float, int):
        return math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(v, w) for v, w in zip(a, b))
    return type(a) is type(b) and a == b


def compare(row, report):
    observed = {(m.stage, m.metric_id, m.variant): m for m in report.metrics}
    differences = []
    if report.modules["M1"].status != row["m1_status"]:
        differences.append("M1")
    for metric in row["metrics"]:
        key = tuple(metric[k] for k in ("stage", "metric_id", "variant"))
        current = observed.pop(key, None)
        if current is None or current.status != metric["status"]:
            differences.append("/".join(key))
            continue
        value = current.value
        if key[1:] == ("CS2", "reasoning") and isinstance(value, dict) and isinstance(metric["value"], dict):
            value = {k: value[k] for k in metric["value"] if k in value}
        if not same(metric["value"], value):
            differences.append("/".join(key))
    return differences + ["/".join(key) for key in observed]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Fresh run directory. Omit for verification only.")
    parser.add_argument("--robot", type=Path)
    parser.add_argument("--jena-home", type=Path)
    parser.add_argument("--task")
    parser.add_argument("--system")
    args = parser.parse_args()
    rows = [r for r in json.loads((BASE / "expected.json").read_bytes())
            if (not args.task or r["task_id"] == args.task)
            and (not args.system or r["system_id"] == args.system)]
    if not rows:
        parser.error("No archived submission matches these filters")
    verified = []
    summary = []
    with tempfile.TemporaryDirectory() as work:
        for row in rows:
            key, system = row["task_id"], row["system_id"]
            archived = load_manifest(BASE / "tasks" / (key + ".json"), TaskManifest)
            directory = Path(work) / archived.task_id
            if not directory.exists():
                try:
                    built = prepare_task(root=ROOT, manifest=row["dataset_manifest"], task_id=archived.task_id,
                        scenario=archived.scenario, ontology_set=archived.ontology_set, context=archived.context,
                        out_dir=directory)
                except ContractError as exc:
                    parser.error(f"{key}: {exc}. See docs/REPRODUCTION.md for task prerequisites.")
                if built != archived:
                    raise ValueError(f"Archived task mismatch for {key}")
            folder = BASE / "submissions" / key / system
            sub = load_manifest(folder / "submission.json", SubmissionManifest)
            if (sub.system_id != system or sub.local_files() != ["mapping.csv"]
                    or archived.fingerprint() != row["task_sha256"]
                    or sub.verify(archived, directory, folder) != row["submission_sha256"]
                    or sha256_file(folder / sub.mapping) != row["mapping_sha256"]):
                raise ValueError(f"Release fingerprint mismatch for {key}/{system}")
            print(f"Verified {key}/{system} ({row['condition']})", flush=True)
            verified.append((row, directory, folder))

        # Complete every selected input check before starting any expensive evaluations.
        if args.out:
            args.out.mkdir(parents=True, exist_ok=False)
            for row, directory, folder in verified:
                key, system = row["task_id"], row["system_id"]
                print(f"Evaluating {key}/{system}", flush=True)
                report = evaluate_submission(root=ROOT, dataset_manifest=row["dataset_manifest"],
                    task=directory, submission=folder, out_dir=args.out / key / system,
                    run_id=f"{key}-{system}", robot=str(args.robot.resolve()) if args.robot else None,
                    jena_home=str(args.jena_home.resolve()) if args.jena_home else None,
                    m1_profile="strict", reasoner="HermiT", reasoner_timeout=600,
                    riot_timeout=120, cq_timeout=180, sa1_threshold=0.8, sa1_similarity_backend="lexical")
                summary.append({"task": key, "system": system, "condition": row["condition"],
                                "differences": compare(row, report)})
                (args.out / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(rows)} submission bundles")
    if any(entry["differences"] for entry in summary):
        raise SystemExit("Differences recorded in comparison.json")


if __name__ == "__main__":
    main()
