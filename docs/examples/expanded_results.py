"""Build the expanded PQBench tables or export all archived variants. Standard library only."""
import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs/RESULTS.md"
SYSTEMS = {
    "glm52": "GLM",
    "qwen38-27b": "Qwen 27B",
    "qwen38-flash-next-125b": "Qwen 125B",
    "deepseek-v41-flash": "DeepSeek",
    "apertus70b": "Apertus",
}
PANELS = {
    "exp1": ("Baseline", "GTFS and ePO are the supplied targets. The two references are provisional."),
    "exp2": ("Ontology swap", "Transmodel replaces GTFS on the same Madrid records and 17 questions. "
             "There is no compatible Transmodel reference. Compare with Madrid in Experiment 1."),
    "exp3": ("Context enrichment", "These are **absolute enriched scores**. For paired changes against "
             "strict baselines see [Table 2, panel (c)](REVIEWER_GUIDE.md#read-the-columns). "
             "The recovered Madrid Apertus baseline is excluded from paired changes."),
}

INTRO = """# Expanded results

[Experiment 1](#experiment-1) · [Experiment 2](#experiment-2) · [Experiment 3](#experiment-3) · [Column guide](#column-guide) · [Export all variants](#export-all-variants)

These tables cover all 22 selected predictions in the [paper archive](../replay/expected.json).
The mapping tables include every prediction. The graph and answer tables include the 14 successful materializations.
Select a system in the mapping table to inspect its submitted mapping.

**Reading the scores.** Values are percentages rounded to one decimal, except for verdicts, counts and fractions.
A dagger (†) marks a partial result. A dash (—) means no score is available. N/A means the measure does not apply.
Measured zeroes are included in the tables. All materializations use strict M1. The labels *recovered* and *assisted*
describe [response extraction](PROMPTS.md) before M1.

**Why the extra columns matter.** In Experiment 2, GLM and DeepSeek both answer 14 of 17 questions exactly.
GLM matches 365 of 1,180 expected tuples and DeepSeek matches 1,143. PQ3 weights questions equally,
whereas PQ4 pools tuples. Inspect both before drawing conclusions about answer quality.
"""

GUIDE = """## Column guide

See [definitions and coverage](METRICS.md) for all 22 metric IDs. The separate BLINKG comparison and paired changes are in the [paper tables](REVIEWER_GUIDE.md#reconstruct-table-2).

| Columns | Archived evidence and interpretation |
|---|---|
| SV1, SA1, CM1 | E1 mapping checks (`micro`), exact mapping F1 (`raw_micro`) and required source-field coverage (`micro`). |
| CS1 I/U, CS2 I/U | Incompatible and unknown shares of applicable checks. E1 uses `criteria` and E2 uses `assertion_diagnostics`. Lower incompatible shares are preferable. Unknowns indicate limited evidence. |
| M1, SV2 | Materialization status and E2 strict RDF validation (`default`). A graph can materialize and fail validation. |
| CN1–CN5 | E2 schema conciseness (`micro`), identity duplication freedom and collision freedom (`default`), E1 duplicate generation freedom (CN4, `default`), and E2 property-value conciseness (`equivalent_micro`). |
| CM2, CM3 | E2 information recovery (`anchored_micro`) and population coverage (`default`). A limited evidence subset never replaces a blocked default. |
| SA2, SA3, SA4 | E2 assertion F1, restricted entailment F1 and mean neighborhood F1. Full scope includes unmatched evidence. Aligned scope restricts the comparison to aligned evidence. |
| PQ1–PQ3 | E3 macro precision, recall and F1 over questions. PQ3 averages question-level F1 scores. |
| PQ4 | Pooled tuple precision, recall and F1. Counts give matched, returned and expected tuples in that order. |
| PQ5 | Exact answer sets over eligible questions. All PQ columns use the full-task `default` variant. |

The archive has full-scope SA2–SA4 entries only for the six baseline graphs. Other experiments have no archived scores for these variants.
The OWL variant of SA3 is blocked. Neither dataset supports PQ6. CS2 assertion checks describe local evidence and cannot establish logical consistency.

## Export all variants

From the repository root, use Python 3.12. No model calls, Java tools or third-party packages are needed.

```sh
python docs/examples/expanded_results.py --check
python docs/examples/expanded_results.py --csv out/all-metrics.csv
```

The first command compares this page with the archive using the [table generator](examples/expanded_results.py). The second writes a fresh CSV with one row per archived metric entry, including unavailable results.
Filter by `task_id`, `system_id`, `stage`, `metric_id` and `variant`. The `value_json` column preserves fractions on their original scale, structured values and nulls.
A missing variant has no row. The [archive](../replay/expected.json) records the original evaluation, so a newer replay may produce additional diagnostics.
"""


def load():
    rows = json.loads((ROOT / "replay/expected.json").read_bytes())
    if len({(r["task_id"], r["system_id"]) for r in rows}) != len(rows) or len(rows) != 22:
        raise ValueError("Expected 22 distinct task/system pairs")
    for row in rows:
        index = {(m["stage"], m["metric_id"], m["variant"]): m for m in row["metrics"]}
        if len(index) != len(row["metrics"]):
            raise ValueError("Duplicate archived metric")
        row["index"] = index
        row["dataset"] = {"gtfs": "Madrid", "epo": "PPDS"}[row["task_id"].split("-")[1].split("_")[0]]
    return sorted(rows, key=lambda r: (r["task_id"][:4], r["dataset"], list(SYSTEMS).index(r["system_id"])))


