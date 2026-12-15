"""Generic provenance-graph Q08 execution with prepared source-identity alignment.

Q08 is an integration target, not a hardcoded GTFS SPARQL template. Source
requirements, candidate paths and IR are resolved by cq_provenance; this
module supplies an independent source oracle and source-to-prepared identity
lookup whenever a projected role is backed by documented normalization.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_prepared_identity as prepared_identity
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
SOURCE = Path("datasets/gtfs_compact/InputData")
PREPARED = Path("datasets/gtfs_compact/sources")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")
MANIFEST = Path("datasets/gtfs_compact/source_preparation.json")


def get_annotation(path: Path = ANNOTATIONS, cq_id: str = "Q08") -> dict:
    matches = [
        q for q in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
        if q["id"] == cq_id
    ]
    provenance.require(len(matches) == 1, "Expected unique source CQ annotation")
    return matches[0]


def role_lookups(
    q: dict, plan: dict, records: dict,
    original_root: Path, prepared_root: Path, manifest: Path,
) -> tuple[dict[str, dict[str, tuple[str, ...]]], dict]:
    result, evidence = {}, {}
    for role in q["answer"]["select"]:
        if role not in q["source"]["entity_roles"]:
            continue
        spec = q["source"]["entity_roles"][role]
        file = q["source"]["tables"][spec["source"]]["file"]
        template = plan["nodes"][plan["roles"][role]]["template"]
        if role in plan["prepared_identity_roles"]:
            proof = plan["prepared_identity_roles"][role]
            result[role], evidence[role] = (
                prepared_identity.original_to_prepared_identity_lookup(
                    Path(original_root) / file,
                    Path(prepared_root) / proof["output_file"],
                    template=template,
                    identity_columns=spec["identity_columns"],
                    manifest=manifest,
                )
            )
        elif role in plan.get("template_identity_roles", {}):
            result[role], suppressed = shared.verified_template_identity_lookup(
                records[spec["source"]], template, spec["identity_columns"])
            evidence[role] = {"status": "verified_exact_key_template",
                              "suppressed_blank_template_rows": suppressed,
                              **plan["template_identity_roles"][role]}
        elif role in plan.get("superkey_identity_roles", {}):
            result[role], suppressed = shared.superkey_iri_lookup(
                records[spec["source"]], template, spec["identity_columns"])
            evidence[role] = {
                "status": "verified_candidate_superkey",
                "aligned_iri_count": len(result[role]),
                "suppressed_blank_template_rows": suppressed,
                **plan["superkey_identity_roles"][role],
            }
        elif role in plan.get("alternative_key_identity_roles", {}):
            result[role], suppressed = shared.alternative_key_iri_lookup(
                records[spec["source"]], template, spec["identity_columns"])
            evidence[role] = {
                "status": "verified_candidate_alternative_key",
                **plan["alternative_key_identity_roles"][role],
                "aligned_iri_count": len(result[role]),
                "suppressed_blank_template_rows": suppressed,
            }
        else:
            result[role] = shared.role_iri_lookup(
                records[spec["source"]], template,
                spec["identity_columns"],
            )
            evidence[role] = {
                "status": "direct_source_identity",
                "aligned_iri_count": len(result[role]),
                "template_variables": sorted(set(
                    shared.TEMPLATE.findall(template))),
            }
    return result, evidence


def run(
    *, cq_id: str = "Q08", annotations: Path = ANNOTATIONS,
    mapping: Path = MAPPING, source_root: Path = SOURCE,
    prepared_root: Path = PREPARED, prefixes: Path = PREFIXES,
    manifest: Path = MANIFEST, graph: Path = GRAPH,
    out_dir: Path = Path("reports/cq_unified/Q08"), timeout: int = 90,
) -> dict:
    q = get_annotation(annotations, cq_id)
    req = provenance.requirements(q, {})
    provenance.require(q["answer"]["kind"] == "rows",
                       "Only row queries supported")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Gold must be generated independently of candidate mappings, RDF and
    # prepared source files. No mapped IRI is used to compute the gold rows.
    gold, records, trace = provenance.source_oracle(q, req, source_root, {})
    (out_dir / "01_source_answers.json").write_text(
        json.dumps([[list(v) if isinstance(v, tuple) else str(v)
                     for v in row] for row in gold], indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "01b_source_join_trace.json").write_text(
        json.dumps(trace, indent=2) + "\n", encoding="utf-8",
    )

    try:
        mapping_rows = shared.mapping_rows(mapping)
        plan = provenance.resolve(
            q, mapping_rows, shared.rdf_prefixes(prefixes),
            provenance.load_lineage(manifest), {},
            source_manifest=manifest, source_records=records,
        )
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8",
        )
        ir = provenance.build_query_ir(q, plan)
        optimized_type_constraints = shared.optimize_bound_type_constraints(ir)
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps({
                "strategy": "guard_bound_type_constraints_with_EXISTS",
                "rewritten_rdf_type_patterns": optimized_type_constraints,
                "preserves_multiset_semantics": True,
                "isolated_type_patterns_preserved": True,
            }, indent=2) + "\n", encoding="utf-8",
        )
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Source-provenance minimum connected RDF graph"),
            encoding="utf-8",
        )
        lookup, alignment = role_lookups(
            q, plan, records, source_root, prepared_root, manifest,
        )
        (out_dir / "03b_identity_alignment.json").write_text(
            json.dumps(alignment, indent=2) + "\n", encoding="utf-8",
        )
        execution = execute_query_ir(
            graph, ir, lookup, timeout_seconds=timeout,
        )
        if execution["status"] != "ok":
            summary = {
                "cq_id": cq_id, "status": execution["status"],
                "reason": execution["reason"],
                "source_count": len(gold),
                "backend": execution["backend"],
            }
        else:
            comparison = shared.compare_rows(
                gold, execution["rows"], distinct=ir.distinct)
            summary = {
                "cq_id": cq_id, "status": comparison["status"],
                "source_count": len(gold),
                "candidate_count": len(execution["rows"]),
                "missing_count": len(comparison["missing"]),
                "extra_count": len(comparison["extra"]),
                "comparison_policy": comparison["comparison_policy"],
                "missing_examples": [
                    [str(item) for item in row]
                    for row in comparison["missing"][:20]
                ],
                "extra_examples": [
                    [str(item) for item in row]
                    for row in comparison["extra"][:20]
                ],
                "backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok" else {
                "backend": execution["backend"],
                "raw_count": execution["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8",
        )
    except (provenance.MatchingFailure, shared.QueryPlanError,
            prepared_identity.PreparationIdentityError) as exc:
        summary = {
            "cq_id": cq_id,
            "status": exc.kind if isinstance(exc, provenance.MatchingFailure)
                      else "unsupported",
            "reason": str(exc),
            **({"error_stage": "identity_alignment"}
               if isinstance(exc, prepared_identity.PreparationIdentityError) else {}),
            "source_count": len(gold),
            "note": "Provenance/identity mismatch is not a zero-answer KG",
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8",
    )
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cq-id", default="Q08")
    p.add_argument("--annotations", type=Path, default=ANNOTATIONS)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--source-root", type=Path, default=SOURCE)
    p.add_argument("--prepared-root", type=Path, default=PREPARED)
    p.add_argument("--prefixes", type=Path, default=PREFIXES)
    p.add_argument("--manifest", type=Path, default=MANIFEST)
    p.add_argument("--graph", type=Path, default=GRAPH)
    p.add_argument("--out-dir", type=Path, default=Path("reports/cq_unified/Q08"))
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args()
    report = run(cq_id=args.cq_id, annotations=args.annotations,
                 mapping=args.mapping, source_root=args.source_root,
                 prepared_root=args.prepared_root, prefixes=args.prefixes,
                 manifest=args.manifest, graph=args.graph,
                 out_dir=args.out_dir, timeout=args.timeout)
    print(json.dumps(report, indent=2))
    if report["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
