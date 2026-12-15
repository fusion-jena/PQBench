"""Candidate structural identity evidence, separate from semantic accuracy scores."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from rdflib import BNode, Graph, URIRef, RDF

from kgc_eval.benchmark_contracts import ContractError, checked_file, load_manifest, sha256_file
from kgc_eval.evaluation.source_identity import (
    CASE, IdentitySpec, VARIABLE, inventory, key_for, records, require, subject_iri,
    audit_compact_reference, equivalent_key_partitions,
)


def extract(spec: IdentitySpec, source_root: Path, ir: dict, graph: Graph, *, prepared=None):
    """Provisional structural evidence from exact source-key templates.

    The original lexical rows must be preserved in the compiler source.
    Direct/enum-only lowering and explicitly verified preparation lineage
    are supported; other preparation and role inference require evidence. An asserted type is an emission
    witness, not a criterion for identifying the source role.
    """
    prepared = prepared or {}
    keys = inventory(spec, source_root)
    paths = {s["id"]: Path(s["access"]) for s in ir["sources"]}
    observed = {str(s) for s in graph.subjects() if isinstance(s, URIRef)}
    edges, uncertain = set(), set()
    diagnostics = []
    unattributed_emission = False
    cache = {}
    from kgc_eval.evaluation.subject_aliases import subject_aliases
    aliases = subject_aliases(spec, source_root, ir, graph=graph, prepared=prepared)
    supported_ops = all(op.get("operation") == "enum_iri_column"
                        for op in ir.get("source_transformations", []))
    for tm in ir["triples_maps"]:
        source = tm["logical_source"]
        subject = tm["subject_map"]
        template_fields = frozenset(VARIABLE.findall(subject.get("template", "")))
        lineage = prepared.get(source)
        tables = lineage.tables if lineage else {source}
        original_fields = {lineage.aliases.get(f, f) if lineage else f for f in template_fields}
        roles = [r for r in spec.roles
                 if tables <= set(r.tables) and set(r.key) == original_fields
                 and len(original_fields) == len(template_fields)
                 and (not lineage or not lineage.group_only or r.cardinality == "group")]
        entry = {"triples_map": tm["id"], "source": source,
                 "original_tables": sorted(tables), "prepared_lineage": lineage is not None,
                 "role_candidates": [r.id for r in roles], "linked_rows": 0,
                 "unresolved_rows": 0}
        entry["key_match_mode"] = "exact" if roles else None
        entry["suppressed_blank_keys"] = 0
        diagnostics.append(entry)
        if not supported_ops:
            entry["reason"] = "unsupported_compiler_transformation"
            unattributed_emission = True
            continue
        try:
            if source not in cache:
                header, raw = (lineage.fields, lineage.rows) if lineage else records(checked_file(source_root, source))
                fields, actual = records(paths[source])
                require(set(header) <= set(fields), "Original fields missing from compiler source")
                project = lambda rows: Counter(tuple(r[k] for k in header) for r in rows)
                require(project(raw) == project(actual), "Compiler source changed original rows")
                cache[source] = actual
            rows = cache[source]
            if not roles and not lineage and template_fields:
                _, original_rows = records(checked_file(source_root, source))
                roles = [r for r in spec.roles
                         if tables <= set(r.tables) and set(r.key) < original_fields
                         and equivalent_key_partitions(original_rows, sorted(original_fields), r.key)]
                mode = "verified_candidate_superkey"
                if not roles:
                    roles = [r for r in spec.roles
                             if tables <= set(r.tables) and set(r.key) != original_fields
                             and equivalent_key_partitions(original_rows, sorted(original_fields), r.key)]
                    mode = "verified_candidate_alternative_key"
                if roles:
                    entry["role_candidates"] = [r.id for r in roles]
                    entry["key_match_mode"] = mode
                    entry["partition_proof_source_rows"] = len(original_rows)
        except (ValueError, OSError, KeyError) as exc:
            entry["reason"] = f"source_lineage_unverified: {exc}"
            unattributed_emission = True
            continue
        alias = aliases.get(tm["id"])
        if alias:
            roles = [r for r in spec.roles if r.id == alias["target_role"]]
            entry["role_candidates"] = [r.id for r in roles]
            entry["key_match_mode"] = "verified_foreign_key_subject_alias"
            entry["subject_alias_proof"] = alias
        types = {URIRef(p["object_map"]["constant"]) for p in tm["predicate_object_maps"]
                 if p["predicate_constant"] == str(RDF.type)
                 and p["object_map"].get("term_type") == "iri"
                 and "constant" in p["object_map"]}
        reason = ("ambiguous_role" if len(roles) > 1 else
                  "no_exact_role_key" if not roles else
                  "no_type_emission_witness" if not types else None)
        for row in rows:
            try:
                if (template_fields and all(f in row for f in template_fields)
                        and any(row[f] == "" for f in template_fields)):
                    # Validate the template shape independently. Verified null
                    # input suppresses an emission; it is not an unknown IRI.
                    subject_iri(subject, {**row, **{f: "kgc-null-check" for f in template_fields if row[f] == ""}})
                    entry["suppressed_blank_keys"] += 1
                    continue
                iri = subject_iri(subject, row)
            except ContractError:
                unattributed_emission = True
                entry["unresolved_rows"] += 1
                continue
            if (reason or iri not in observed or
                    not any((URIRef(iri), RDF.type, cls) in graph for cls in types)):
                entry["unresolved_rows"] += 1
                if iri in observed:
                    uncertain.add(iri)
                continue
            if alias:
                key = (alias["target_role"], (row[alias["foreign_key"]],))
                require(alias["values"].get(key[1][0]) == iri, "Alias proof mismatch")
            else:
                key = key_for(roles[0], row)
            require(key in keys, "Candidate correspondence outside independent inventory")
            edges.add((iri, key))
            entry["linked_rows"] += 1
        entry["reason"] = reason or ("unverified_row_emission" if entry["unresolved_rows"] else None)

    by_iri, by_key = defaultdict(set), defaultdict(set)
    for iri, key in edges:
        by_iri[iri].add(key)
        by_key[key].add(iri)
    object_only = {str(o) for _, p, o in graph if p != RDF.type and isinstance(o, URIRef)} - observed
    blank_subjects = {s for s in graph.subjects() if isinstance(s, BNode)}
    # If an unsupported map could emit an already-linked IRI, we cannot
    # certify which subjects are unaffected. Preserve evidence but withhold
    # the isolated projection until the emission can be attributed.
    unresolved = (observed - by_iri.keys()) | uncertain
    if unattributed_emission:
        unresolved.update(observed)
    return keys, edges, {
        "scope": "provisional exact or verified partition-equivalent key correspondence; not certified semantic identity",
        "verified_prepared_sources": sorted(prepared),
        "source_entities": len(keys),
        "represented_source_entities_with_evidence": len(by_key),
        "observed_candidate_subjects": len(observed),
        "subjects_with_evidence": len(by_iri),
        "correspondence_pairs": len(edges),
        "unresolved_subjects": sorted(unresolved),
        "unconfirmed_source_entities": sorted(keys - by_key.keys()),
        "duplicate_source_entities": [{"source_id": k, "iris": sorted(v)}
                                      for k, v in sorted(by_key.items()) if len(v) > 1],
        "colliding_subjects": [{"iri": i, "source_ids": sorted(v)}
                              for i, v in sorted(by_iri.items()) if len(v) > 1],
        "object_only_iris": sorted(object_only),
        "blank_subject_count": len(blank_subjects),
        "map_diagnostics": diagnostics,
        "unattributed_emission": unattributed_emission,
        "complete_subject_evidence": not unresolved and not blank_subjects and
            all(not d["reason"] and not d["unresolved_rows"] for d in diagnostics),
    }


def project_alignment(candidate_edges, reference_edges, unresolved=()):
    """Return only isolated one-to-one pairs; keep duplicates/collisions outside."""
    def indexes(edges):
        by_key, by_iri = defaultdict(set), defaultdict(set)
        for iri, key in edges:
            by_key[key].add(iri)
            by_iri[iri].add(key)
        return by_key, by_iri
    ckey, ciri = indexes(candidate_edges)
    rkey, riri = indexes(reference_edges)
    unresolved = set(unresolved)
    result, excluded = {}, []
    for key in sorted(ckey.keys() & rkey.keys()):
        c, r = ckey[key], rkey[key]
        if (len(c) == len(r) == 1 and all(len(ciri[i]) == 1 for i in c)
                and all(len(riri[i]) == 1 for i in r) and not (c & unresolved)):
            result[next(iter(c))] = next(iter(r))
        else:
            excluded.append({"source_id": key, "candidate_iris": sorted(c),
                             "reference_iris": sorted(r)})
    return result, excluded


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def audit_run(*, root, out, dataset, spec_path, source_root, ir, graph_path, reference,
              preparation_report=None):
    folder = out / "evaluation/E2/identity"
    spec = load_manifest(spec_path, IdentitySpec)
    require((spec.dataset_id, spec.dataset_version) == (dataset.id, dataset.version),
            "Identity specification differs from registered dataset")
    graph = Graph().parse(graph_path, format="turtle")
    from kgc_eval.evaluation.prepared_identity import verified_prepared_sources
    lineage = verified_prepared_sources(source_root, preparation_report) if preparation_report else None
    keys, edges, summary = extract(spec, source_root, ir, graph, prepared=lineage)
    summary.update(identity_spec_sha256=sha256_file(spec_path),
                   candidate_graph_sha256=sha256_file(graph_path))
    dump(folder / "candidate_correspondence.json",
         [{"iri": iri, "source_id": key} for iri, key in sorted(edges)])
    dump(folder / "summary.json", summary)
    # Only the compact GTFS reference has a verified reference compiler audit.
    if (reference and dataset.id == "gtfs_madrid_compact" and
            reference.graph == (CASE / "reference_build/materialized.ttl").as_posix() and
            reference.executable_mapping == (CASE / "reference_mapping.csv").as_posix() and
            spec_path.resolve() == (root / CASE / "identity_roles.json").resolve()):
        audit = audit_compact_reference(root, folder / "reference")
        refs = json.loads((folder / "reference/reference_correspondence.json").read_text(encoding="utf-8"))
        ref_edges = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1]))) for r in refs}
        ref_inventory = json.loads((folder / "reference/source_inventory.json").read_text(encoding="utf-8"))
        require(keys == {(k[0], tuple(k[1])) for k in ref_inventory},
                "Candidate/reference source inventories differ")
        pairs, excluded = project_alignment(edges, ref_edges, summary["unresolved_subjects"])
        dump(folder / "alignment_projection.json", {
            "scope": "provisional pairs for conditional aligned-subgraph diagnostics only",
            "pairs": pairs, "excluded_shared_keys": excluded,
            "reference_graph_sha256": audit["reference_graph_sha256"],
            "unresolved_candidate_subjects": summary["unresolved_subjects"],
        })
        summary["projected_one_to_one_pairs"] = len(pairs)
        summary["excluded_shared_keys"] = len(excluded)
        dump(folder / "summary.json", summary)
    return summary


def run_control(root: Path, out: Path, *, robot: str | None = None,
                reasoner_timeout: int = 600):
    """Real compiler/materializer control, deliberately incomplete and imperfect."""
    from kgc_eval.benchmark_contracts import ContextSelection, SubmissionManifest, write_manifest
    from kgc_eval.benchmark_resources import prepare_task
    from kgc_eval.benchmark_evaluate import evaluate_submission
    from kgc_eval.blinkg_adapter.to_triplesmap_ir import REQUIRED_COLUMNS
    root, out = root.resolve(), out.resolve()
    require(not out.exists(), "Use a fresh control directory")
    manifest = "benchmark_datasets/gtfs_madrid_compact.yaml"
    task = prepare_task(root=root, manifest=manifest, task_id="identity-control",
                        scenario="target", ontology_set="gtfs", context=ContextSelection(),
                        out_dir=out / "task")
    sub = out / "submission"
    sub.mkdir()
    with (sub / "mapping.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=REQUIRED_COLUMNS)
        writer.writeheader()
        for table, key, path, cls in [
            ("agency", "agency_id", "agency", "Agency"),
            ("agency", "agency_id", "agency-duplicate", "Agency"),
            ("routes", "route_id", "route", "Route"),
            # Wrong class is intentional: alignment must not depend on class agreement.
            ("trips", "trip_id", "trip", "Route"),
            ("calendar", "service_id", "calendar", "CalendarRule"),
        ]:
            writer.writerow({"Data Reference": f"{table}.csv {key}",
                             "Ontology Property": "gtfs:id",
                             "Entity Class": f"gtfs:{cls}",
                             "Subject Generation": "https://candidate.example/" + path + "/{" + key + "}",
                             "Datatype": "xsd:string"})
    write_manifest(sub / "submission.json", SubmissionManifest(
        task_id=task.task_id, task_sha256=task.fingerprint(), system_id="identity-control",
        mapping="mapping.csv", ontologies={"source": "benchmark", "ontology_set": "gtfs",
                                           "used": [f.path for f in task.inputs.ontologies]}))
    return evaluate_submission(root=root, dataset_manifest=manifest, task=out / "task",
                               submission=sub, out_dir=out / "run", run_id="identity-control",
                               cq_ids=[], robot=robot, reasoner="HermiT",
                               reasoner_timeout=reasoner_timeout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--robot", help="Optional ROBOT executable or JAR for CS2 control")
    parser.add_argument("--reasoner-timeout", type=int, default=600)
    args = parser.parse_args()
    report = run_control(args.root, args.out, robot=args.robot,
                         reasoner_timeout=args.reasoner_timeout)
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
