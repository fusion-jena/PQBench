"""Wire aligned semantic diagnostics into E2 while preserving full-metric status."""
from __future__ import annotations

import json
import traceback
from pathlib import Path

from rdflib import BNode, Graph, OWL, RDF, SKOS, URIRef

from kgc_eval.benchmark_contracts import ContractError, MetricResult, checked_file, sha256_file
from kgc_eval.benchmark_quality import dump, error, partial, unavailable, ontology_context
from kgc_eval.evaluation.aligned_semantic import scope_graphs, score_scoped, values
from kgc_eval.evaluation.full_semantic import entity_ids, full_graphs, full_values, score_full, source_iris

VARIANTS = {
    "SA2": ["aligned_raw_micro", "aligned_raw_macro", "aligned_hier_micro", "aligned_hier_macro"],
    "SA3": ["aligned_restricted"],
    "SA4": ["aligned_raw", "aligned_hier"],
}


def sa3_consistency_policy(out: Path) -> tuple[str, str | None]:
    """Use only recorded logical observations, not reasoner exit codes.

    Zero is a candidate penalty only when the baseline passed its observed
    consistency check. An inconsistent baseline or unknown baseline with
    observed candidate inconsistency prevents attribution. No observation
    leaves the restricted entailment diagnostic provisional.
    """
    path = out / "evaluation/E2/cs2_reasoning.json"
    if not path.is_file():
        return "unverified", None
    evidence = json.loads(path.read_text(encoding="utf-8"))
    baseline = evidence.get("baseline", {}).get("observed_consistent")
    candidate = evidence.get("candidate", {}).get("observed_consistent")
    if baseline is False:
        return "blocked", "Baseline ontology already reported inconsistent; candidate attribution unavailable"
    if candidate is False:
        if baseline is True:
            return "inconsistent", "Candidate inconsistency observed after a consistent baseline, within recorded reasoner coverage"
        return "blocked", "Candidate inconsistency observed but baseline verdict unavailable"
    return "unverified", None


def run_aligned_semantic(*, report, root: Path, out: Path, reference, graph_path: Path,
                         ontologies, identity_summary: dict, sources=(), provenance=None,
                         robot=None, reasoner_timeout=600):
    """Use only a projection produced by this run's verified identity audit."""
    if report.scenario != "target" or not reference or not reference.graph:
        return []
    artifacts = []
    scope_artifact = "evaluation/E2/semantic_scope.json"
    folder = out / ("evaluation/E2/provenance" if provenance is not None else "evaluation/E2/identity")
    evidence = provenance if provenance is not None else identity_summary
    try:
        projection_file = folder / "alignment_projection.json"
        if not projection_file.is_file():
            return []
        projection = json.loads(projection_file.read_text(encoding="utf-8"))
        gold_path = checked_file(root, reference.graph)
        if (sha256_file(graph_path) != evidence["candidate_graph_sha256"] or
                sha256_file(gold_path) != projection["reference_graph_sha256"]):
            raise ContractError("Graph bytes changed after identity audit")
        pairs = projection["pairs"]
        if len(pairs) != evidence["projected_one_to_one_pairs"]:
            raise ContractError("Alignment projection count differs from identity audit")
        unresolved = evidence["unresolved_candidate_subjects"] if provenance is not None else evidence["unresolved_subjects"]
        if (set(pairs) & set(unresolved) or
                (provenance is not None and set(pairs.values()) & set(provenance["unresolved_reference_subjects"]))):
            raise ContractError("Projection contains unresolved subjects")
        predicted, gold = Graph().parse(graph_path, format="turtle"), Graph().parse(gold_path, format="turtle")
        p, g, scope = scope_graphs(predicted, gold, pairs)
        scope.update(reference_status=reference.status,
                     candidate_graph_sha256=evidence["candidate_graph_sha256"],
                     reference_graph_sha256=projection["reference_graph_sha256"],
                     projection_sha256=sha256_file(projection_file),
                     alignment_method="mapping_provenance" if provenance is not None else "source_identity",
                     identity_spec_sha256=identity_summary.get("identity_spec_sha256"))
        dump(out / scope_artifact, scope)
        artifacts.append(scope_artifact)
        ontology = ontology_context(ontologies)
    except Exception as exc:
        for metric, variants in VARIANTS.items():
            error(report, out, "E2", metric, variants, exc)
            artifacts.append(f"evaluation/E2/{metric.lower()}_error.json")
        return artifacts

    # Keep the manuscript metric unavailable until full scope is defensible.
    for result in report.metrics:
        if result.stage == "E2" and result.metric_id in VARIANTS and result.variant == "default":
            result.reason = "Use explicitly named evidence_full_* variants for operational full-denominator scores; no unqualified manuscript scalar is assigned"
            result.artifacts = [scope_artifact]
    artifacts.extend(run_full_semantic(report=report, out=out, predicted=predicted,
                                       gold=gold, ontology=ontology, pairs=pairs,
                                       sources=sources,
                                       identity_summary=identity_summary, scope=scope,
                                       provenance=provenance, robot=robot,
                                       reasoner_timeout=reasoner_timeout))
    if not pairs or not p or not g:
        for metric, variants in VARIANTS.items():
            for variant in variants:
                unavailable(report, "E2", metric, "No nonempty aligned assertion scope",
                            status="undefined", variant=variant, artifacts=[scope_artifact])
        return artifacts

    # A whole-graph inconsistency is not necessarily an inconsistency of
    # the induced subgraph; withhold the conditional diagnostic in that case.
    consistency, consistency_reason = sa3_consistency_policy(out)
    for metric, variants in VARIANTS.items():
        artifact = f"evaluation/E2/{metric.lower()}_aligned.json"
        if metric == "SA3" and consistency in {"inconsistent", "blocked"}:
            unavailable(report, "E2", metric, consistency_reason + "; conditional SA3 withheld",
                        status="blocked", variant=variants[0], artifacts=[scope_artifact, "evaluation/E2/cs2_reasoning.json"])
            continue
        try:
            result = score_scoped(metric, p, g, ontology, pairs)
            result["evaluation_scope"] = scope
            result["conditional_diagnostic"] = True
            dump(out / artifact, result)
            artifacts.append(artifact)
            reason = ("Conditional aligned assertion subgraphs only; see semantic_scope.json; "
                      "reference status: " + reference.status)
            for variant, value in values(metric, result).items():
                partial(report, "E2", metric, variant, value, reason, artifact)
        except Exception as exc:
            error(report, out, "E2", metric, variants, exc)
            artifacts.append(f"evaluation/E2/{metric.lower()}_error.json")
    return artifacts


