"""Connect existing named-term quality diagnostics; do not invent missing evidence."""
from __future__ import annotations

import json
import traceback
from pathlib import Path

from rdflib import Graph

from kgc_eval.benchmark_contracts import MetricResult, Outcome
from kgc_eval.blinkg_adapter.mapping_consistency import mapping_consistency_report, summarize_cs1
from kgc_eval.blinkg_adapter.ontology_closure import build_ontology_closure
from kgc_eval.blinkg_adapter.ontology_validation import RDF_FORMAT_BY_SUFFIX
from kgc_eval.cs2 import compare_baseline, summarize_reasoning
from kgc_eval.evaluation.owl_profile import validate_profile, covered_reasoning
from kgc_eval.evaluation.blinkg import load_mapping_table
from kgc_eval.evaluation.conciseness import (
    graph_schema_identifiers, mapping_schema_identifiers, score_cn1,
)
from kgc_eval.materialized.consistency import assertion_consistency_report, summarize_assertions
from kgc_eval.reasoner import run_robot_reasoner, write_reasoner_run
from kgc_eval.riot_validation import validate_rdf, write_sv2_report


def dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def unavailable(report, stage, metric, reason, *, status="not_implemented", variant="default",
                artifacts=None):
    report.metrics.append(MetricResult(stage=stage, metric_id=metric, variant=variant,
        status=status, reason=reason, artifacts=artifacts or []))


def partial(report, stage, metric, variant, value, reason, artifact):
    report.metrics.append(MetricResult(stage=stage, metric_id=metric, variant=variant,
        status="partial" if value is not None else "undefined", value=value,
        reason=reason, artifacts=[artifact]))


def error(report, out, stage, metric, variants, exc):
    artifact = f"evaluation/{stage}/{metric.lower()}_error.json"
    dump(out / artifact, {"exception": type(exc).__name__, "reason": str(exc),
                          "traceback": traceback.format_exc()})
    for variant in variants:
        unavailable(report, stage, metric, f"{type(exc).__name__}: {exc}",
                    status="error", variant=variant, artifacts=[artifact])


def ontology_context(ontologies):
    graph = Graph()
    for path in ontologies:
        if path.suffix.lower() == ".jsonld":
            raise ValueError("Remote JSON-LD contexts are not supported in this profile")
        local = Graph().parse(path, format=RDF_FORMAT_BY_SUFFIX[path.suffix.lower()])
        for prefix, ns in local.namespaces():
            graph.bind(prefix, ns)
        graph += local
    return graph


def cn1(report, out, stage, used, ontology, *, unresolved=None):
    artifact = f"evaluation/{stage}/cn1.json"
    result = score_cn1(used, ontology, unresolved=unresolved, evidence_available=bool(ontology))
    result["used_identifiers"] = {k: sorted(v) for k,v in used.items()}
    result["unresolved_identifiers"] = {k: sorted(v) for k,v in (unresolved or {}).items()}
    dump(out / artifact, result)
    reason = ("Local named equivalence and mutual named subsumption; "
              "conflicting property categories withheld; no full OWL equivalence reasoning")
    for variant in ("micro", "macro"):
        partial(report, stage, "CN1", variant, result[variant]["score"], reason, artifact)


def mapping_quality(*, report, out, mapping, sources, ontologies, prefixes, prefix_error):
    for metric, reason in (
        ("CN2", "Requires validated many-to-many source-entity correspondence"),
        ("CN3", "Requires validated many-to-many source-entity correspondence"),
        ("CN4", "Requires pre-deduplication fact generation events"),
        ("CN5", "Requires generation events and a reviewed value equivalence policy"),
        ("CM1", "Source-reference completeness contract not yet implemented"),
    ):
        unavailable(report, "E1", metric, reason)
    if prefix_error:
        unavailable(report, "E1", "CS1", prefix_error, status="blocked", variant="criteria")
        for variant in ("micro", "macro"):
            unavailable(report, "E1", "CN1", prefix_error, status="blocked", variant=variant)
        return
    try:
        closure = build_ontology_closure(ontologies)
        checks = mapping_consistency_report(mapping, sources, closure, extra_prefixes=prefixes)
        artifact = "evaluation/E1/cs1.json"
        summary = summarize_cs1(checks)
        (out / artifact).parent.mkdir(parents=True, exist_ok=True)
        checks.to_csv(out / "evaluation/E1/cs1.csv", index=False)
        dump(out / artifact, summary)
        partial(report, "E1", "CS1", "criteria", summary,
                "Named-term closure only; unknown is not incompatible", artifact)
    except Exception as exc:
        error(report, out, "E1", "CS1", ["criteria"], exc)
    try:
        ontology = ontology_context(ontologies)
        used, unresolved = mapping_schema_identifiers(load_mapping_table(mapping), ontology, prefixes=prefixes)
        cn1(report, out, "E1", used, ontology, unresolved=unresolved)
    except Exception as exc:
        error(report, out, "E1", "CN1", ["micro", "macro"], exc)


