"""Integrate direct-witness CM2 and source-aware CN5 variants."""
import json
from pathlib import Path
from rdflib import Graph
from kgc_eval.benchmark_contracts import MetricResult, load_manifest, checked_file, sha256_file
from kgc_eval.benchmark_quality import dump
from kgc_eval.evaluation.source_identity import IdentitySpec, require
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.evaluation.prepared_identity import verified_prepared_sources
from kgc_eval.evaluation.information_units import evaluate_information
from kgc_eval.evaluation.value_equivalence import score_equivalent
from kgc_eval.evaluation.assertion_trace import trace, audit


def population_for(out,stage):
    data=json.loads((out/f"evaluation/{stage}/population.json").read_text(encoding="utf-8"))
    edges = {(r["iri"],(r["source_id"][0],tuple(r["source_id"][1]))) for r in data["correspondence"]}
    return edges, data["evidence"], data


def edges_for(out,stage):
    return population_for(out,stage)[0]


def report_cn5(report,out,stage,triples,edges,evidence,*,verified):
    from kgc_eval.benchmark_trace import replace_default
    result=score_equivalent(triples,edges,population_evidence=evidence)
    complete=verified and result["coverage_complete_under_policy"]
    result["input_support_verified"]=verified
    result["operational_status"]="computed" if complete and result["micro"] is not None else (
        "undefined" if result["micro"] is None else "partial")
    artifact=f"evaluation/{stage}/cn5_equivalent.json"
    dump(out/artifact,result)
    report.modules[stage].artifacts.append(artifact)
    reason=("Benchmark-defined exact datatype and source-identity equivalence; "
            "no unrestricted OWL equality; all comparisons resolved under policy" if complete else
            "Unresolved value comparisons or unverified mapping-event support; see CN5 evidence")
    status = result["operational_status"]
    # Micro is the explicit operational default; macro and per-property
    # scores are also reported as required by the manuscript.
    replace_default(report,stage,"CN5",status if complete else "blocked",
                    result["micro"] if status=="computed" else None,reason,artifact)
    for name in ("micro","macro"):
        report.metrics.append(MetricResult(stage=stage,metric_id="CN5",
            variant="equivalent_"+name,status=status if result[name] is not None else "undefined",
            value=result[name],reason=reason,artifacts=[artifact]))
    return result


def run_information(*,report,root,out,dataset,sources,ir,graph_path,preparation_report=None):
    graph=Graph().parse(graph_path,format="turtle")
    events=trace(ir)
    parity=audit(events,graph)["support_sets_equal"]
    e2,ev2,pop2=population_for(out,"E2")
    require(pop2["graph_sha256"]==sha256_file(graph_path),"Population graph hash mismatch")
    report_cn5(report,out,"E2",graph,e2,ev2,verified=True)
    e1,ev1,_=population_for(out,"E1")
    report_cn5(report,out,"E1",(e.triple for e in events),e1,ev1,verified=parity)
    require(parity,"Trace support mismatch")
    if dataset.id!="gtfs_madrid_compact" or not dataset.evaluation.source_reference_spec:
        return
    source_root=sources[0].parent
    spec_path=checked_file(root,dataset.evaluation.identity_spec)
    req_path=checked_file(root,dataset.evaluation.source_reference_spec)
    spec=load_manifest(spec_path,IdentitySpec)
    req=load_manifest(req_path,ReferenceRequirements)
    require((spec.dataset_id,spec.dataset_version)==(req.dataset_id,req.dataset_version)==
            (dataset.id,dataset.version),"Information inventory mismatch")
    prepared=verified_prepared_sources(source_root,preparation_report) if preparation_report else {}
    result=evaluate_information(spec,req,source_root,ir,graph,e2,prepared=prepared)
    artifact="evaluation/E2/cm2_direct.json"
    result.update(identity_spec_sha256=sha256_file(spec_path),
                  requirements_sha256=sha256_file(req_path),graph_sha256=sha256_file(graph_path),
                  source_sha256={p.name:sha256_file(p) for p in sources})
    dump(out/artifact,result)
    report.modules["E2"].artifacts.append(artifact)
    for name in ("micro","macro"):
        if result[name] is not None:
            report.metrics.append(MetricResult(stage="E2",metric_id="CM2",
                variant="direct_"+name,status="partial",value=result[name],
                reason="Direct source-information witnesses only; indirect paths and transformations unresolved",
                artifacts=[artifact]))

    for name in ("micro","macro"):
        value = result["relationships"][name]
        if value is not None:
            report.metrics.append(MetricResult(stage="E2",metric_id="CM2",
                variant="relationships_direct_"+name,status="partial",value=value,
                reason="Direct source relationship witnesses; indirect paths unresolved",
                artifacts=[artifact]))


    from kgc_eval.evaluation.relationship_paths import evaluate_relationships
    paths = evaluate_relationships(spec,req,source_root,ir,graph,e2,prepared=prepared)
    target = "evaluation/E2/cm2_relationship_paths.json"
    paths.update(identity_spec_sha256=sha256_file(spec_path),
                 requirements_sha256=sha256_file(req_path),graph_sha256=sha256_file(graph_path),
                 source_sha256={p.name:sha256_file(p) for p in sources})
    dump(out/target,paths)
    report.modules["E2"].artifacts.append(target)
    for name in ("micro","macro"):
        if paths[name] is not None:
            report.metrics.append(MetricResult(stage="E2",metric_id="CM2",
                variant="relationships_path_"+name,status="partial",value=paths[name],
                reason="Source-constrained explicit join paths; other representations unresolved",
                artifacts=[target]))
