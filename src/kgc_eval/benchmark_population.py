"""Integrate reference-independent population metrics into the evaluator."""
from pathlib import Path

from rdflib import Graph
from kgc_eval.benchmark_contracts import MetricResult, checked_file, load_manifest, sha256_file
from kgc_eval.benchmark_quality import dump, ontology_context
from kgc_eval.evaluation.source_identity import IdentitySpec, require
from kgc_eval.evaluation.prepared_identity import verified_prepared_sources
from kgc_eval.evaluation.population import extract_population, score_population


def run_population(*, report, root, out, dataset, sources, ir, ontologies,
                   stage, graph_path=None, preparation_report=None):
    spec_path = checked_file(root, dataset.evaluation.identity_spec)
    spec = load_manifest(spec_path, IdentitySpec)
    require((spec.dataset_id, spec.dataset_version) == (dataset.id, dataset.version),
            "Source identity specification differs from dataset")
    source_root = sources[0].parent
    require(all(p.parent == source_root for p in sources), "Population source layout unsupported")
    lineage = verified_prepared_sources(source_root, preparation_report) if preparation_report else None
    graph = Graph().parse(graph_path, format="turtle") if graph_path is not None else None
    require((stage == "E2") == (graph is not None), "Incorrect population evaluation stage")
    ontology = ontology_context(ontologies)
    policy_hash = None
    policy_id = "source-population-v2-constant-emission"
    if dataset.evaluation.population_policy:
        from kgc_eval.evaluation.population_components import ComponentPolicy, extract_components
        policy_path = checked_file(root, dataset.evaluation.population_policy)
        policy = load_manifest(policy_path, ComponentPolicy)
        keys, edges, evidence = extract_components(spec, policy, source_root, ir,
            graph=graph, prepared=lineage, ontology=ontology)
        policy_hash = sha256_file(policy_path)
        policy_id = "source-population-component-evidence-v1"
    else:
        keys, edges, evidence = extract_population(spec, source_root, ir, graph=graph,
                                                   prepared=lineage, ontology=ontology)
    result = score_population(keys, edges, evidence)
    artifact = f"evaluation/{stage}/population.json"
    dump(out / artifact, {"policy": policy_id, "identity_spec_sha256": sha256_file(spec_path),
                          "population_policy_sha256": policy_hash,
                          "graph_sha256": sha256_file(graph_path) if graph_path else None,
                          "source_sha256": {p.name: sha256_file(p) for p in sources},
                          "evidence": evidence, "metrics": result,
                          "correspondence": [{"iri": iri, "source_id": k} for iri, k in sorted(edges)]})
    for metric, data in result.items():
        # Replace the existing placeholder; never emit duplicate metric keys.
        report.metrics[:] = [m for m in report.metrics if not (
            m.stage == stage and m.metric_id == metric and m.variant == "default")]
        status = data["status"]
        value = data["score"] if status == "computed" else None
        if status == "partial" or (status == "undefined" and not evidence["coverage_complete_under_policy"]):
            # Partial is an explicitly named evidence-only variant; the
            # unqualified metric remains unavailable.
            report.metrics.append(MetricResult(stage=stage, metric_id=metric,
                status="blocked", reason="Unresolved source identity evidence", artifacts=[artifact]))
            if data["evidence_score"] is not None:
                report.metrics.append(MetricResult(stage=stage, metric_id=metric,
                    variant="evidence_subset", status="partial", value=data["evidence_score"],
                    reason="Established source correspondence only; not a complete metric", artifacts=[artifact]))
        else:
            report.metrics.append(MetricResult(stage=stage, metric_id=metric,
                status=status, value=value, reason="Source-backed population under declared identity policy",
                artifacts=[artifact]))
    report.modules[stage].artifacts.append(artifact)
    return artifact
