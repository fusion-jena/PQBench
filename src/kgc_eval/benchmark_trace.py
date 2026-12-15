"""Trace-backed E1 CN4 and exact-term CN5 diagnostics."""
from pathlib import Path
import json

from rdflib import Graph
from kgc_eval.benchmark_contracts import MetricResult, sha256_file
from kgc_eval.benchmark_quality import dump
from kgc_eval.evaluation.assertion_trace import trace, audit, cn4, cn5_exact


def replace_default(report, stage, metric, status, value, reason, artifact):
    report.metrics[:] = [m for m in report.metrics if not (
        m.stage == stage and m.metric_id == metric and m.variant == "default")]
    report.metrics.append(MetricResult(stage=stage, metric_id=metric, status=status,
                        value=value, reason=reason, artifacts=[artifact]))


def run_trace(report, out, ir, graph_path=None):
    """E1 evaluates mapping events; E2 exact CN5 is independent of replay success."""
    folder = out / "evaluation/E1"
    artifact = "evaluation/E1/assertion_trace.json"
    graph = Graph().parse(graph_path, format="turtle") if graph_path is not None else None
    try:
        events = trace(ir)
        result = cn4(events)
        exact = cn5_exact(e.triple for e in events)
        comparison = audit(events, graph) if graph is not None else None
        dump(out / artifact, {"policy": "csv-ir-replay-decimal-v2", "audit": comparison,
            "cn4": result, "cn5_exact": exact, "graph_sha256": sha256_file(graph_path) if graph_path else None,
            "physical_sources": {s["id"]: sha256_file(Path(s["access"])) for s in ir["sources"]},
            "compiler_transformations": ir.get("source_transformations", []),
            "note": "Physical record indices, not original-cell provenance. Replay is not engine instrumentation."})
        event_path = folder / "assertion_events.jsonl"
        with event_path.open("w", encoding="utf-8", newline="\n") as stream:
            for event in events:
                stream.write(json.dumps(event.as_dict(), ensure_ascii=False) + "\n")
        report.modules["E1"].artifacts.extend([artifact, "evaluation/E1/assertion_events.jsonl"])
        verified = comparison is not None and comparison["support_sets_equal"]
        # CN4 measures the mapping-implied event multiset, not the number
        # of internal operations performed by a particular optimized engine.
        # A successful supported-fragment enumeration plus independently
        # audited graph support qualifies the operational mapping-level score.
        value = result["score"]
        status = ("computed" if value is not None else "undefined") if verified else "blocked"
        replace_default(report, "E1", "CN4", status, value if status == "computed" else None,
                        "Supported compiled CSV mapping-event multiset; materialized support audited; "
                        "not an engine-internal multiplicity count" if verified else
                        "Mapping-implied event support not verified against materialized graph", artifact)
        if result["score"] is not None:
            report.metrics.append(MetricResult(stage="E1", metric_id="CN4",
                variant="replay", status="computed" if verified else "partial", value=result["score"],
                reason="Mapping-implied event multiplicity; " + (
                    "support parity verified under declared audit equivalence" if verified else
                    "support set not verified against materialized graph"), artifacts=[artifact]))
        add_cn5(report, "E1", exact, artifact, "Mapping-implied events; " + (
            "support set verified" if verified else "support set unverified"))
    except Exception as exc:
        dump(out / "evaluation/E1/assertion_trace_error.json",
             {"exception": type(exc).__name__, "reason": str(exc)})
        report.modules["E1"].artifacts.append("evaluation/E1/assertion_trace_error.json")
        for metric in ("CN4", "CN5"):
            replace_default(report, "E1", metric, "blocked", None, str(exc),
                            "evaluation/E1/assertion_trace_error.json")
    if graph is not None:
        exact = cn5_exact(graph)
        target = "evaluation/E2/cn5_exact.json"
        dump(out / target, exact)
        add_cn5(report, "E2", exact, target, "Distinct materialized RDF values")
        report.modules["E2"].artifacts.append(target)


def add_cn5(report, stage, exact, artifact, reason):
    replace_default(report, stage, "CN5", "blocked", None,
                    "Full literal/entity equivalence policy pending", artifact)
    for variant in ("micro", "macro"):
        if exact[variant] is not None:
            report.metrics.append(MetricResult(stage=stage, metric_id="CN5",
                variant="exact_" + variant, status="partial", value=exact[variant],
                reason=reason + "; exact term equivalence only", artifacts=[artifact]))