def run_full_semantic(*, report, out, predicted, gold, ontology, pairs,
                      sources, identity_summary, scope, provenance=None,
                      robot=None, reasoner_timeout=600):
    artifact = "evaluation/E2/semantic_full_scope.json"
    artifacts = []
    try:
        original_iris = source_iris(sources)
        p, g, full = full_graphs(predicted, gold, pairs, ontology, original_iris,
                                 mapping_iris=provenance["shared_mapping_object_iris"] if provenance else ())
        full.update(reference_status=scope["reference_status"],
                    candidate_graph_sha256=scope["candidate_graph_sha256"],
                    reference_graph_sha256=scope["reference_graph_sha256"],
                    projection_sha256=scope["projection_sha256"],
                    identity_spec_sha256=scope["identity_spec_sha256"],
                    alignment_method=scope["alignment_method"],
                    unresolved_candidate_subjects=len(provenance["unresolved_candidate_subjects"] if provenance is not None
                                                      else identity_summary["unresolved_subjects"]),
                    excluded_shared_keys=(provenance if provenance is not None else identity_summary)["excluded_shared_keys"])
        readiness = operational_readiness(predicted, gold, ontology, pairs, original_iris, provenance)
        full["operational_readiness"] = readiness
        dump(out / artifact, full)
        artifacts.append(artifact)
    except Exception as exc:
        # Distinct error filenames from the conditional variants.
        error_path = "evaluation/E2/semantic_full_error.json"
        dump(out / error_path, {"reason": str(exc), "traceback": traceback.format_exc()})
        artifacts.append(error_path)
        for metric, variants in VARIANTS.items():
            for variant in variants:
                unavailable(report, "E2", metric, str(exc), status="error",
                            variant=variant.replace("aligned_", "evidence_full_", 1), artifacts=[error_path])
        return artifacts
    consistency, consistency_reason = sa3_consistency_policy(out)
    for metric, variants in VARIANTS.items():
        names = [v.replace("aligned_", "evidence_full_", 1) for v in variants]
        if metric == "SA3" and consistency == "blocked":
            unavailable(report, "E2", metric, consistency_reason,
                        status="blocked", variant=names[0],
                        artifacts=[artifact, "evaluation/E2/cs2_reasoning.json"])
            continue
        target = f"evaluation/E2/{metric.lower()}_evidence_full.json"
        try:
            result = score_full(metric, p, g, ontology,
                                predicted_consistency=consistency if metric == "SA3" else "unverified")
            if metric == "SA3":
                result["consistency_policy"] = {"decision": consistency, "reason": consistency_reason,
                    "evidence": "evaluation/E2/cs2_reasoning.json"
                    if (out / "evaluation/E2/cs2_reasoning.json").is_file() else None}
            result["evaluation_scope"] = full
            result["identity_evidence_diagnostic"] = True
            result["operational_readiness"] = readiness
            dump(out / target, result)
            artifacts.append(target)
            for variant, value in full_values(metric, result).items():
                if metric == "SA3" and consistency == "inconsistent":
                    report.metrics.append(MetricResult(stage="E2", metric_id=metric,
                        variant=variant, status="partial", value=value,
                        reason=consistency_reason + "; zero under observed-inconsistency policy; full reasoning coverage unverified",
                        artifacts=[target, artifact, "evaluation/E2/cs2_reasoning.json"]))
                elif value is not None and metric != "SA3" and readiness["resolved_under_policy"]:
                    report.metrics.append(MetricResult(
                        stage="E2", metric_id=metric, variant=variant, value=value,
                        status="computed", artifacts=[target, artifact],
                        reason="Operational full-denominator score under mapping-provenance policy; reference status: " + scope["reference_status"]))
                else:
                    reason = ("Restricted entailment, not full OWL reasoning; " if metric == "SA3" else "")
                    reason += ("Operational correspondence resolved under supported policy" if readiness["resolved_under_policy"]
                               else "Unresolved correspondence evidence; see semantic_full_scope.json")
                    partial(report, "E2", metric, variant, value, reason, target)
        except Exception as exc:
            error_path = f"evaluation/E2/{metric.lower()}_evidence_full_error.json"
            dump(out / error_path, {"reason": str(exc), "traceback": traceback.format_exc()})
            artifacts.append(error_path)
            for variant in names:
                unavailable(report, "E2", metric, str(exc), status="error",
                            variant=variant, artifacts=[artifact, error_path])
    if robot is not None:
        artifacts.extend(run_owl_semantic(report, out, predicted, gold, ontology,
                                         full, readiness, robot, reasoner_timeout))
    return artifacts


