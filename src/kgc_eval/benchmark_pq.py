"""Bridge M1 execution artifacts to the provisional CQ evaluator."""
from __future__ import annotations

import json
from pathlib import Path
import traceback

from rdflib import URIRef

from kgc_eval import cq_pq_candidate as candidate, cq_pq_scoring as pq
from kgc_eval.benchmark_contracts import MetricResult, Outcome

FIELDS = {
    "PQ1": "pq1_macro_correctness",
    "PQ2": "pq2_macro_completeness",
    "PQ3": "pq3_macro_f1",
    "PQ4": "pq4_micro",
    "PQ5": "pq5_exact_satisfaction_evaluated",
}


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8")


def blocked_pq(report, reason, status="blocked", artifact=None):
    for key in (*FIELDS, "PQ6"):
        report.metrics.append(MetricResult(metric_id=key, stage="E3", status=status,
                                          reason=reason, artifacts=[artifact] if artifact else []))


def summarize(report, score, artifact):
    den = score["denominators"]
    reason = f'{den["evaluated"]}/{den["eligible"]} eligible CQs scored; provisional PQ-RC1'
    pipeline = score["pipeline_answer_sets"]
    pipeline_fields = {**FIELDS, "PQ5": "pq5_exact_satisfaction"}
    for key, field in FIELDS.items():
        value = score[field]
        report.metrics.append(MetricResult(metric_id=key, stage="E3", variant="rc1_conditional",
            status="partial" if value is not None else "undefined", value=value,
            reason=reason+"; RC1 order/multiplicity-aware diagnostic", artifacts=[artifact]))
        pv = pipeline[pipeline_fields[key]]
        status = pipeline["status"]
        pipeline_reason = (f'{pipeline["denominators"]["attempted"]}/{den["eligible"]} CQs attempted; '
                           "manuscript answer sets, attempted pipeline failures score zero; not KG-only attribution")
        # Full-scope default only when all questions were attempted.
        report.metrics.append(MetricResult(metric_id=key, stage="E3",
            status="computed" if status=="computed" and pv is not None else "blocked",
            value=pv if status=="computed" else None, reason=pipeline_reason, artifacts=[artifact]))
        report.metrics.append(MetricResult(metric_id=key, stage="E3", variant="pipeline_attempted",
            status=status if pv is not None else "undefined", value=pv,
            reason=pipeline_reason, artifacts=[artifact]))
    pq6 = score["pq6_hierarchy_aware"]
    report.metrics.append(MetricResult(metric_id="PQ6", stage="E3",
        status="not_applicable" if pq6.get("status") == "not_applicable" else "not_implemented",
        reason=pq6.get("reason") or "Hierarchy-aware PQ is not integrated", artifacts=[artifact]))


