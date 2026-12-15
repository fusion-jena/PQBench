"""Reference mapping provenance alignment for registered frozen reference fixtures.

This is separate from the independent source inventory used for conciseness
and completeness. The reference uses its maintained executable mapping
and explicit preparation; the candidate uses the IR actually executed.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from rdflib import Graph

from kgc_eval.benchmark_contracts import checked_file, sha256_file, load_manifest
from kgc_eval.blinkg_adapter.reference_compile import compile_reference
from kgc_eval.evaluation.mapping_provenance import catalog, match, serializable
from kgc_eval.evaluation.prepared_identity import verified_prepared_sources
from kgc_eval.evaluation.source_identity import CASE, require
from kgc_eval.evaluation.candidate_identity import dump
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.evaluation.assertion_trace import trace, audit
from kgc_eval.ppds_identity_review import verify_blob

PPDS_CASE = Path("datasets/ppds_curated_v2/reference")
PPDS_SOURCE = Path("datasets/ppds_curated_v2/InputData")
PPDS_GRAPH = "datasets/ppds_curated_v2/reference/materialized.ttl"
PPDS_PROVENANCE = (PPDS_CASE / "privacy_v2/registration_provenance.json").as_posix()


def supports_reference(reference):
    return bool(reference and (
        (reference.graph == (CASE / "reference_build/materialized.ttl").as_posix()
         and reference.executable_mapping == (CASE / "reference_mapping.csv").as_posix()) or
        (reference.graph == PPDS_GRAPH and reference.provenance == PPDS_PROVENANCE
         and reference.executable_mapping == (PPDS_CASE / "reference_mapping.csv").as_posix())))


def ppds_reference_catalog(root, reference, source_root, *, component_specs=None, relationship_spec=None):
    """Use frozen v2 resource hashes; recompile only the maintained mapping.

    Never recreate or replace the reference graph. Replay verifies that the
    current compiler actually accounts for the frozen reference assertions.
    """
    root, source_root = Path(root), Path(source_root)
    registration = json.loads(checked_file(root, reference.provenance).read_text(encoding="utf-8"))
    require((registration["dataset_id"], registration["dataset_version"]) == ("epo_ppds_curated", "v2"),
            "Unexpected PPDS reference registration")
    pinned = registration["evaluator_git_blobs"]
    prefix_path = (PPDS_CASE / "prefixes.ttl").as_posix()
    for path in (reference.executable_mapping, reference.graph, prefix_path):
        verify_blob(checked_file(root, path), pinned[path])
    snapshot, paths = {}, []
    for name, blob in sorted(registration["candidate_git_blobs"].items()):
        path = Path(name)
        if path.parent != PPDS_SOURCE:
            continue
        original = checked_file(root, name)
        candidate = checked_file(source_root, path.name)
        verify_blob(original, blob)
        verify_blob(candidate, blob)
        require(original.read_bytes() == candidate.read_bytes(), "Candidate source bytes differ from registered source")
        snapshot[path.name] = sha256_file(original)
        paths.append(original)
    require(bool(paths) and {p.name for p in paths} == {p.name for p in source_root.glob("*.csv")},
            "Reference source inventory differs")
    graph_path = checked_file(root, reference.graph)
    graph = Graph().parse(graph_path, format="turtle")
    require(len(graph) == registration["expected"]["identity"]["triples"], "Reference triple count differs")
    prefixes = {k: str(v) for k,v in Graph().parse(checked_file(root,prefix_path),format="turtle").namespaces() if k}
    with tempfile.TemporaryDirectory(prefix="kgc-ppds-reference-") as temp:
        ir = blinkg_table_to_triplesmap_ir(checked_file(root, reference.executable_mapping), paths,
                                           extra_prefixes=prefixes, working_dir=Path(temp))
        check = audit(trace(ir), graph)
        require(check["support_sets_equal"], "Reference mapping replay differs from frozen PPDS graph")
        catalogue = catalog(root / PPDS_SOURCE, ir, graph)
        if component_specs is not None:
            from kgc_eval.evaluation.population_components import extract_components
            _, edges, evidence = extract_components(*component_specs, root / PPDS_SOURCE, ir, graph=graph)
            catalogue["primary_edges"] = edges
            from kgc_eval.evaluation.supporting_alignment import attachment_footprints
            attachment_support = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1])))
                                  for r in evidence["supporting_correspondence"]}
            catalogue["attachment_footprints"] = attachment_footprints(
                *component_specs, catalogue, attachment_support)
            if relationship_spec is not None:
                from kgc_eval.evaluation.supporting_alignment import bridge_catalog, same_owner_components
                supporting = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1])))
                              for r in evidence["supporting_correspondence"]}
                catalogue["bridges"] = bridge_catalog(component_specs[0], relationship_spec,
                    root / PPDS_SOURCE, ir, graph, edges, supporting, catalogue)
                catalogue["same_owner_components"] = same_owner_components(component_specs[0],
                    root / PPDS_SOURCE, ir, graph, edges, supporting, catalogue)
            catalogue["primary_evidence"] = {
                "primary_subjects": len(evidence["primary_subjects"]),
                "unresolved_subjects": evidence["unresolved_subjects"],
                "issues": evidence["issues"],
            }
    return catalogue, {"graph_sha256": sha256_file(graph_path),
                       "executable_mapping_sha256": sha256_file(checked_file(root,reference.executable_mapping)),
                       "source_preparation_sha256": None,
                       "source_snapshot_sha256": snapshot,
                       "reference_prefixes_sha256": sha256_file(checked_file(root,prefix_path)),
                       "reference_registration_sha256": sha256_file(checked_file(root,reference.provenance)),
                       "reference_replay_audit": check}



def reference_catalog(root, reference):
    root = Path(root).resolve()
    case = root / CASE
    require(reference.graph == (CASE / "reference_build/materialized.ttl").as_posix()
            and reference.executable_mapping == (CASE / "reference_mapping.csv").as_posix(),
            "No supported reference compilation contract")
    provenance = json.loads((case / "reference_provenance.json").read_text(encoding="utf-8"))
    sampling = json.loads((case / "sampling_report.json").read_text(encoding="utf-8"))
    for name, digest in sampling["selected_sha256"].items():
        require(sha256_file(checked_file(case / "InputData", name)) == digest,
                f"Reference source changed: {name}")
    for path, field in [
        (case / "sampling_report.json", "sampling_report_sha256"),
        (case / "source_preparation.json", "source_preparation_sha256"),
        (checked_file(root, reference.executable_mapping), "executable_mapping_sha256"),
        (checked_file(root, reference.graph), "graph_sha256"),
    ]:
        require(sha256_file(path) == provenance[field], f"Reference artifact changed: {path.name}")
    graph = Graph().parse(checked_file(root, reference.graph), format="turtle")
    require(len(graph) == provenance["triples"], "Reference triple count differs")
    with tempfile.TemporaryDirectory(prefix="kgc-reference-provenance-") as temp:
        result = compile_reference(case, checked_file(root, reference.executable_mapping),
                                   Path(temp) / "work", retain_ir=True)
        ir = json.loads(Path(result["ir_path"]).read_text(encoding="utf-8"))
        prep = json.loads(Path(result["preparation_report"]).read_text(encoding="utf-8"))
        lineage = verified_prepared_sources(case / "InputData", prep)
        catalogue = catalog(case / "InputData", ir, graph, prepared=lineage)
    return catalogue, provenance


def audit_provenance(*, root, out, reference, source_root, ir, graph_path,
                     preparation_report=None, identity_spec=None, population_policy=None,
                     relationship_policy=None):
    """Use trusted original snapshots and real compiler IR on both sides."""
    root, out, source_root = map(Path, (root, out, source_root))
    folder = out / "evaluation/E2/provenance"
    require(supports_reference(reference), "No supported reference compilation contract")
    component_specs = None
    relationship_spec = None
    if identity_spec and population_policy and reference.graph == PPDS_GRAPH:
        from kgc_eval.evaluation.source_identity import IdentitySpec
        from kgc_eval.evaluation.population_components import ComponentPolicy
        component_specs = (load_manifest(checked_file(root, identity_spec), IdentitySpec),
                           load_manifest(checked_file(root, population_policy), ComponentPolicy))
    if component_specs is not None and relationship_policy:
        from kgc_eval.evaluation.combined_completeness import RelationshipPolicy
        relationship_spec = load_manifest(checked_file(root, relationship_policy), RelationshipPolicy)
    if reference.graph == PPDS_GRAPH:
        reference_cat, provenance = ppds_reference_catalog(root, reference, source_root,
                                                            component_specs=component_specs, relationship_spec=relationship_spec)
        snapshot = provenance["source_snapshot_sha256"]
    else:
        case = root / CASE
        sampling = json.loads((case / "sampling_report.json").read_text(encoding="utf-8"))
        snapshot = sampling["selected_sha256"]
        for name, digest in snapshot.items():
            require(sha256_file(checked_file(source_root, name)) == digest,
                    f"Candidate source differs from reference source: {name}")
        reference_cat, provenance = reference_catalog(root, reference)
    graph = Graph().parse(graph_path, format="turtle")
    prepared = verified_prepared_sources(source_root, preparation_report) if preparation_report else None
    from kgc_eval.evaluation.source_identity import IdentitySpec
    alias_spec = (load_manifest(checked_file(root, identity_spec), IdentitySpec)
                  if identity_spec and reference.graph != PPDS_GRAPH else None)
    candidate_cat = catalog(source_root, ir, graph, prepared=prepared, identity_spec=alias_spec)
    primary_edges = None
    if component_specs is not None:
        from kgc_eval.evaluation.population_components import extract_components
        _, edges, evidence = extract_components(*component_specs, source_root, ir,
                                               graph=graph, prepared=prepared)
        primary_edges = (edges, reference_cat["primary_edges"])
    group_proofs = None
    if identity_spec and component_specs is None:
        from kgc_eval.evaluation.source_identity import IdentitySpec
        from kgc_eval.evaluation.population import group_role_join_evidence
        spec = load_manifest(checked_file(root, identity_spec), IdentitySpec)
        group_proofs = group_role_join_evidence(spec, source_root, ir, graph=graph,
                                               prepared=prepared)
    result = match(candidate_cat, reference_cat, primary_edges=primary_edges,
                   group_role_proofs=group_proofs)
    if relationship_spec is not None:
        from kgc_eval.evaluation.supporting_alignment import (
            bridge_catalog, extend_alignment, same_owner_components, extend_same_owner_alignment)
        supporting = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1])))
                      for r in evidence["supporting_correspondence"]}
        bridges = bridge_catalog(component_specs[0], relationship_spec, source_root, ir, graph,
                                 edges, supporting, candidate_cat, prepared=prepared)
        result = extend_alignment(result, bridges, reference_cat["bridges"], candidate_cat, reference_cat)
        components = same_owner_components(component_specs[0], source_root, ir, graph,
                                           edges, supporting, candidate_cat, prepared=prepared)
        result = extend_same_owner_alignment(result, components,
            reference_cat["same_owner_components"], candidate_cat, reference_cat)
        result["supporting_alignment"]["relationship_policy_sha256"] = sha256_file(checked_file(root, relationship_policy))
    if component_specs is not None:
        from kgc_eval.evaluation.supporting_alignment import attachment_footprints, extend_attachment_alignment
        attachment_support = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1])))
                              for r in evidence["supporting_correspondence"]}
        result = extend_attachment_alignment(
            result, attachment_footprints(*component_specs, candidate_cat, attachment_support),
            reference_cat["attachment_footprints"], candidate_cat, reference_cat)
        result["primary_alignment"].update(
            candidate_unresolved_population_subjects=evidence["unresolved_subjects"],
            reference_population_evidence=reference_cat["primary_evidence"],
            identity_spec_sha256=sha256_file(checked_file(root, identity_spec)),
            population_policy_sha256=sha256_file(checked_file(root, population_policy)))
    result.update({
        "scope": "reference-to-candidate mapping pattern correspondence",
        "policy": ("source-key-and-context-v10-same-owner-attachment-footprints" if relationship_spec is not None
                   else "source-key-and-context-v10-primary-role-attachment-footprints" if primary_edges is not None
                   else "source-key-and-context-v9-alternative-keys-group-context"),
        "candidate_graph_sha256": sha256_file(graph_path),
        "reference_graph_sha256": provenance["graph_sha256"],
        "reference_mapping_sha256": provenance["executable_mapping_sha256"],
        "reference_preparation_sha256": provenance["source_preparation_sha256"],
        "source_snapshot_sha256": snapshot,
        **{k: provenance[k] for k in ("reference_prefixes_sha256", "reference_registration_sha256", "reference_replay_audit")
           if k in provenance},
        "projected_one_to_one_pairs": len(result["pairs"]),
        "excluded_shared_keys": len(result["excluded_pairs"]),
    })
    dump(folder / "candidate_catalog.json", serializable(candidate_cat))
    dump(folder / "reference_catalog.json", serializable(reference_cat))
    dump(folder / "alignment_projection.json", result)
    return result