def run_owl_semantic(report, out, predicted, gold, ontology, scope, readiness, robot, timeout):
    """Optional strict OWL SA3; preserve the restricted variant regardless."""
    from kgc_eval.evaluation.owl_entailment import evaluate_owl, verify_inputs
    from kgc_eval.reasoner import _resolve_robot_command
    artifact = "evaluation/E2/sa3_evidence_full_owl.json"
    variant = "evidence_full_owl"
    reasoning = out / "evaluation/E2/cs2_reasoning.json"
    result = {"policy": "hermit-directed-named-assertions-v1",
              "operational_readiness": readiness}
    status, value = "blocked", None
    try:
        evidence = json.loads(reasoning.read_text(encoding="utf-8"))
        # Fail cheaply before launching the Java entailment backend.
        verify_inputs(scope, evidence)
        command = _resolve_robot_command(robot)
        for side in ("baseline", "candidate", "reference"):
            raw = json.loads((reasoning.parent/"reasoning"/(side+"_run.json")).read_text(encoding="utf-8"))
            if raw.get("robot_command") != command or raw.get("preparation") != evidence[side]["preparation"]:
                raise ValueError("Recorded CS2 invocation differs from entailment input: "+side)
        result.update(evaluate_owl(predicted, gold, ontology, scope, evidence,
                                  out/"evaluation/E2/sa3_owl", command, timeout))
        value = result["f1"]
        resolved = readiness["resolved_under_policy"] or result["outcome"] == "zero_due_to_strict_candidate_inconsistency"
        status = ("computed" if resolved else "partial") if value is not None else "undefined"
        result["reason"] = ("Named logical assertion entailment under validated local OWL 2 DL; "
                            + ("strict candidate inconsistency" if result["outcome"] == "zero_due_to_strict_candidate_inconsistency"
                               else "correspondence resolved under supported policy" if resolved else "unresolved correspondence"))
    except (ValueError, KeyError, OSError) as exc:
        result["reason"] = str(exc)
    except Exception as exc:
        status = "error"
        result["reason"] = str(exc)
        result["traceback"] = traceback.format_exc()
    result["status"] = status
    dump(out/artifact, result)
    report.metrics.append(MetricResult(stage="E2", metric_id="SA3",
        variant=variant, status=status, value=value, reason=result["reason"],
        artifacts=[artifact] + (["evaluation/E2/cs2_reasoning.json"] if reasoning.is_file() else [])))
    return [artifact]


