"""Development evaluator: bind a submission, run E1 and M1, retain evidence."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import traceback
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pandas as pd
from rdflib import Graph

from kgc_eval import cq_dataset
from kgc_eval.benchmark_pq import run_pq, blocked_pq
from kgc_eval.benchmark_preparation import read_preparation, execute_preparation
from kgc_eval.benchmark_quality import mapping_quality, graph_quality, blocked_graph_quality
from kgc_eval.riot_validation import configured_jena_home
from kgc_eval.benchmark_contracts import (
    BenchmarkOntologies, ContractError, EvaluationReport, FileDigest, MetricResult,
    Outcome, SubmissionManifest, TaskManifest, canonical_sha256, checked_file,
    load_manifest, write_manifest,
)
from kgc_eval.benchmark_resources import load_dataset, prepare_task
from kgc_eval.blinkg_adapter.enum_preprocessing import ENUM_IRI, ENUM_NAME
from kgc_eval.blinkg_adapter.mapping_functions import GREL
from kgc_eval.blinkg_adapter.mapping_validation import (
    mapping_syntactic_validity_report, summarize_sv1, write_sv1_report,
)
from kgc_eval.blinkg_adapter.ontology_validation import (
    load_ontology_index, mapping_ontology_existence_report, RDF_FORMAT_BY_SUFFIX,
)
from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, load_prefixes
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.parent_resolution import POLICY as PARENT_REPAIR_POLICY
from kgc_eval.evaluation.blinkg import load_mapping_table, normalize_mapping_table, summarize_metrics
from kgc_eval.evaluation.exact import evaluate_exact
from kgc_eval.evaluation.semantic import evaluate_semantic
from kgc_eval.evaluation.sv1_similarity import similarity_sv1_report
from kgc_eval.benchmark_quality import ontology_context
from kgc_eval.materialization.morph import materialize_rml
from kgc_eval.rml_compiler.render_rml import render_rml, write_text


PROFILE = {
    "id": "development-quality-pq-v12",
    "m1_subject_constants": "absolute constant IRI when no template variables",
    "mapping_table_projection": "accept Object Term Type; legacy ten-column SA1/CN1/CM1 scope",
    "cs1_object_kind": "explicit term type, enumIRI, constant IRI and legacy entity joins",
    "sv1": "existing exact checks plus guarded lexical source-column and ontology-label resolution; no import closure",
    "sv1_similarity": {"threshold": 0.8, "backend": "lexical", "scope": "known source columns and unresolved plain class/property labels"},
    "functions": sorted({ENUM_NAME, ENUM_IRI, "grel:toUpperCase", GREL + "toUpperCase"}),
    "sa1": "raw, sim, hierraw, hiersim one-to-one normalized reference agreement; separate prefix registries; full local target vocabulary",
    "m1": "compiler lowering and materialization; no automatic semantic repair",
    "pq": "pq-rc1-provisional; direct mapping and supported enum lowering only; no preparation claims",
    "cq_shape_point_policy": "explicit source-join witness in either RDF direction; mapping-witness RDF type constraints",
    "cs2_failure_policy": "ROBOT 1.9.10 malformed typed literal rejection is an execution diagnosis, not a consistency verdict",
    "cq_mixed_join_policy": "unique explicit object join plus direct lexical equality; shared intermediate node; actual RDF values",
    "cq_calendar_policy": "explicit lexical identity projection; direct or composed recurring-calendar source join",
    "cq_time_policy": "direct string or xsd:time lexical GTFS elapsed time; actual graph values only",
    "cq_identity_policy": "verified same-source partition-equivalent keys; suppressed blank emissions not restored",
    "cq_enum_policy": "direct enumIRI; optional related class; injective codebook; verified RDF output",
    "quality": "local named-term CS1, CN1, CS2 assertion diagnostics; optional ROBOT",
    "sv2": "strict RIOT serialization validation; warnings, errors and fatal errors count as issues",
    "remaining_metrics": [],  # Operational variants integrated; availability is per run.
    "formal_scope_limits": ["unrestricted semantic correspondence", "full OWL reasoning subject to coverage gates",
                            "unrestricted CM2 reconstruction", "applicable PQ6 and CQ difficulty stratification"],
}


def dump(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8")


def package_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "unknown"


def evaluator_revision() -> str:
    # This must identify the evaluator checkout, not the dataset resource root.
    root = Path(__file__).resolve().parents[2]
    try:
        if not (root / ".git").exists():
            return "unknown"
        revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"],
                                           text=True, stderr=subprocess.DEVNULL, timeout=10).strip()
        dirty = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain",
                                         "--untracked-files=no"], text=True,
                                        stderr=subprocess.DEVNULL, timeout=10).strip()
        return revision + ("-dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def read_bundle(path: Path, name: str, model):
    file = path / name if path.is_dir() else path
    return load_manifest(checked_file(file.parent, file.name), model), file.parent.resolve()


def copy_file(source_root: Path, relative: str, destination: Path) -> None:
    source = checked_file(source_root, relative)
    target = destination / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def resource_inventory(root: Path, manifest: str, dataset) -> list[dict]:
    """Record evaluation-side bytes, including gold not present in the task."""
    contract_path = checked_file(root, dataset.evaluation.cq_contract)
    cq = cq_dataset.load(contract_path, root=root)
    raw = json.loads(contract_path.read_text(encoding="utf-8"))
    base = contract_path.parent / raw["path_base"] if "path_base" in raw else root
    paths = {manifest, *dataset.evaluator_paths()}
    for file in [cq.annotations, base / raw["instance_file"], cq.gold_root / "manifest.json",
                 *(cq.gold_root / e["gold"] for e in cq.gold_entries().values())]:
        paths.add(file.resolve().relative_to(root).as_posix())
    return [FileDigest.from_file(root, p).model_dump(mode="json") for p in sorted(paths)]


def ontology_graph(paths: list[Path]) -> tuple[Graph, dict[str, str]]:
    graph = Graph()
    candidates: dict[str, set[str]] = {}
    for path in paths:
        # JSON-LD can fetch remote contexts; this local profile does not permit it.
        if path.suffix.lower() == ".jsonld":
            raise ContractError("JSON-LD ontology parsing is unsupported in the local profile")
        local = Graph()
        local.parse(str(path), format=RDF_FORMAT_BY_SUFFIX[path.suffix.lower()])
        graph += local
        for prefix, ns in local.namespaces():
            if prefix and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", str(prefix)):
                candidates.setdefault(str(prefix), set()).add(str(ns))
    # Do not guess which namespace an ambiguous prefix means.
    prefixes = {p: next(iter(values)) for p, values in candidates.items() if len(values) == 1}
    return graph, prefixes


def metric(metric_id: str, variant: str, value, artifact: str, *, reason: str | None = None):
    if value is None:
        return MetricResult(metric_id=metric_id, stage="E1", variant=variant, status="undefined",
                            reason="No applicable denominator", artifacts=[artifact])
    return MetricResult(metric_id=metric_id, stage="E1", variant=variant,
                        status="partial" if reason else "computed", reason=reason,
                        value=value, artifacts=[artifact])


def failed_metric(metric_id: str, variant: str, reason: str, artifact: str | None = None):
    return MetricResult(metric_id=metric_id, stage="E1", variant=variant, status="error",
                        reason=reason, artifacts=[artifact] if artifact else [])


def evaluate_submission(*, root: Path, dataset_manifest: str, task: Path,
                        submission: Path, out_dir: Path, run_id: str,
                        cq_ids: list[str] | None = None, cq_timeout: int = 180,
                        source_preparation: Path | None = None, robot: str | None = None,
                        reasoner: str = "HermiT", reasoner_timeout: int = 600,
                        jena_home: str | None = None, riot_timeout: int = 120,
                        sa1_threshold: float = 0.8, sa1_similarity_backend: str = "lexical",
                        m1_profile: str = "strict") -> EvaluationReport:
    root = Path(root).resolve()
    task_model, task_root = read_bundle(Path(task), "task.json", TaskManifest)
    sub, sub_root = read_bundle(Path(submission), "submission.json", SubmissionManifest)
    submission_hash = sub.verify(task_model, task_root, sub_root)
    dataset = load_dataset(root, dataset_manifest)
    if (dataset.id, dataset.version) != (task_model.dataset_id, task_model.dataset_version):
        raise ContractError("Task does not match registered dataset/version")
    out = Path(out_dir).resolve()
    if out.exists() or out.is_relative_to(task_root) or out.is_relative_to(sub_root):
        raise ContractError("Run output must be a fresh directory outside input bundles")
    # Bind to the registered data/context, not just self-consistent candidate files.
    with tempfile.TemporaryDirectory() as temp:
        expected = prepare_task(root=root, manifest=dataset_manifest, task_id=task_model.task_id,
                                scenario=task_model.scenario, ontology_set=task_model.ontology_set,
                                context=task_model.context, out_dir=Path(temp) / "expected")
        if expected.fingerprint() != task_model.fingerprint():
            def digests(bundle):
                return {item.path: item.sha256 for item in
                        [*bundle.inputs.files(), bundle.mapping_specification]}

            registered, supplied = digests(expected), digests(task_model)
            different = sorted(path for path in registered.keys() | supplied.keys()
                               if registered.get(path) != supplied.get(path))
            detail = ", ".join(different) or "manifest fields or input order"
            raise ContractError(f"Task differs from registered dataset/context bytes: {detail}")
    contract = cq_dataset.load(checked_file(root, dataset.evaluation.cq_contract), root=root)
    selected = list(contract.eligible) if cq_ids is None else cq_ids
    if cq_timeout <= 0 or len(selected) != len(set(selected)) or not set(selected) <= set(contract.eligible):
        raise ContractError("Invalid CQ subset or timeout")
    if m1_profile not in {"strict", "repair"}:
        raise ContractError("Supported M1 profiles: strict, repair (partial not implemented)")
    if m1_profile == "repair" and source_preparation is not None:
        raise ContractError("Parent repair is not combined with evaluator-selected source preparation")
    preparation = read_preparation(source_preparation, task_model) if source_preparation else None
    if reasoner_timeout <= 0:
        raise ContractError("Reasoner timeout must be positive")
    if riot_timeout <= 0:
        raise ContractError("RIOT timeout must be positive")
    if not 0 <= sa1_threshold <= 1 or sa1_similarity_backend not in {"lexical", "embedding"}:
        raise ContractError("Invalid SA1 similarity configuration")
    jena_home = configured_jena_home(jena_home)
    profile = {**PROFILE, "cq_ids": selected, "cq_timeout": cq_timeout,
               "sa1_configuration": {"modes": ["raw", "sim", "hierraw", "hiersim"],
                                     "threshold": sa1_threshold, "similarity_backend": sa1_similarity_backend,
                                     "ancestor_penalty": 1.0, "descendant_penalty": 2.0},
               "riot": {"jena_home": jena_home, "timeout": riot_timeout, "strict": True, "checking": True},
               "reasoning": {"robot": robot, "reasoner": reasoner, "timeout": reasoner_timeout,
                             "coverage_policy": "local-owl2dl-hermit-v1", "profile": "DL"}}
    if preparation is not None:
        profile.update(id="development-quality-pq-assisted-v11",
                       explicit_source_preparation=preparation,
                       pq="pq-rc1-provisional; explicit distinct-key preparation and enum lowering only",
                       sv1="assisted mapping against original task sources; derived-source references are not original inputs")
    profile["cq_calendar_role_policy"] = "attribute-backed rule roles and explicit same-key shared-parent paths"
    profile["id"] += "-calendar-v1"
    if m1_profile == "repair":
        profile.update(id="development-quality-pq-v12-parent-repair-v3",
                       m2_parent_provenance="executed-parent-planner-view-v1",
                       m1="explicit audited existing-parent identity resolution; no new mapping decisions",
                       parent_repair_policy=PARENT_REPAIR_POLICY)
    if dataset.evaluation.identity_spec:
        profile["identity_evidence"] = "provisional-key-prepared-v6-partition-equivalent"
        profile["population_metrics"] = ("source-population-component-evidence-v1"
                                         if dataset.evaluation.population_policy
                                         else "source-population-v3-cross-table-group-context")
        profile["semantic_accuracy"] = "reference-mapping-provenance-operational-v8-alternative-keys"
    if dataset.evaluation.source_reference_spec:
        profile["cm1"] = "declared-source-reference-v1"
    profile["id"] += "-enum-json-v1"
    profile["sa1_function_output_normalization"] = "enum-iri-json-object-v1"
    profile["m1_parent_diagnostics"] = "source-group-orientation-v1"
    profile["id"] += "-parent-decimal-v1"
    profile["id"] += "-contextual-roles-v1"
    profile["cq_role_resolution"] = "bounded-contextual-exact-key-roles-v1"
    profile["id"] += "-explicit-composed-fk-v1"
    profile["cq_join_provenance"] = "executed-parent-pointer-and-explicit-composed-fk-v1"
    profile["id"] += "-ppds-reference-outputless-cs2-v1"
    profile["semantic_reference_adapter"] = "frozen-gtfs-and-ppds-replay-v1"
    profile["id"] += "-distinguishing-context-cs2fix-v1"
    profile["semantic_pattern_alignment"] = "source-key-and-context-v4-distinguishing-evidence"
    profile["id"] += "-duplicate-disposition-v1"
    profile["semantic_duplicate_policy"] = "isolated-projection-confirmed-duplicate-disposition-v1"
    profile["id"] += "-reasoning-input-audit-v2"
    profile["id"] += "-import-registry-v1"
    profile["reasoning"]["input_policy"] = "frozen-local-ontology-documents-v3"
    profile["id"] += "-owl-entailment-v1"
    profile["reasoning"]["sa3_policy"] = "hermit-directed-named-assertions-v1"
    profile["id"] += "-cn1-named-scc-v1"
    profile["cn1_equivalence"] = "named-mutual-subsumption-compatible-property-categories-v1"
    profile["id"] += "-cn5-exact-temporal-v1"
    profile["cn5_equivalence"] = "exact-datatype-source-identity-v2"
    profile["id"] += "-cn4-mapping-multiset-v1"
    profile["cn4_policy"] = "compiled-csv-pom-record-join-multiset-v1"
    profile["id"] += "-cn5-comparison-coverage-v1"
    profile["cn5_equivalence"] = "exact-datatype-source-identity-comparison-coverage-v3"
    profile["id"] += "-pq-pipeline-answer-sets-v1-cq-literal-event-v4"
    profile["pq_scoring_policy"] = "manuscript-pipeline-answer-sets-v1; RC1 conditional diagnostics retained"
    profile["pq"] = "all eligible attempted answer sets; attempted pipeline failures score zero; omitted attempts block full defaults"
    profile["id"] += "-cn1-owl-v1"
    profile["reasoning"]["cn1_policy"] = "baseline-owl-named-schema-equivalence-v1"
    profile["id"] += "-shared-hierarchy-kind-guard-v1"
    profile["sa1_configuration"]["identifier_guard"] = "plain-unresolved-label-only-v2"
    profile["hierarchy_property_kind_policy"] = "shared-explicit-or-inherited-kind-guard-v1"
    if dataset.evaluation.population_policy:
        profile["id"] += "-population-components-v1-primary-alignment-v1"
        profile["semantic_pattern_alignment"] = "source-key-and-context-v5-primary-role"
        if dataset.evaluation.relationship_policy:
            profile["id"] += "-supporting-bridge-v1"
            profile["semantic_pattern_alignment"] = "source-key-and-context-v7-same-owner-bridge"
            profile["id"] += "-same-owner-alignment-v1"
    profile["reasoning"]["save_reasoned_output"] = False
    profile["assertion_trace"] = "csv-ir-replay-decimal-v2"
    profile["cell_coverage"] = "csv-cell-preservation-v2"
    if dataset.evaluation.relationship_policy:
        profile["id"] += "-combined-cm2-v2"
        profile["combined_cm2"] = "required-occurrence-values-and-relationships-v2; diagnostic, distinct-unit variant separate"
        profile["id"] += "-anchored-cm2-v1"
        profile["anchored_cm2"] = "distinct-source-owner-units-v1; explicit provenance witnesses"
        profile["id"] += "-cm2-path-coverage-guards-v1-inverse-fk-v1"
        profile["cm2_relationship_witnesses"] = "explicit joins, full-source equivalent owner FK, verified inverse FK subject projections, bounded composed FK paths"
    if dataset.evaluation.population_policy:
        profile["id"] += "-join-only-component-v1"
        profile["population_component_scope"] = "registered positive source evidence; attribute-free full-key bridges; isolated anchor connectivity"
        profile["id"] += "-attachment-owner-refinement-v1"
        profile["attachment_component_policy"] = "registered non-entity attachment; full-source functional owner projection; isolated observed anchor"
        profile["attachment_semantic_alignment"] = "equal original record footprints; isolated pairs; splits and merges retained"
    profile["id"] += "-report-scope-audit-v1-record-attachment-v1-alternative-semantic-keys-v1"
    profile["semantic_alternative_key_policy"] = "same-original-snapshot-bijective-lexical-partitions-and-shared-context-v1"
    profile["id"] += "-cross-table-group-role-v1"
    profile["group_role_policy"] = "original-full-key-joins-to-all-constituent-record-roles-v1"
    profile["id"] += "-shared-source-equivalence-v1"
    profile["source_equivalence"] = "lexical-full-snapshot-partition-functional-projection-and-column-equality-v1"
    if dataset.evaluation.identity_spec and not dataset.evaluation.population_policy:
        profile["id"] += "-fk-subject-alias-v2"
        profile["subject_alias_policy"] = "original-fk-target-key-identical-constructor-type-and-repeated-key-literal-v2"
    profile["id"] += "-cq-shared-key-observed-path-v2"
    profile["cq_path_equivalence"] = "source-verified-shared-key-equal-observed-full-bindings-and-record-attachment-v2"
    profile["cq_attachment_tie_break"] = "verified-same-record-triangle-v1"
    if dataset.evaluation.identity_spec:
        profile["information_diagnostics"] = "direct-and-path-witnesses-and-equivalent-values-v2"
    inventory = resource_inventory(root, dataset_manifest, dataset)
    modules = {stage: Outcome(status="not_implemented", reason="Not wired into this development profile")
               for stage in ("E1", "M1", "E2", "M2", "E3")}
    report = EvaluationReport(
        run_id=run_id, task_id=task_model.task_id, dataset_id=dataset.id,
        dataset_version=dataset.version, scenario=task_model.scenario,
        system_id=sub.system_id, task_sha256=task_model.fingerprint(),
        submission_sha256=submission_hash, evaluator_version=package_version("kgc-eval-pipeline"),
        evaluator_commit=evaluator_revision(), evaluation_profile=profile["id"],
        profile_sha256=canonical_sha256(profile), modules=modules,
    )
    out.mkdir(parents=True, exist_ok=False)
    task_copy, sub_copy = out / "task", out / "submission"
    task_copy.mkdir()
    sub_copy.mkdir()
    for item in task_model.inputs.files() + [task_model.mapping_specification]:
        copy_file(task_root, item.path, task_copy)
    for path in sub.local_files():
        copy_file(sub_root, path, sub_copy)
    write_manifest(task_copy / "task.json", task_model)
    write_manifest(sub_copy / "submission.json", sub)
    if sub.verify(task_model, task_copy, sub_copy) != submission_hash:
        raise ContractError("Input bytes changed during run initialization")
    dump(out / "evaluation_profile.json", profile)
    dump(out / "run_metadata.json", {
        "evaluation_resource_inventory": inventory,
        "evaluation_resource_sha256": canonical_sha256(inventory),
        "dependencies": {name: package_version(name) for name in
                         ("kgc-eval-pipeline", "morph-kgc", "rdflib", "pandas", "pydantic")},
        "note": "Evaluation resource inventory records hashes, not a complete private snapshot.",
    })
    write_manifest(out / "report.json", report)

    def checkpoint():
        # Revalidate after updates, including metric uniqueness.
        write_manifest(out / "report.json", EvaluationReport.model_validate(report.model_dump(mode="json")))

    mapping = sub_copy / sub.mapping
    sources = [task_copy / f.path for f in task_model.inputs.data]
    target = isinstance(sub.ontologies, BenchmarkOntologies)
    ontologies = ([task_copy / p for p in sub.ontologies.used] if target else
                  [sub_copy / p for p in sub.ontologies.files])
    reference = dataset.ontology_sets[task_model.ontology_set].reference if target else None
    if reference:
        copy_file(root, reference.mapping, out / "evaluation_resources")
        reference_mapping = out / "evaluation_resources" / reference.mapping
        expected_hash = next(f["sha256"] for f in inventory if f["path"] == reference.mapping)
        if FileDigest.from_file(out / "evaluation_resources", reference.mapping).sha256 != expected_hash:
            raise ContractError("Reference mapping changed during run initialization")

    def diagnostic(path: str, exc: Exception) -> str:
        dump(out / path, {"exception": type(exc).__name__, "reason": str(exc),
                          "traceback": traceback.format_exc()})
        return f"{type(exc).__name__}: {exc}"

    prefix_error = None
    candidate_graph = None
    prefixes = None
    try:
        candidate_graph, derived = ontology_graph(ontologies)
        supplied = load_prefixes(sub_copy / sub.prefixes) if sub.prefixes else {}
        prefixes = build_prefix_registry(extra_prefixes={**derived, **supplied})
        dump(out / "processing/M1/prefixes.json", prefixes)
    except Exception as exc:
        prefix_error = diagnostic("processing/M1/prefix_error.json", exc)

    # E1: assess the original bytes independently from M1 success.
    sv_artifact = "evaluation/E1/sv1.json"
    sv_variants = ("micro", "macro", "sim_micro", "sim_macro")
    sa_modes = ("raw", "sim", "hierraw", "hiersim")
    sa_variants = tuple(f"{mode}_{v}" for mode in sa_modes for v in ("micro", "macro"))
    if prefix_error:
        report.metrics.extend(failed_metric("SV1", v, prefix_error, "processing/M1/prefix_error.json")
                              for v in sv_variants)
    else:
        try:
            checks = mapping_syntactic_validity_report(mapping, sources, extra_prefixes=prefixes,
                                                        function_registry=set(PROFILE["functions"]))
            sv_index = load_ontology_index(ontologies)
            checks = pd.concat([checks, mapping_ontology_existence_report(
                mapping, sv_index, extra_prefixes=prefixes)], ignore_index=True)
            summary = summarize_sv1(checks)
            write_sv1_report(checks, out / "evaluation/E1/sv1.csv")
            dump(out / sv_artifact, summary)
            report.metrics.extend(metric("SV1", v, summary[v]["score"], sv_artifact,
                                         reason="Current criterion implementation; no ontology import closure")
                                  for v in ("micro", "macro"))
        except Exception as exc:
            reason = diagnostic("evaluation/E1/sv1_error.json", exc)
            report.metrics.extend(failed_metric("SV1", v, reason, "evaluation/E1/sv1_error.json")
                                  for v in sv_variants)
        else:
            sim_artifact = "evaluation/E1/sv1_sim.json"
            try:
                relaxed = similarity_sv1_report(checks, sources, sv_index,
                                               ontology_context(ontologies), threshold=0.8)
                sim_summary = summarize_sv1(relaxed)
                write_sv1_report(relaxed, out / "evaluation/E1/sv1_sim.csv")
                dump(out / sim_artifact, {"mode": "sim", "threshold": 0.8,
                    "backend": "lexical", "scope": PROFILE["sv1_similarity"]["scope"],
                    "raw_failures_accepted": int(((relaxed["Raw Status"] == "fail") &
                                                  (relaxed["Status"] == "pass")).sum()),
                    **sim_summary})
                report.metrics.extend(metric("SV1", f"sim_{v}", sim_summary[v]["score"], sim_artifact,
                    reason="Relaxed resolvability diagnostic; threshold provisional; structural criteria exact only")
                    for v in ("micro", "macro"))
            except Exception as exc:
                reason = diagnostic("evaluation/E1/sv1_sim_error.json", exc)
                report.metrics.extend(failed_metric("SV1", f"sim_{v}", reason,
                    "evaluation/E1/sv1_sim_error.json") for v in ("micro", "macro"))

    if not reference:
        report.metrics.extend(MetricResult(metric_id="SA1", stage="E1", variant=v,
            status="not_applicable", reason="No compatible target reference mapping")
            for v in sa_variants)
    elif prefix_error:
        report.metrics.extend(failed_metric("SA1", v, prefix_error, "processing/M1/prefix_error.json")
                              for v in sa_variants)
    else:
        try:
            # Candidate prefixes must never reinterpret the reference's CURIEs.
            reference_graph, reference_prefixes = ontology_graph(
                [task_copy / f.path for f in task_model.inputs.ontologies])
            pred = normalize_mapping_table(load_mapping_table(mapping), candidate_graph, prefixes)
            gold = normalize_mapping_table(load_mapping_table(reference_mapping), reference_graph,
                                           reference_prefixes)

        except Exception as exc:
            reason = diagnostic("evaluation/E1/sa1_error.json", exc)
            report.metrics.extend(failed_metric("SA1", v, reason, "evaluation/E1/sa1_error.json")
                                  for v in sa_variants)
        else:
            # Each mode fails independently; missing optional embedding dependencies
            # must not erase raw or hierarchy-only scores.
            for mode in sa_modes:
                artifact = f"evaluation/E1/sa1_{mode}.json"
                try:
                    diagnostics = {}
                    metrics = (evaluate_exact(pred, gold) if mode == "raw" else
                               evaluate_semantic(pred, gold, reference_graph, mode=mode,
                                                 threshold=sa1_threshold,
                                                 similarity_backend=sa1_similarity_backend,
                                                 diagnostics=diagnostics))
                    summary = summarize_metrics(metrics)
                    detail = {"mode": mode, "reference_status": reference.status,
                              "alignment": "one-to-one normalized mapping rows; separate prefix registries",
                              **summary}
                    reasons = []
                    if reference.status == "provisional":
                        reasons.append("Agreement with provisional mapping reference")
                    if mode != "raw":
                        detail["ontology_scope"] = "Full local target vocabulary; named axioms only; no import closure"
                        detail["non_ontology_fields"] = "exact-only"
                    if mode in {"sim", "hiersim"}:
                        detail.update(threshold=sa1_threshold,
                                      similarity_backend=sa1_similarity_backend,
                                      similarity_guard="Unresolved ontology labels only; unique best candidate of correct kind",
                                      similarity_diagnostics=diagnostics)
                        reasons.append("Similarity threshold not calibrated")
                    if mode in {"hierraw", "hiersim"}:
                        detail.update(ancestor_penalty=1.0, descendant_penalty=2.0)
                        reasons.append("Named hierarchy and equivalence axioms only")
                    dump(out / artifact, detail)
                    report.metrics.extend(metric("SA1", f"{mode}_{v}", summary[v]["f1"], artifact,
                                                 reason="; ".join(reasons) or None)
                                          for v in ("micro", "macro"))
                except Exception as exc:
                    error_artifact = f"evaluation/E1/sa1_{mode}_error.json"
                    reason = diagnostic(error_artifact, exc)
                    report.metrics.extend(failed_metric("SA1", f"{mode}_{v}", reason, error_artifact)
                                          for v in ("micro", "macro"))
    # Consistency and conciseness use the full supplied target vocabulary, not
    # only the candidate-declared subset. Arbitrary tasks use submitted files.
    quality_ontologies = [task_copy / f.path for f in task_model.inputs.ontologies] if target else ontologies
    mapping_quality(report=report, out=out, mapping=mapping, sources=sources,
                    ontologies=quality_ontologies, prefixes=prefixes, prefix_error=prefix_error)
    if dataset.evaluation.source_reference_spec:
        from kgc_eval.benchmark_cm1 import run_cm1
        for f in inventory:
            FileDigest.model_validate(f).verify(root)
        run_cm1(report=report, root=root, out=out, dataset=dataset,
                mapping=mapping, sources=sources, preparation=preparation)
    report.modules["E1"] = Outcome(status="partial", reason="Development profile: SV1, four SA1 modes, CS1, CN1 and registered CM1",
                                   artifacts=sorted(p.relative_to(out).as_posix() for p in (out / "evaluation/E1").glob("*.json")))
    checkpoint()

    m1 = out / "processing/M1"
    m1.mkdir(parents=True, exist_ok=True)
    artifacts = []
    parent_audit = []
    preparation_path = prepared_root = None
    if prefix_error:
        report.modules["M1"] = Outcome(status="blocked", reason=prefix_error,
                                       artifacts=["processing/M1/prefix_error.json"])
    else:
        try:
            execution_sources = sources
            if preparation is not None:
                preparation_path, prepared_root, extra_sources = execute_preparation(
                    preparation, task_copy, m1)
                execution_sources = sources + extra_sources
                artifacts.extend(["processing/M1/source_preparation.json",
                                  "processing/M1/source_preparation_report.json"])
            ir = blinkg_table_to_triplesmap_ir(mapping, execution_sources, extra_prefixes=prefixes,
                                              working_dir=m1 / "prepared",
                                              repair_ontology=candidate_graph if m1_profile == "repair" else None,
                                              parent_audit=parent_audit)
            dump(m1 / "triplesmap_ir.json", ir)
            artifacts.append("processing/M1/triplesmap_ir.json")
            dump(m1 / "source_transformations.json", ir.get("source_transformations", []))
            artifacts.append("processing/M1/source_transformations.json")
            write_text(m1 / "mapping.rml.ttl", render_rml(ir))
            artifacts.append("processing/M1/mapping.rml.ttl")
            count = materialize_rml(m1 / "mapping.rml.ttl", m1 / "graph.ttl")
            artifacts.append("processing/M1/graph.ttl")
            dump(m1 / "materialization.json", {"triples": count, "repair_attempted": m1_profile == "repair", "explicit_source_preparation": preparation is not None,
                 "note": "Parent identity resolution recorded separately; original mapping unchanged." if m1_profile == "repair" else "Compiler lowering recorded in IR; no automatic repair of invalid predictions."})
            artifacts.append("processing/M1/materialization.json")
            report.modules["M1"] = Outcome(status="computed", artifacts=artifacts)
        except Exception as exc:
            reason = diagnostic("processing/M1/error.json", exc)
            report.modules["M1"] = Outcome(status="error", reason=reason,
                                           artifacts=artifacts + ["processing/M1/error.json"])
    if not prefix_error:
        audit_path = "processing/M1/parent_resolution.json"
        dump(out / audit_path, {"profile": m1_profile, "policy": PARENT_REPAIR_POLICY,
             "scope": "parent dependencies after successful source validation and grouping; not comprehensive row validation",
             "resolved": sum(e["status"] == "resolved" for e in parent_audit),
             "unresolved": sum(e["status"] == "unresolved" for e in parent_audit),
             "entries": parent_audit})
        report.modules["M1"].artifacts.append(audit_path)
    if dataset.evaluation.identity_spec and "processing/M1/triplesmap_ir.json" in artifacts:
        try:
            from kgc_eval.benchmark_population import run_population
            for f in inventory:
                FileDigest.model_validate(f).verify(root)
            run_population(report=report, root=root, out=out, dataset=dataset,
                           sources=sources, ir=ir, ontologies=quality_ontologies, stage="E1",
                           preparation_report=json.loads((m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                           if preparation is not None else None)
        except Exception as exc:
            artifact = "evaluation/E1/population_error.json"
            diagnostic(artifact, exc)
            report.modules["E1"].artifacts.append(artifact)
    if report.modules["M1"].status != "computed":
        for stage in ("E2", "M2", "E3"):
            report.modules[stage] = Outcome(status="blocked", reason="M1 did not materialize a graph")
    checkpoint()
    if report.modules["M1"].status == "computed":
        import_registry = checked_file(root, dataset.evaluation.import_registry) if target and dataset.evaluation.import_registry else None
        graph_quality(report=report, out=out, ontologies=quality_ontologies,
                      graph_path=m1 / "graph.ttl", reference=reference,
                      robot=robot, reasoner=reasoner, timeout=reasoner_timeout,
                      jena_home=jena_home, riot_timeout=riot_timeout, import_registry=import_registry,
                      reference_graph_path=checked_file(root, reference.graph) if reference and reference.graph else None)
        from kgc_eval.benchmark_trace import run_trace
        run_trace(report, out, ir, m1 / "graph.ttl")
        identity_summary = {}
        if dataset.evaluation.identity_spec:
            try:
                from kgc_eval.benchmark_population import run_population
                for f in inventory:
                    FileDigest.model_validate(f).verify(root)
                run_population(report=report, root=root, out=out, dataset=dataset,
                               sources=sources, ir=ir, ontologies=quality_ontologies, stage="E2",
                               graph_path=m1 / "graph.ttl",
                               preparation_report=json.loads((m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                               if preparation is not None else None)
            except Exception as exc:
                artifact = "evaluation/E2/population_error.json"
                diagnostic(artifact, exc)
                report.modules["E2"].artifacts.append(artifact)
        if dataset.evaluation.identity_spec and not dataset.evaluation.population_policy:
            try:
                from kgc_eval.evaluation.candidate_identity import audit_run
                for f in inventory:
                    FileDigest.model_validate(f).verify(root)
                identity_summary = audit_run(root=root, out=out, dataset=dataset,
                          spec_path=checked_file(root, dataset.evaluation.identity_spec),
                          source_root=sources[0].parent, ir=ir, graph_path=m1 / "graph.ttl",
                          reference=reference, preparation_report=json.loads(
                              (m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                          if preparation is not None else None)
                report.modules["E2"].artifacts.append("evaluation/E2/identity/summary.json")
            except Exception as exc:
                artifact = "evaluation/E2/identity/error.json"
                diagnostic(artifact, exc)
                report.modules["E2"].artifacts.append(artifact)
        if dataset.evaluation.identity_spec:
            try:
                from kgc_eval.benchmark_information import run_information
                for f in inventory:
                    FileDigest.model_validate(f).verify(root)
                run_information(report=report, root=root, out=out, dataset=dataset,
                                sources=sources, ir=ir, graph_path=m1 / "graph.ttl",
                                preparation_report=json.loads((m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                                if preparation is not None else None)
            except Exception as exc:
                artifact = "evaluation/E2/information_error.json"
                diagnostic(artifact, exc)
                report.modules["E2"].artifacts.append(artifact)
        try:
            from kgc_eval.benchmark_cells import run_cells
            for f in inventory:
                FileDigest.model_validate(f).verify(root)
            run_cells(report=report, root=root, out=out, dataset=dataset,
                      sources=sources, ir=ir, graph_path=m1 / "graph.ttl",
                      preparation_report=json.loads((m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                      if preparation is not None else None)
        except Exception as exc:
            artifact = "evaluation/E2/cell_coverage_error.json"
            diagnostic(artifact, exc)
            report.modules["E2"].artifacts.append(artifact)
        # E2 semantic accuracy does not depend on successful independent
        # source-role classification. Use the executed mapping patterns.
        from kgc_eval.evaluation.provenance_alignment import supports_reference
        if target and supports_reference(reference):
            try:
                from kgc_eval.evaluation.provenance_alignment import audit_provenance
                from kgc_eval.benchmark_semantic import run_aligned_semantic
                for f in inventory:
                    FileDigest.model_validate(f).verify(root)
                provenance = audit_provenance(
                    root=root, out=out, reference=reference,
                    source_root=sources[0].parent, ir=ir, graph_path=m1 / "graph.ttl",
                    preparation_report=json.loads(
                        (m1 / "source_preparation_report.json").read_text(encoding="utf-8"))
                    if preparation is not None else None,
                    identity_spec=dataset.evaluation.identity_spec,
                    population_policy=dataset.evaluation.population_policy,
                    relationship_policy=dataset.evaluation.relationship_policy)
                report.modules["E2"].artifacts.append("evaluation/E2/provenance/alignment_projection.json")
                report.modules["E2"].artifacts.extend(run_aligned_semantic(
                    report=report, root=root, out=out, reference=reference,
                    graph_path=m1 / "graph.ttl", ontologies=quality_ontologies,
                    identity_summary=identity_summary, sources=sources, provenance=provenance,
                    robot=robot, reasoner_timeout=reasoner_timeout))
            except Exception as exc:
                artifact = "evaluation/E2/provenance/error.json"
                diagnostic(artifact, exc)
                report.modules["E2"].artifacts.append(artifact)
        checkpoint()
        run_pq(report=report, out=out, mapping=mapping, sources=sources, prefixes=prefixes,
               ir=ir, contract=contract, selected=selected, timeout=cq_timeout,
               preparation_manifest=preparation_path, prepared_root=prepared_root,
               gold_manifest=checked_file(root, dataset.evaluation.source_preparation)
               if dataset.evaluation.source_preparation else None,
               verify_resources=lambda: [FileDigest.model_validate(f).verify(root) for f in inventory],
               parent_audit=parent_audit if m1_profile == "repair" else None)
    else:
        if "processing/M1/triplesmap_ir.json" in artifacts:
            from kgc_eval.benchmark_trace import run_trace
            run_trace(report, out, ir)
        blocked_graph_quality(report, "M1 did not materialize a graph")
        blocked_pq(report, "M1 did not materialize a graph")
    checkpoint()
    return report