def run_pq(*, report, out, mapping, sources, prefixes, ir, contract, selected, timeout,
           verify_resources, preparation_manifest=None, prepared_root=None, gold_manifest=None,
           parent_audit=None):
    m2 = out / "processing/M2"
    m2.mkdir(parents=True, exist_ok=True)
    e3 = out / "evaluation/E3"
    e3.mkdir(parents=True, exist_ok=True)
    score_artifact = "evaluation/E3/score.json"
    try:
        verify_resources()
        # The existing CQ engines accept Turtle prefix declarations, not JSON.
        prefix_file = m2 / "prefixes.ttl"
        prefix_file.write_text("".join(f"@prefix {p}: {URIRef(ns).n3()} .\n"
                                       for p, ns in sorted(prefixes.items())), encoding="utf-8")
        source_root = sources[0].parent
        if any(p.parent != source_root for p in sources):
            raise ValueError("Current CQ runner requires a flat source snapshot")
        # Original table is valid planner provenance for direct mappings and
        # enumIRI declarations (the existing planner understands these).
        # Other lowering changes are not yet reconciled with planner provenance.
        ops = ir.get("source_transformations", [])
        reason = None
        if mapping.suffix.lower() not in {".csv", ".tsv"}:
            reason = "CQ mapping reader supports delimited tables only"
        elif any(op.get("operation") != "enum_iri_column" for op in ops):
            reason = "Compiler lowering has no verified CQ provenance adapter"
        planner_mapping = mapping
        projection_artifacts = []
        if parent_audit and reason is None:
            from kgc_eval.cq_parent_provenance import planner_view
            planner_mapping = m2 / ("executed_parent_view" + mapping.suffix.lower())
            projection = planner_view(mapping, planner_mapping, ir, prefixes, parent_audit)
            dump(m2 / "parent_provenance.json", projection)
            projection_artifacts = [str(planner_mapping.relative_to(out).as_posix()),
                                    "processing/M2/parent_provenance.json"]
        dump(m2 / "integration.json", {
            "mapping": str(planner_mapping), "original_mapping": str(mapping), "source_root": str(source_root),
            "parent_provenance": projection_artifacts,
            "prefixes": str(prefix_file), "unsupported_reason": reason,
            "preparation": str(preparation_manifest) if preparation_manifest else
                           "No dataset-specific preparation was performed; no such lineage is claimed.",
            "selected_cqs": selected, "timeout": timeout,
            "gold_manifest": str(gold_manifest) if gold_manifest else None,
        })
        records = candidate.execute(mapping=planner_mapping, graph=out / "processing/M1/graph.ttl",
                                    prefixes=prefix_file, out_dir=m2 / "cqs", contract=contract,
                                    source_root=source_root, cq_ids=selected, timeout=timeout,
                                    manifest=preparation_manifest, prepared_root=prepared_root, gold_manifest=gold_manifest,
                                    allow_required_preparation=False, unsupported_reason=reason,
                                    executed_ir=out / "processing/M1/triplesmap_ir.json")
        statuses = [pq.read(records / f"{key}.json")["status"] for key in contract.eligible]
        answered = statuses.count("answered")
        report.modules["M2"] = Outcome(
            status="computed" if answered == len(statuses) else "partial" if answered else "unsupported",
            reason=None if answered == len(statuses) else f"{answered}/{len(statuses)} CQs produced source-aligned answers",
            artifacts=["processing/M2/integration.json", *projection_artifacts])
    except Exception as exc:
        artifact = "processing/M2/error.json"
        dump(out / artifact, {"reason": str(exc), "traceback": traceback.format_exc()})
        report.modules["M2"] = Outcome(status="error", reason=str(exc) or type(exc).__name__, artifacts=[artifact])
        report.modules["E3"] = Outcome(status="blocked", reason="M2 execution failed")
        blocked_pq(report, "M2 execution failed")
        return
    try:
        verify_resources()
        score = pq.score_dataset(contract, records, out / score_artifact)
        summarize(report, score, score_artifact)
        complete = score["pipeline_answer_sets"]["status"] == "computed"
        applicable_pq6 = score["pq6_hierarchy_aware"].get("status") != "not_applicable"
        report.modules["E3"] = Outcome(status="computed" if complete and not applicable_pq6 else "partial",
            reason="Pipeline answer-set PQ1–PQ5; RC1 conditional diagnostics retained; "
                   "PQ6 not applicable" if not applicable_pq6 else
                   "Pipeline answer-set PQ1–PQ5; applicable PQ6 not implemented",
            artifacts=[score_artifact])
    except Exception as exc:
        artifact = "evaluation/E3/error.json"
        dump(out / artifact, {"reason": str(exc), "traceback": traceback.format_exc()})
        report.modules["E3"] = Outcome(status="error", reason=str(exc) or type(exc).__name__, artifacts=[artifact])
        # Avoid duplicate entries if a malformed score failed during export.
        report.metrics[:] = [m for m in report.metrics if m.stage != "E3"]
        blocked_pq(report, "PQ scoring failed", status="error", artifact=artifact)
