import json
"""Run cell-based CM2 without population correspondence or reference graph."""
from rdflib import Graph
from kgc_eval.benchmark_contracts import MetricResult, checked_file, load_manifest, sha256_file
from kgc_eval.benchmark_quality import dump
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.evaluation.source_identity import require
from kgc_eval.evaluation.prepared_identity import verified_prepared_sources
from kgc_eval.evaluation.cell_coverage import evaluate_cells


def report_combined(report, out, combined, *, population_complete):
    """Publish witness fractions at all values, never certify full CM2 by 100% alone."""
    target = "evaluation/E2/cm2_combined.json"
    combined["population_coverage_complete_under_policy"] = population_complete
    # The observed operational score is defined by the fixed witness policy.
    # Incomplete population or truncated path search prevents certification
    # of even that policy's evaluation coverage. Neither case proves loss.
    search_limited = combined["unconfirmed_reasons"].get("search_limit", 0) > 0
    complete = (population_complete and not search_limited
                and combined["audit"]["support_sets_equal"])
    combined["operational_coverage_complete"] = complete
    combined["manuscript_cm2_status"] = "blocked"
    dump(out/target, combined)
    report.modules["E2"].artifacts.append(target)
    for aggregation in ("micro", "macro"):
        value = combined[aggregation]
        report.metrics.append(MetricResult(stage="E2", metric_id="CM2",
            variant="combined_"+aggregation,
            status=("computed" if complete else "partial") if value is not None else "undefined",
            value=value, reason="Fixed occurrence witness fraction; unconfirmed is not proven absent; "
                                "not distinct entity-anchored CM2",
            artifacts=[target]))
    report.metrics[:] = [m for m in report.metrics if not (
        m.stage == "E2" and m.metric_id == "CM2" and m.variant == "default")]
    report.metrics.append(MetricResult(stage="E2", metric_id="CM2", status="blocked",
        reason="Distinct entity-anchored source information units not established; "
               "use combined occurrence and other witness diagnostics",
        artifacts=[target]))


def run_cells(*,report,root,out,dataset,sources,ir,graph_path,preparation_report=None):
    if not sources or any(p.suffix.lower()!=".csv" for p in sources):
        return
    fields, requirement_hash = None, None
    if dataset.evaluation.source_reference_spec:
        path = checked_file(root,dataset.evaluation.source_reference_spec)
        spec = load_manifest(path,ReferenceRequirements)
        require((spec.dataset_id,spec.dataset_version)==(dataset.id,dataset.version),
                "Cell requirements differ from dataset")
        fields = {(r.source,r.column) for r in spec.references}
        requirement_hash = sha256_file(path)
    prepared = verified_prepared_sources(sources[0].parent,preparation_report) if preparation_report else {}
    graph = Graph().parse(graph_path,format="turtle")
    result = evaluate_cells(sources,ir,graph,required_fields=fields,prepared=prepared,
                            retain_alternatives=bool(dataset.evaluation.relationship_policy))
    result.update(requirements_sha256=requirement_hash,graph_sha256=sha256_file(graph_path),
                  source_sha256={p.name:sha256_file(p) for p in sources})
    artifact = "evaluation/E2/cm2_cells.json"
    dump(out/artifact,result)
    report.modules["E2"].artifacts.append(artifact)
    # The original combined manuscript metric is not implemented in full.
    # Distinguish that limitation from the available operational variants.
    report.metrics[:] = [m for m in report.metrics if not (
        m.stage == "E2" and m.metric_id == "CM2" and m.variant == "default")]
    report.metrics.append(MetricResult(stage="E2",metric_id="CM2",status="blocked",
        reason="Use named cell and relationship witness variants; unqualified combined CM2 not established",
        artifacts=[artifact]))
    for scope,label in (("all_fields","all"),("required_fields","required")):
        if scope not in result:
            continue
        for aggregation in ("micro","macro"):
            value = result[scope][aggregation]
            report.metrics.append(MetricResult(stage="E2",metric_id="CM2",
                variant=f"cells_{label}_{aggregation}",status="partial" if value is not None else "undefined",
                value=value,reason="Mapping-assisted cell value witnesses; not complete structural reconstruction",
                artifacts=[artifact]))


    if dataset.evaluation.relationship_policy:
        from kgc_eval.evaluation.combined_completeness import RelationshipPolicy, evaluate_combined
        from kgc_eval.evaluation.source_identity import IdentitySpec
        policy_path = checked_file(root, dataset.evaluation.relationship_policy)
        identity_path = checked_file(root, dataset.evaluation.identity_spec)
        policy = load_manifest(policy_path, RelationshipPolicy)
        identities = load_manifest(identity_path, IdentitySpec)
        population_path = out / "evaluation/E2/population.json"
        if not population_path.is_file():
            return
        pop = json.loads(population_path.read_text(encoding="utf-8"))
        require(pop["graph_sha256"] == sha256_file(graph_path) and
                pop["identity_spec_sha256"] == sha256_file(identity_path) and
                pop["source_sha256"] == result["source_sha256"],
                "Population evidence differs from CM2 inputs")
        def unpack(items):
            return {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1]))) for r in items}
        combined = evaluate_combined(identities, spec, policy, sources, ir, graph,
            unpack(pop["correspondence"]),
            supporting=unpack(pop["evidence"].get("supporting_correspondence", [])),
            prepared=prepared, cells=result)
        combined.update(relationship_policy_sha256=sha256_file(policy_path),
                        identity_spec_sha256=sha256_file(identity_path),
                        population_sha256=sha256_file(population_path),
                        requirements_sha256=requirement_hash,
                        graph_sha256=result["graph_sha256"], source_sha256=result["source_sha256"])
        report_combined(report, out, combined,
                        population_complete=pop["evidence"]["coverage_complete_under_policy"])
        if policy.value_owner_by_table:
            from kgc_eval.evaluation.anchored_completeness import evaluate_anchored
            anchored = evaluate_anchored(identities, spec, policy, sources, ir, graph,
                unpack(pop["correspondence"]),
                supporting=unpack(pop["evidence"].get("supporting_correspondence", [])),
                prepared=prepared, cells=result, combined=combined,
                population_complete=pop["evidence"]["coverage_complete_under_policy"])
            anchored.update(relationship_policy_sha256=sha256_file(policy_path),
                            identity_spec_sha256=sha256_file(identity_path),
                            population_sha256=sha256_file(population_path),
                            requirements_sha256=requirement_hash,
                            graph_sha256=result["graph_sha256"], source_sha256=result["source_sha256"])
            target = "evaluation/E2/cm2_anchored.json"
            # The distinct inventory now exists; the unrestricted formal metric
            # is still outside the implemented provenance witness policy.
            report.metrics[:] = [m for m in report.metrics if not (
                m.stage == "E2" and m.metric_id == "CM2" and m.variant == "default")]
            report.metrics.append(MetricResult(stage="E2", metric_id="CM2", status="blocked",
                reason="Unrestricted source-information reconstruction is not established; "
                       "use named distinct entity-anchored provenance witness variants",
                artifacts=[target]))
            dump(out/target, anchored)
            report.modules["E2"].artifacts.append(target)
            for aggregation in ("micro", "macro"):
                value = anchored[aggregation]
                report.metrics.append(MetricResult(stage="E2", metric_id="CM2",
                    variant="anchored_"+aggregation,
                    status=anchored["status"] if value is not None else "undefined",
                    value=value, reason="Distinct source-entity-anchored units under registered "
                                        "ownership and supported witness policy; not unrestricted graph reconstruction",
                    artifacts=[target]))