def operational_readiness(predicted, reference, ontology, pairs, original_iris, provenance):
    """Assess evidence coverage, not semantic correctness.

    Missing reference entities remain in the denominator. A supported
    incomplete candidate need not have all reference subjects present to
    receive an operational score. Ambiguous/unsupported candidates are
    partial. This is a fixed-policy assessment, not a proof that the
    supplied reference or inferred correspondence is semantically correct.
    """
    reasons = []
    duplicate_candidates, duplicate_references, duplicate_pairs = set(), set(), set()
    ps, pn = entity_ids(predicted)
    rs, rn = entity_ids(reference)
    base = set(original_iris) | {str(s) for cls in (OWL.NamedIndividual, SKOS.Concept)
                                for s in ontology.subjects(RDF.type, cls)
                                if isinstance(s, URIRef)}
    if provenance is None:
        reasons.append("mapping_provenance_unavailable")
        candidate_external = reference_external = set()
    else:
        candidate_external = set(provenance["candidate_mapping_object_iris"])
        reference_external = set(provenance["reference_mapping_object_iris"])
        for name in ("candidate_errors", "reference_errors", "unresolved_candidate_subjects",
                     "unresolved_reference_subjects"):
            if provenance[name]:
                reasons.append(name)
        excluded = {tuple(p) for p in provenance["excluded_pairs"]}
        # Confirmed duplicate groups have a known disposition under the
        # isolated projection policy. They remain side-local in both graphs.
        # Unknown or competing alignments still block complete coverage.
        for group in provenance.get("confirmed_duplicate_groups", []):
            cs, r = set(group["candidate_iris"]), group["reference_iri"]
            group_pairs = {(c,r) for c in cs}
            if (len(cs) > 1 and cs <= ps - pairs.keys()
                    and r in rs - set(pairs.values())
                    and not cs & set(provenance["unresolved_candidate_subjects"])
                    and r not in provenance["unresolved_reference_subjects"]
                    and group_pairs <= excluded
                    and {p for p in excluded if p[0] in cs or p[1] == r} == group_pairs):
                duplicate_candidates.update(cs)
                duplicate_references.add(r)
                duplicate_pairs.update(group_pairs)
        if excluded - duplicate_pairs:
            reasons.append("excluded_pairs")
    unresolved_unmatched = ps - pairs.keys() - duplicate_candidates
    if unresolved_unmatched:
        reasons.append("candidate_subjects_without_isolated_correspondence")
    unknown_p = (pn - ps) - base - candidate_external
    unknown_r = (rn - rs) - base - reference_external
    if unknown_p or unknown_r:
        reasons.append("object_only_iris_without_grounding")
    if any(isinstance(s, BNode) or isinstance(o, BNode)
           for graph in (predicted, reference) for s, _, o in graph):
        reasons.append("blank_node_correspondence_unsupported")
    return {
        "policy": "mapping-provenance-operational-v2-duplicate-disposition",
        "resolved_under_policy": not reasons,
        "confirmed_duplicate_candidate_subjects": sorted(duplicate_candidates),
        "confirmed_duplicate_reference_subjects": sorted(duplicate_references),
        "confirmed_duplicate_excluded_pairs": len(duplicate_pairs),
        "unresolved_unmatched_candidate_subjects": sorted(unresolved_unmatched),
        "duplicate_policy": "All members of a confirmed non-isolated group stay graph-local. No representative selection or triple removal; this is a conservative structural penalty, not semantic equivalence.",
        "reasons": reasons,
        "unmatched_candidate_subjects": len(ps - pairs.keys()),
        "unmatched_reference_subjects": len(rs - set(pairs.values())),
        "ungrounded_candidate_object_only_iris": sorted(unknown_p),
        "ungrounded_reference_object_only_iris": sorted(unknown_r),
        "note": "Unmatched reference subjects are retained; absence of a correspondence is not proof of a semantic omission outside the supported representation fragment.",
    }
