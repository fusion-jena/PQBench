"""Reconstruct the three results panels from the archive or 22 replay reports."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
SYSTEMS = ["glm52", "qwen38-27b", "qwen38-flash-next-125b", "deepseek-v41-flash", "apertus70b"]
COLUMNS = ["BL", "SV1", "SA1", "CS1_I", "CS1_U", "CN4", "M1", "SV2", "SA2", "CM2", "PQ4", "PQ5"]


def read_counts():
    with (ROOT / "docs/blinkg_counts.csv").open(encoding="utf-8", newline="") as stream:
        counts = {(r["task_id"], r["system_id"]): r for r in csv.DictReader(stream)}
    if len(counts) != 10:
        raise ValueError("Expected ten BLINKG measurements")
    return counts


def blinkg(row, counts):
    task, system = row["task_id"], row["system_id"]
    record = counts[task, system]
    mapping = ROOT / "replay/submissions" / task / system / "mapping.csv"
    digest = hashlib.sha256(mapping.read_bytes()).hexdigest()
    if not digest == row["mapping_sha256"] == record["mapping_sha256"]:
        raise ValueError(f"BLINKG mapping mismatch for {task}/{system}")
    if "gtfs" in task:
        reference = (ROOT / "datasets/gtfs_compact/MappingTable/gold.csv").read_bytes()
    else:
        # The original PPDS comparison read a Windows checkout.
        reference = (ROOT / "datasets/ppds_curated_v2/reference/reference_mapping.csv").read_bytes()
        reference = reference.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if hashlib.sha256(reference).hexdigest() != record["reference_sha256"]:
        raise ValueError(f"BLINKG reference mismatch for {task}")
    tp, fp, fn = (int(record[k]) for k in ("TP", "FP", "FN"))
    return 2 * tp / (2 * tp + fp + fn)


def extract(row, reports, counts):
    task, system = row["task_id"], row["system_id"]
    if reports:
        path = reports / task / system / "report.json"
        report = json.loads(path.read_bytes())
        for field in ("task_id", "system_id", "task_sha256", "submission_sha256"):
            if report[field] != row[field]:
                raise ValueError(f"{path} differs from archive in {field}")
        m1 = report["modules"]["M1"]["status"]
    else:
        report, m1 = row, row["m1_status"]
    metrics = {(m["stage"], m["metric_id"], m["variant"]): m for m in report["metrics"]}
    partial = []

    def value(stage, name, variant="default"):
        metric = metrics.get((stage, name, variant))
        if not metric or metric["status"] not in ("computed", "partial"):
            return None
        if metric["status"] == "partial":
            partial.append(name)
        return metric["value"]

    cs = value("E1", "CS1", "criteria")
    totals = cs["totals"] if cs else {}
    n = totals.get("applicable")
    pq4 = value("E3", "PQ4")
    pq5 = value("E3", "PQ5")
    eligible = 17 if "gtfs" in task else 10
    scores = {
        "BL": blinkg(row, counts) if task.startswith("exp1") else None,
        "SV1": value("E1", "SV1", "micro"),
        "SA1": value("E1", "SA1", "raw_micro"),
        "CS1_I": totals["incompatible"] / n if n else None,
        "CS1_U": totals["unknown"] / n if n else None,
        "CN4": value("E1", "CN4"),
        "M1": {"computed": "pass", "error": "fail"}.get(m1, m1),
        "SV2": {1: "pass", 0: "fail", None: None}[value("E2", "SV2")],
        "SA2": value("E2", "SA2", "evidence_full_raw_micro") if task.startswith("exp1") else None,
        "CM2": value("E2", "CM2", "anchored_micro"),
        "PQ4": pq4["f1"] if pq4 else None,
        "PQ5": round(pq5 * eligible) if pq5 is not None else None,
    }
    return scores, eligible, " ".join(sorted(partial))


def display(name, score, panel, baseline, eligible):
    if panel == "b" and name in ("BL", "SA1", "SA2"):
        return "n/a"
    if panel == "c" and name in ("BL", "SA2"):
        return "."
    if name == "SV2":
        return score or "--"
    if panel == "c":
        previous = baseline.get(name)
        if name == "M1":
            return f"{previous or 'NA'}->{score}"
        if score is None:
            return "--" if previous is None else "->--"
        if previous is None:
            return f"->{score}" if name == "PQ5" else f"->{score * 100:.1f}"
        delta = score - previous
        if round(delta * 100, 2) == 0:
            return "0"
        return f"{delta:+d}" if name == "PQ5" else f"{100 * delta:+.2f}"
    if score is None:
        return "--"
    if name == "M1":
        return score
    if name == "PQ5":
        return f"{score}/{eligible}"
    return f"{100 * score:.1f}"


def summarize_comparison(archive, reports):
    """Classify the replay runner's differences without suppressing any."""
    expected = {(r["task_id"], r["system_id"]): r for r in archive}
    comparisons = json.loads((reports / "comparison.json").read_bytes())
    seen = set()
    changed = added = 0
    for result in comparisons:
        key = result["task"], result["system"]
        if key in seen or key not in expected or result["condition"] != expected[key]["condition"]:
            raise ValueError(f"Unexpected, repeated or mislabeled run: {key}")
        seen.add(key)
        known = {"/".join((m["stage"], m["metric_id"], m["variant"]))
                 for m in expected[key]["metrics"]}
        for metric in result["differences"]:
            if metric == "M1" or metric in known:
                label = "Changed or missing"
                changed += 1
            else:
                label = "Additional"
                added += 1
            print(label, *key, metric, file=sys.stderr)
    if seen != set(expected):
        raise ValueError(f"Incomplete replay. Missing {sorted(set(expected) - seen)}")
    print(f"{len(seen)} runs, {changed} archived differences, {added} additions", file=sys.stderr)


def build(reports):
    archive = json.loads((ROOT / "replay/expected.json").read_bytes())
    if reports:
        summarize_comparison(archive, reports)
    counts = read_counts()
    baselines = {}
    for row in sorted(archive, key=lambda r: (r["task_id"][:4], "epo" in r["task_id"],
                                               SYSTEMS.index(r["system_id"]))):
        task, system = row["task_id"], row["system_id"]
        panel = {"exp1": "a", "exp2": "b", "exp3": "c"}[task[:4]]
        key = ("gtfs" if "gtfs" in task else "ppds", system)
        scores, eligible, partial = extract(row, reports, counts)
        if panel == "a" and row["condition"] == "strict":
            baselines[key] = scores
        baseline = baselines.get(key, {})
        cells = [display(k, scores[k], panel, baseline, eligible) for k in COLUMNS]
        yield [panel, task, system, row["condition"], *cells, partial]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, help="Complete replay root. BL always uses saved counts.")
    parser.add_argument("--out", type=Path, help="New CSV file. Default is standard output.")
    args = parser.parse_args()
    rows = [["panel", "task_id", "system_id", "condition", *COLUMNS, "partial_metrics"],
            *build(args.reports)]
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8", newline="") as stream:
            csv.writer(stream, lineterminator="\n").writerows(rows)
    else:
        csv.writer(sys.stdout, lineterminator="\n").writerows(rows)


if __name__ == "__main__":
    main()