def graph_quality(*, report, out, ontologies, graph_path, reference, robot, reasoner, timeout,
                  jena_home=None, riot_timeout=120, reference_graph_path=None, import_registry=None):
    """E2 is independent of CQ execution; individual diagnostic errors are contained."""
    stage = "E2"
    for metric in ("SA2", "SA3", "SA4"):
        if report.scenario == "arbitrary":
            unavailable(report, stage, metric, "Reference-dependent metric excluded in arbitrary scenario",
                        status="not_applicable")
        else:
            reason = ("No reviewed reference graph is registered" if not reference or
                      not reference.graph or reference.status != "reviewed" else
                      "Reviewed entity-alignment policy not yet integrated")
            unavailable(report, stage, metric, reason, status="blocked")
    for metric, reason in (
        ("CN2", "Requires validated source-entity correspondence"),
        ("CN3", "Requires validated source-entity correspondence"),
        ("CN5", "Requires reviewed value equivalence policy"),
        ("CM2", "Requires source-information obligations and graph correspondence"),
        ("CM3", "Requires source-entity inventory and graph correspondence"),
    ):
        unavailable(report, stage, metric, reason)
    folder = out / "evaluation/E2"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        artifact = "evaluation/E2/sv2.json"
        sv2 = validate_rdf(graph_path, jena_home=jena_home, timeout=riot_timeout)
        write_sv2_report(sv2, out / artifact)
        if sv2["status"] == "computed":
            report.metrics.append(MetricResult(stage=stage, metric_id="SV2",
                status="computed", value=sv2["SV2"], artifacts=[artifact]))
        else:
            unavailable(report, stage, "SV2", sv2["reason"],
                        status=sv2["status"], artifacts=[artifact])
    except Exception as exc:
        error(report, out, stage, "SV2", ["default"], exc)
    try:
        graph = Graph().parse(graph_path, format="turtle")
        ontology = ontology_context(ontologies)
        cn1(report, out, stage, graph_schema_identifiers(graph), ontology)
        del graph
    except Exception as exc:
        error(report, out, stage, "CN1", ["micro", "macro"], exc)
    try:
        # Include candidate schema axioms for the named-term diagnostics, just
        # as the existing standalone consistency command does.
        closure = build_ontology_closure([*ontologies, graph_path])
        checks = assertion_consistency_report(graph_path, closure)
        summary = summarize_assertions(checks)
        checks.to_csv(folder / "cs2_assertions.csv", index=False)
        artifact = "evaluation/E2/cs2_assertions.json"
        dump(out / artifact, summary)
        partial(report, stage, "CS2", "assertion_diagnostics", summary,
                "Named-term criterion diagnostics, not a logical consistency verdict", artifact)
    except Exception as exc:
        error(report, out, stage, "CS2", ["assertion_diagnostics"], exc)
    if robot is None:
        unavailable(report, stage, "CS2", "ROBOT reasoning not requested; supply --robot",
                    status="blocked", variant="reasoning")
        unavailable(report, stage, "CS2", "ROBOT reasoning not requested; supply --robot", status="blocked")
    else:
        try:
            work = folder / "reasoning"
            # Use one shared invocation configuration: no branch may
            # accidentally serialize a reasoned ontology.
            reasoning_options = dict(robot=robot, reasoner=reasoner,
                                     timeout=timeout, save_output=False)
            if import_registry is not None:
                reasoning_options['import_registry'] = import_registry
            baseline_run = run_robot_reasoner(ontologies, work_dir=work / "baseline",
                                              **reasoning_options)
            write_reasoner_run(baseline_run, work / "baseline_run.json")
            candidate_run = run_robot_reasoner(ontologies, work_dir=work / "candidate",
                                               data_graph=graph_path, **reasoning_options)
            write_reasoner_run(candidate_run, work / "candidate_run.json")
            baseline = covered_reasoning(baseline_run, validate_profile(baseline_run, timeout))
            candidate = covered_reasoning(candidate_run, validate_profile(candidate_run, timeout))
            artifact = "evaluation/E2/cs2_reasoning.json"
            evidence = {"baseline": baseline, "candidate": candidate,
                        "comparison": compare_baseline(baseline, candidate)}
            if reference_graph_path is not None:
                try:
                    reference_run = run_robot_reasoner(ontologies, work_dir=work / "reference",
                        data_graph=reference_graph_path, **reasoning_options)
                    write_reasoner_run(reference_run, work / "reference_run.json")
                    evidence["reference"] = covered_reasoning(reference_run, validate_profile(reference_run, timeout))
                except Exception as exc:
                    evidence["reference"] = {"CS2": None, "coverage": "partial_or_unverified",
                                              "error": str(exc)}
            dump(out / artifact, evidence)
            if candidate["CS2"] is not None and baseline["CS2"] == 1:
                report.metrics.append(MetricResult(stage=stage, metric_id="CS2", status="computed",
                    value=candidate["CS2"], artifacts=[artifact]))
            else:
                unavailable(report, stage, "CS2",
                    "Coverage gate not satisfied or baseline not verified consistent",
                    status="undefined", artifacts=[artifact])
            # A local observation is useful even when the supplied ontology
            # is outside DL or has incomplete imports. Never promote it to
            # the strict metric, and never attribute an inconsistent baseline.
            if baseline["observed_consistent"] is True and candidate["observed_consistent"] is not None:
                partial(report, stage, "CS2", "observed_local",
                        int(candidate["observed_consistent"]),
                        "Baseline-relative local HermiT observation; strict coverage gate reported separately",
                        artifact)
            else:
                unavailable(report, stage, "CS2", "Local logical observation or consistent baseline unavailable",
                            status="undefined", variant="observed_local", artifacts=[artifact])
            if candidate["observed_consistent"] is None:
                unavailable(report, stage, "CS2", "Reasoner produced no validated logical observation: "
                            + candidate["execution_status"], status="undefined", variant="reasoning",
                            artifacts=[artifact])
            else:
                partial(report, stage, "CS2", "reasoning", candidate,
                        "Reasoner observation; see coverage gate and separate CS2 scalar", artifact)
        except Exception as exc:
            error(report, out, stage, "CS2", ["reasoning", "default"], exc)
    if robot is not None:
        from kgc_eval.evaluation.owl_cn1 import run_owl_cn1
        run_owl_cn1(report, out, timeout)
    report.modules[stage] = Outcome(status="partial",
        reason="SV2, CN1 and named-term CS2 diagnostics integrated; external tools optional; remaining E2 metrics pending",
        artifacts=sorted(p.relative_to(out).as_posix() for p in folder.glob("*.json")))


def blocked_graph_quality(report, reason):
    # Scenario-level inapplicability is independent of execution success.
    for metric in ("SV2", "SA2", "SA3", "SA4", "CN2", "CN3", "CN5", "CM2", "CM3"):
        excluded = metric in {"SA2", "SA3", "SA4"} and report.scenario == "arbitrary"
        unavailable(report, "E2", metric,
                    "Reference-dependent metric excluded in arbitrary scenario" if excluded else reason,
                    status="not_applicable" if excluded else "blocked")
    for metric, variants in (("CN1", ("micro", "macro")), ("CS2", ("assertion_diagnostics", "reasoning", "default"))):
        for variant in variants:
            unavailable(report, "E2", metric, reason, status="blocked", variant=variant)
