"""Provisional source-aligned pragmatic-quality scorer (PQ1–PQ5 + diagnostics).

No RDF representation is inferred here. The candidate adapter must first
execute its query and export source-aligned answer rows; unsupported query
generation is NEVER silently treated as demonstrated information loss.
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from kgc_eval import cq_dataset as dataset
from kgc_eval.cq_characterization import describe_question, describe_set
from kgc_eval.cq_dataset import CONTRACT, ScoreError, ensure, read, sha

OUT = Path("reports/gtfs_release_rc1/pq_rc1/score.json")
UNRESOLVED_KINDS = {
    "mapping_evidence_insufficient", "planner_unsupported",
    "planner_ambiguous", "identity_alignment_failed", "query_timeout",
    "execution_error", "no_candidate_result", "normalization_error", "other",
}


def normalize_value(value, field: str, kind: str, *, candidate: bool = False):
    """Canonical immutable JSON-friendly slot. Never conflate IDs with numbers."""
    if (candidate and kind != "identity" and isinstance(value, dict)
            and set(value) == {"invalid_candidate_value"}):
        observed = value["invalid_candidate_value"]
        ensure(isinstance(observed, list) and observed and observed[0] in (
            "__mismatched_prepared_value__", "__unmapped_candidate_code_iri__",
        ), f"{field}: invalid candidate value diagnostic")
        return ("invalid_candidate_value", json.dumps(observed, sort_keys=True))
    if value is None:
        return ("null",)
    if kind == "identity":
        ensure(isinstance(value, list) and value and
               all(isinstance(x, str) for x in value),
               f"{field}: identity must be a list of original source-key strings")
        return ("identity", *value)
    if kind == "lexical":
        ensure(isinstance(value, str), f"{field}: lexical value must be a string")
        return ("lexical", value)
    ensure(kind == "numeric", f"{field}: unknown field normalization kind {kind}")
    ensure(isinstance(value, (str, int, float)) and
           not isinstance(value, bool),
           f"{field}: numeric field needs a string or number")
    try:
        num = Decimal(str(value))
    except InvalidOperation as exc:
        raise ScoreError(f"{field}: invalid numeric answer {value!r}") from exc
    ensure(num.is_finite(), f"{field}: numeric value is not finite")
    return ("numeric", str(num.normalize()))


def canonical_rows(rows: list, spec: dict, field_types: dict, *,
                   candidate: bool = False) -> list[tuple]:
    ensure(isinstance(rows, list), "Answer rows must be an array")
    fields = spec["select"]
    ensure(set(field_types) == set(fields),
           f"Field-kind contract does not match projection {fields}")
    output = []
    for index, row in enumerate(rows):
        ensure(isinstance(row, list) and len(row) == len(fields),
               f"Answer row {index} has wrong projection width")
        output.append(tuple(
            normalize_value(value, field, field_types[field], candidate=candidate)
            for field, value in zip(fields, row)))
    return output


def sequence_key(row: list, fields: list[str], field: str,
                 allow_blank_zero: bool):
    raw = row[fields.index(field)]
    if allow_blank_zero and raw == "":
        return Decimal(0)
    ensure(isinstance(raw, (int, float, str)) and
           not isinstance(raw, bool),
           f"Ordering field {field} must be numeric")
    try:
        number = Decimal(str(raw))
    except InvalidOperation as exc:
        raise ScoreError(f"Invalid numeric ordering key {raw}") from exc
    ensure(number.is_finite(), "Nonfinite numeric ordering key")
    return number


def ordering_key(row: list, fields: list[str], policy: dict):
    result = []
    for field in policy["key"]:
        if field in policy.get("numeric_columns", []):
            result.append(sequence_key(row, fields, field,
                policy.get("blank_sequence_zero", False)))
        else:
            raw = row[fields.index(field)]
            ensure(isinstance(raw, list) and
                   all(isinstance(x, str) for x in raw),
                   f"Ordering field {field} must be source identity")
            result.append(tuple(raw))
    return tuple(result)


def check_order(rows: list, spec: dict, policy: dict | None) -> bool:
    if policy is None:
        return True
    fields = spec["select"]
    try:
        keys = [ordering_key(row, fields, policy) for row in rows]
    except ScoreError:
        return False
    # Ordering checks are evaluated only on raw candidate order.
    return keys == sorted(keys)


def compute_answer(gold_rows: list, answer_rows: list, spec: dict,
                   field_types: dict, order_policy: dict | None) -> dict:
    g = canonical_rows(gold_rows, spec, field_types)
    a = canonical_rows(answer_rows, spec, field_types, candidate=True)
    distinct = bool(spec.get("distinct", False))
    g_counts = Counter(g)
    a_counts = Counter(a)
    raw_duplicate_count = sum(n - 1 for n in a_counts.values() if n > 1)
    if distinct:
        g_counts = Counter({row: 1 for row in g_counts})
        a_counts = Counter({row: 1 for row in a_counts})
    g_total = sum(g_counts.values())
    a_total = sum(a_counts.values())
    matched = sum(min(n, g_counts.get(row, 0)) for row, n in a_counts.items())
    if g_total == 0 and a_total == 0:
        precision = recall = 1.0
    elif g_total == 0 or a_total == 0:
        precision = recall = 0.0
    else:
        precision = matched / a_total
        recall = matched / g_total
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    order_ok = check_order(answer_rows, spec, order_policy)
    duplicate_contract_ok = not distinct or raw_duplicate_count == 0
    exact = a_counts == g_counts and order_ok and duplicate_contract_ok
    return {
        "precision": precision, "recall": recall, "f1": f1,
        "exact": exact, "ordering_ok": order_ok,
        "distinct_contract_ok": duplicate_contract_ok,
        "raw_duplicate_count": raw_duplicate_count,
        "matched": matched, "candidate_cardinality": a_total,
        "gold_cardinality": g_total,
        "missing_cardinality": sum((g_counts - a_counts).values()),
        "extra_cardinality": sum((a_counts - g_counts).values()),
        "comparison_mode": "set" if distinct else "multiset",
    }


def score(*, candidate_dir: Path, contract_path: Path = CONTRACT,
          output: Path | None = OUT, missing_is_unresolved: bool = True) -> dict:
    return score_dataset(dataset.load(contract_path), candidate_dir, output)


def score_dataset(contract: dataset.DatasetContract, candidate_dir: Path,
                  output: Path | None = None) -> dict:
    ids = contract.eligible
    golden = contract.gold_entries()
    ann, inst = contract.questions, contract.instances
    errors = []
    by_reason: Counter = Counter()
    by_stage: Counter = Counter()
    evaluated = []
    summary_rows = []
    pipeline_rows = []
    descriptions = []
    for id_ in ids:
        entry = golden[id_]
        gold_path = contract.gold_root / entry["gold"]
        ensure(sha(gold_path) == entry["sha256"],
               f"{id_}: gold SHA256 mismatch")
        gold = read(gold_path)
        ensure(gold["id"] == id_ and gold["gold_release"] == contract.release
               and gold["parameters"] == inst[id_]["primary_parameters"] and
               gold["question"] == inst[id_]["question"] and
               gold["answer_specification"] == ann[id_]["answer"],
               f"{id_}: reviewed fixed source-gold contract drift")
        ensure(gold["row_count"] == len(gold["rows"]),
               f"{id_}: gold row count drift")
        candidate_path = Path(candidate_dir) / f"{id_}.json"
        if candidate_path.exists():
            record = read(candidate_path)
            ensure(record.get("id") == id_, f"{id_}: candidate record ID mismatch")
            status = record.get("status")
            ensure(status in contract.statuses,
                   f"{id_}: invalid candidate status {status}")
        else:
            record = {
                "id": id_, "status": "unresolved",
                "reason_kind": "no_candidate_result",
                "stage": "input_collection",
                "details": "No source-aligned result artifact was supplied",
            }
            status = "unresolved"
        result = {
            "id": id_, "status": status, "gold_rows": len(gold["rows"]),
            "gold_sha256": entry["sha256"],
        }
        if status == "answered":
            ensure("rows" in record, f"{id_}: answered needs result rows")
            metric = compute_answer(
                gold["rows"], record["rows"], gold["answer_specification"],
                contract.field_semantics[id_],
                contract.ordering.get(id_))
            result.update(metric)
            evaluated.append(result)
        elif status == "missing_adjudicated":
            evidence = record.get("evidence")
            ensure(isinstance(evidence, dict) and
                   all(isinstance(evidence.get(x), str) and evidence[x].strip()
                       for x in ("reviewer", "method", "artifact", "summary")),
                   f"{id_}: missing information requires independent adjudication fields")
            # This is a recorded claim, not a proof checked by this scorer.
            result.update({
                "precision": 0.0, "recall": 0.0, "f1": 0.0,
                "exact": False, "ordering_ok": None,
                "matched": 0, "candidate_cardinality": 0,
                "gold_cardinality": len(gold["rows"]),
                "adjudication_recorded_not_cryptographically_verified": True,
            })
            evaluated.append(result)
        else:
            reason = record.get("reason_kind", "other")
            ensure(reason in UNRESOLVED_KINDS,
                   f"{id_}: unknown evaluator failure reason {reason}")
            stage = record.get("stage", "unspecified")
            ensure(isinstance(stage, str) and stage.strip(),
                   f"{id_}: invalid error stage")
            by_reason[reason] += 1
            by_stage[stage] += 1
            result.update({
                "reason_kind": reason, "stage": stage,
                "details": record.get("details", ""),
                "artifact": record.get("artifact"),
                "precision": None, "recall": None,
                "f1": None, "exact": None,
            })
            errors.append({
                "id": id_, "reason_kind": reason, "stage": stage,
                "details": record.get("details", ""),
                "artifact": record.get("artifact"),
            })
        summary_rows.append(result)
        # Manuscript answer-set semantics are separate from the RC1
        # set/multiset/order-aware diagnostics above. A failed attempted
        # pipeline is zero, not evidence that the underlying KG lacks facts.
        set_spec = {**gold["answer_specification"], "distinct": True}
        gold_count = len(set(canonical_rows(gold["rows"], set_spec, contract.field_semantics[id_])))
        descriptions.append(describe_question(ann[id_], contract.field_semantics[id_],
                            raw_gold_rows=len(gold["rows"]), canonical_gold_rows=gold_count,
                            gold_sha256=entry["sha256"]))
        if status == "answered":
            observed = compute_answer(gold["rows"], record["rows"], set_spec,
                                      contract.field_semantics[id_], None)
            # Duplicate answer tuples are removed in the manuscript.
            observed["exact"] = (observed["matched"] == observed["gold_cardinality"]
                                 == observed["candidate_cardinality"])
            pipeline_rows.append({"id": id_, "status": "answered", **observed})
        elif status == "unresolved" and result["reason_kind"] == "no_candidate_result":
            pipeline_rows.append({"id": id_, "status": "not_attempted_or_missing_artifact",
                                  "gold_cardinality": gold_count})
        else:
            pipeline_rows.append({"id": id_, "status": "failed" if status == "unresolved" else status,
                                  "reason_kind": result.get("reason_kind"),
                                  "precision": 0.0, "recall": 0.0, "f1": 0.0, "exact": False,
                                  "matched": 0, "candidate_cardinality": 0, "gold_cardinality": gold_count})

    n = len(ids)
    exact = sum(v["exact"] is True for v in summary_rows)
    missing = sum(v["status"] == "missing_adjudicated" for v in summary_rows)
    unresolved = len(errors)
    attempted_nonexact = sum(
        v["status"] == "answered" and not v["exact"] for v in summary_rows)
    def avg(key):
        return sum(v[key] for v in evaluated) / len(evaluated) if evaluated else None
    micro = None
    if evaluated:
        m = sum(v["matched"] for v in evaluated)
        a = sum(v["candidate_cardinality"] for v in evaluated)
        g = sum(v["gold_cardinality"] for v in evaluated)
        if a == g == 0:
            mp = mr = 0.0 if missing else 1.0
        elif not a or not g:
            mp = mr = 0.0
        else:
            mp, mr = m/a, m/g
        mf = 2*mp*mr/(mp+mr) if mp+mr else 0.0
        micro = {"precision": mp, "recall": mr, "f1": mf,
                 "matched": m, "candidate_total": a, "gold_total": g}
    result = {
        "protocol": dataset.PROTOCOL,
        "release": contract.release,
        "provisional": True,
        "source_only_gold_verified_by_sha256": True,
        "denominators": {
            "eligible": n, "evaluated": len(evaluated),
            "unresolved": unresolved, "adjudicated_missing": missing,
            "answered": sum(v["status"] == "answered" for v in summary_rows),
        },
        "pq1_macro_correctness": avg("precision"),
        "pq2_macro_completeness": avg("recall"),
        "pq3_macro_f1": avg("f1"),
        "pq4_micro": micro,
        "pq5_exact_satisfaction_evaluated": (
            exact / len(evaluated) if evaluated else None
        ),
        "pq5_exact_satisfaction_bounds_all_eligible": {
            "lower": exact/n,
            "upper": (exact+unresolved)/n,
        },
        "pq6_hierarchy_aware": contract.pq6,
        "coverage_diagnostics": {
            "demonstrated_exact_cq_count": exact,
            "demonstrated_exact_fraction": exact/n,
            "upper_bound_not_adjudicated_missing_fraction": (n-missing)/n,
            "attempted_but_nonexact_count": attempted_nonexact,
            "unresolved_count": unresolved,
            "missing_adjudicated_count": missing,
            "NOTE": "Bounds reflect evidence state, not a proof of answerability",
        },
        "evaluator_error_analysis": {
            "by_reason_kind": dict(sorted(by_reason.items())),
            "by_stage": dict(sorted(by_stage.items())),
            "cases": errors,
        },
        "questions": summary_rows,
        "pipeline_answer_sets": aggregate_pipeline(pipeline_rows),
        "cq_characterization": describe_set(contract.release, descriptions,
                                            sorted(set(contract.questions)-set(ids))),
    }
    if output is not None:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((json.dumps(result, indent=2, ensure_ascii=False)
                            + "\n").encode("utf-8"))
    return result


def aggregate_pipeline(rows):
    """Manuscript PQ1–PQ5: answer sets, all attempted failures are zeros.

    Subset runs and missing artifacts cannot certify a full-eligible result.
    Keep attempted-only values labeled and report full-scope macro bounds
    without treating unattempted questions as actual failed queries.
    """
    eligible = len(rows)
    attempted = [r for r in rows if r["status"] != "not_attempted_or_missing_artifact"]
    missing = eligible-len(attempted)
    failures = sum(r["status"] in {"failed","missing_adjudicated"} for r in attempted)
    exact = sum(r["exact"] for r in attempted)
    m = sum(r["matched"] for r in attempted)
    a = sum(r["candidate_cardinality"] for r in attempted)
    g = sum(r["gold_cardinality"] for r in attempted)
    def average(key):
        return sum(r[key] for r in attempted)/len(attempted) if attempted else None
    if not attempted:
        micro = None
    else:
        if a == g == 0:
            p = r = 0.0 if failures else 1.0
        elif a == 0 or g == 0:
            p = r = 0.0
        else:
            p,r=m/a,m/g
        micro = {"precision":p,"recall":r,"f1":2*p*r/(p+r) if p+r else 0.0,
                 "matched":m,"candidate_total":a,"gold_total":g}
    return {
        "policy":"manuscript-pipeline-answer-sets-v1",
        "status":"computed" if eligible and not missing else "partial" if attempted else "blocked",
        "denominators":{"eligible":eligible,"attempted":len(attempted),"failed":failures,
                        "not_attempted_or_missing_artifact":missing},
        "pq1_macro_correctness":average("precision"),
        "pq2_macro_completeness":average("recall"),
        "pq3_macro_f1":average("f1"),
        "pq4_micro":micro,
        "pq5_exact_satisfaction":exact/len(attempted) if attempted else None,
        "macro_bounds_all_eligible":{
            key:{"lower":sum(r[key] for r in attempted)/eligible,
                 "upper":(sum(r[key] for r in attempted)+missing)/eligible}
            for key in ("precision","recall","f1","exact")
        } if eligible else None,
        "questions":rows,
        "note":"End-to-end pipeline performance, not attribution of failure to the KG. "
               "Unattempted/missing artifacts are not counted as failed executions; "
               "when any are missing, scores are conditional on attempted CQs."
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidate-dir", type=Path, required=True)
    p.add_argument("--contract", type=Path, default=CONTRACT)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    output = args.out
    if output is None:
        output = (OUT if args.contract.resolve() == CONTRACT.resolve()
                  else args.candidate_dir / "score.json")
    try:
        report = score(candidate_dir=args.candidate_dir,
                       contract_path=args.contract, output=output)
    except (ScoreError, OSError) as exc:
        p.error(str(exc))
    print(json.dumps({
        "protocol": report["protocol"],
        "denominators": report["denominators"],
        "pq3_macro_f1": report["pq3_macro_f1"],
        "pq5_exact_satisfaction_bounds_all_eligible":
            report["pq5_exact_satisfaction_bounds_all_eligible"],
        "out": str(output),
    }, indent=2))


if __name__ == "__main__":
    main()