def score(row, stage, name, variant="default", field=None):
    item = row["index"].get((stage, name, variant))
    if not item or item["status"] not in ("computed", "partial"):
        return "N/A" if item and item["status"] == "not_applicable" else "—"
    value = item["value"]
    mark = "†" if item["status"] == "partial" else ""
    if name in ("CS1", "CS2"):
        totals = value["totals"]
        return "/".join(f"{100 * totals[k] / totals['applicable']:.1f}"
                        for k in ("incompatible", "unknown")) + mark
    if name == "SV2":
        return {0: "Fail", 1: "Pass"}[value] + mark
    if name == "PQ5":
        n = 17 if row["dataset"] == "Madrid" else 10
        return f"{round(n * value)}/{n}" + mark
    if field == "counts":
        return " / ".join(str(value[k]) for k in ("matched", "candidate_total", "gold_total")) + mark
    number = value[field] if field else value
    return f"{100 * number:.1f}" + mark


def table(title, header, rows, columns, mapping=False):
    yield f"### {title}\n"
    yield "| Dataset | System | " + " | ".join(header) + " |"
    yield "|---|---|" + "---:|" * len(header)
    for row in rows:
        name = SYSTEMS[row["system_id"]]
        values = [score(row, *column) for column in columns]
        if mapping:
            name = f"[{name}](../replay/submissions/{row['task_id']}/{row['system_id']}/mapping.csv)"
            if row["condition"] != "strict":
                name += f" *{row['condition']}*"
            values.append({"computed": "Pass", "error": "Fail"}[row["m1_status"]])
        if len(values) != len(header):
            raise ValueError("Wrong number of columns")
        yield "| " + " | ".join([row["dataset"], name, *values]) + " |"
    yield ""


def render(rows):
    yield INTRO
    for i, (prefix, (label, note)) in enumerate(PANELS.items(), 1):
        panel = [r for r in rows if r["task_id"].startswith(prefix)]
        graphs = [r for r in panel if r["m1_status"] == "computed"]
        yield f"## Experiment {i}\n"
        yield f"**{label}.** {note} {len(graphs)} of {len(panel)} mappings materialized.\n"
        yield from table("Mapping checks", ["SV1", "SA1", "CS1 I/U", "CN4", "CM1", "M1"], panel, [
            ("E1", "SV1", "micro"), ("E1", "SA1", "raw_micro"), ("E1", "CS1", "criteria"),
            ("E1", "CN4"), ("E1", "CM1", "micro")], mapping=True)
        yield from table("Graph quality", ["SV2", "CS2 I/U", "CN1", "CN2", "CN3", "CN5", "CM2", "CM3"], graphs, [
            ("E2", "SV2"), ("E2", "CS2", "assertion_diagnostics"), ("E2", "CN1", "micro"),
            ("E2", "CN2"), ("E2", "CN3"), ("E2", "CN5", "equivalent_micro"),
            ("E2", "CM2", "anchored_micro"), ("E2", "CM3")])
        if prefix == "exp1":
            yield from table("Semantic accuracy", ["SA2 full", "SA2 aligned", "SA2 hier.", "SA3", "SA4", "SA4 hier."], graphs, [
                ("E2", "SA2", "evidence_full_raw_micro"), ("E2", "SA2", "aligned_raw_micro"),
                ("E2", "SA2", "evidence_full_hier_micro"), ("E2", "SA3", "evidence_full_restricted"),
                ("E2", "SA4", "evidence_full_raw"), ("E2", "SA4", "evidence_full_hier")])
            yield ("SA2 uses micro-F1. All columns use full scope except SA2 aligned. Hier. denotes hierarchy-aware scoring. "
                  "Madrid SA3 zeroes reflect the [observed inconsistency rule](../src/kgc_eval/benchmark_semantic.py). "
                  "The evaluator assigns zero when it observes inconsistency after a consistent baseline.\n")
        yield from table("Question answering", ["PQ1", "PQ2", "PQ3", "PQ4 P", "PQ4 R", "PQ4 F1", "Tuples", "PQ5"], graphs, [
            ("E3", "PQ1"), ("E3", "PQ2"), ("E3", "PQ3"),
            *(("E3", "PQ4", "default", k) for k in ("precision", "recall", "f1", "counts")), ("E3", "PQ5")])
    yield GUIDE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check the published Markdown against the archive.")
    mode.add_argument("--csv", type=Path, help="Export all variants to a new CSV. Default prints Markdown.")
    args = parser.parse_args()
    rows = load()
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(["task_id", "system_id", "condition", "m1_status", "stage", "metric_id",
                             "variant", "status", "value_json"])
            for row in rows:
                for m in row["metrics"]:
                    writer.writerow([row["task_id"], row["system_id"], row["condition"], row["m1_status"],
                                     m["stage"], m["metric_id"], m["variant"], m["status"],
                                     json.dumps(m["value"], ensure_ascii=False, allow_nan=False)])
        return
    page = "\n".join(render(rows))
    if args.check:
        if page != RESULTS.read_text(encoding="utf-8"):
            parser.error("Expanded results differ from the archive")
        print(f"Verified {len(rows)} predictions and {sum(len(r['metrics']) for r in rows)} metric entries")
    else:
        import sys
        sys.stdout.buffer.write(page.encode("utf-8"))


if __name__ == "__main__":
    main()
