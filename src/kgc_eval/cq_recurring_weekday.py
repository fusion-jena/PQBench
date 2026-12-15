"""Q18 recurring Sunday route identities via declared composed Service joins.

Uses the generic source-side relational oracle and the generic candidate
representation graph. The unused optional route-name source join is pruned
only because no selected/filter value depends on that right-hand table.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_remaining_audit as remaining
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
SOURCE = Path("datasets/gtfs_compact/InputData")
MANIFEST = Path("datasets/gtfs_compact/source_preparation.json")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedRecurringWeekday(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise UnsupportedRecurringWeekday(message)


def question(annotations: Path = ANNOTATIONS) -> dict:
    doc = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))
    matched = [q for q in doc["questions"] if q["id"] == "Q18"]
    require(len(matched) == 1, "Expected unique recurring weekday annotation")
    q = matched[0]
    require(q["answer"]["kind"] == "rows"
            and q["answer"]["select"] == ["route"]
            and q["answer"]["distinct"] is True
            and q["answer"].get("order_by", []) == []
            and not q["parameters"] and not q.get("derivations")
            and not q["source"]["value_bindings"],
            "Unexpected recurring weekday CQ shape")
    require(len(q["source"]["joins"]) == 2
            and q["source"]["joins"][0]["kind"] == "inner"
            and q["source"]["joins"][1]["kind"] == "left",
            "Expected inner Service join and unused route-name left join")
    require(len(q["conditions"]) == 1
            and q["conditions"][0]["operator"] == "eq"
            and q["conditions"][0]["left"] == "c.sunday"
            and q["conditions"][0]["right"] == {"literal": 1},
            "Recurring weekday fragment requires source-code equality")
    return q


def essential(q: dict) -> tuple[dict, dict]:
    """Drop a provably unused presentation-only LEFT JOIN."""
    adapted = copy.deepcopy(q)
    left = adapted["source"]["joins"][1]
    require(left["left"] == "t.route_id"
            and left["right"] == "r.route_id",
            "Optional presentation join differs from source annotation")
    require(not any(role["source"] == "r" for role
                    in adapted["source"]["entity_roles"].values())
            and not any(v["source"] == "r" for v
                        in adapted["source"]["value_bindings"].values()),
            "Optional source table contributes required answer information")
    adapted["source"]["joins"] = adapted["source"]["joins"][:1]
    dropped = adapted["source"]["tables"].pop("r")
    require(dropped["file"] == "routes.csv",
            "Unexpected optional presentation source")
    return adapted, {
        "original_source_join": left,
        "reason": "unused right-hand presentation values, DISTINCT route answers",
        "preserves_left_side_results": True,
    }


def source_oracle(q: dict, root: Path) -> tuple[list[tuple], dict]:
    adapted, dropped = essential(q)
    req = provenance.requirements(adapted, {})
    gold, _, trace = provenance.source_oracle(adapted, req, root, {})
    return gold, {
        "row_count": len(gold),
        "source_join_trace": trace,
        "removed_unused_source_left_join": dropped,
        "distinct_source_route_identities": True,
        "source_interpretation": "recurring sunday=1, not a specific dated Sunday",
        "independent_of_candidate_mapping_and_rdf": True,
    }


def plan_query(q: dict, mapping: Path, prefixes: Path,
               manifest: Path) -> tuple[dict, shared.QueryIR, dict]:
    adapted, dropped = essential(q)
    plan = provenance.resolve(
        adapted, shared.mapping_rows(mapping),
        shared.rdf_prefixes(prefixes),
        provenance.load_lineage(manifest), {},
        source_manifest=manifest,
        infer_filter_bindings=True,
        allow_composed_join_witnesses=True,
    )
    proofs = plan["composed_join_proofs"]
    require(len(proofs) <= 1, "Ambiguous composed source join")
    if proofs:
        proof = proofs[0]
        require(len(proof["required_mapping_lines"]) == 2,
                "Two mapped relationship legs are required")
        join_mode = "composed"
    else:
        # The generic planner can already prove a direct Trip–Calendar
        # source join. Do not require a separate Service index for it.
        join = plan["source_joins"][0]
        pair = provenance.source_pair(*join["left"], *join["right"])
        witnesses = [edge for edge in plan["edges"] if any(
            provenance.source_pair(c["child_source"], c["child"],
                                   c["parent_source"], c["parent"]) == pair
            for c in edge["conditions"])]
        require(len(witnesses) == 1, "Expected unique direct source join witness")
        proof = {"original_source_join": join,
                 "required_mapping_lines": witnesses[0].get("mapping_lines", [witnesses[0]["mapping_line"]]),
                 "policy": "direct_source_join_witness"}
        join_mode = "direct"
    ir = provenance.build_query_ir(adapted, plan)
    for condition in plan["literal_conditions"]:
        binding = plan["values"][condition["value"]]
        if binding["datatype"] not in {"xsd:boolean", "http://www.w3.org/2001/XMLSchema#boolean"}:
            continue
        label = "filter_" + condition["value"]
        edge, = [t for t in ir.triples if t.object == shared.var(label)]
        # Weekday assignment nodes can share a class and predicate but mint
        # different IRIs per source column. Scope the test to its own carrier.
        template = plan["nodes"][binding["node"]]["template"]
        ir.regex_filters.append(shared.RegexFilter(shared.ScalarCall("str", (edge.subject,)),
                                                  shared.template_pattern(template)))
        ir.lexical_filters = [f for f in ir.lexical_filters if f.variable != label]
        ir.comparisons.append(shared.Comparison(edge.object, "=", shared.literal(
            "true", "http://www.w3.org/2001/XMLSchema#boolean")))
    count = shared.optimize_bound_type_constraints(ir)
    require(ir.select == ["route"] and ir.distinct,
            "Recurring route query must be SELECT DISTINCT source identities")
    return plan, ir, {
        "rewritten_type_constraints": count,
        "dropped_unused_left_join": dropped,
        "source_join_composition": proof,
        "source_join_mode": join_mode,
        "semantic_interpretation": "recurring_source_weekday_code",
    }


def run(*, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        prefixes: Path = PREFIXES, source_root: Path = SOURCE,
        manifest: Path = MANIFEST, graph: Path = GRAPH,
        out_dir: Path = Path("reports/cq_unified/Q18"),
        timeout: int = 90) -> dict:
    q = question(annotations)
    gold, evidence = source_oracle(q, source_root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**evidence, "answer_rows": [
            [list(x) if isinstance(x, tuple) else x for x in row]
            for row in gold
        ]}, indent=2) + "\n", encoding="utf-8")
    try:
        plan, ir, opts = plan_query(q, mapping, prefixes, manifest)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps(opts, indent=2) + "\n", encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Proven direct or composed source-join path"),
            encoding="utf-8")
        adapted, _ = essential(q)
        req = provenance.requirements(adapted, {})
        _, records, _ = provenance.source_oracle(adapted, req, source_root, {})
        role = adapted["source"]["entity_roles"]["route"]
        template = plan["nodes"][plan["roles"]["route"]]["template"]
        # The RDF Route resource is materialized from routes.csv, while the
        # source route identity is declared on trips.csv. Alignment via
        # original source keys is valid only for a single-key template.
        require(set(shared.TEMPLATE.findall(template)) ==
                set(role["identity_columns"]), "Unproven Route IRI template")
        keys = role["identity_columns"]
        lookup = shared.role_iri_lookup(
            records[role["source"]], template, keys)
        result = execute_query_ir(
            graph, ir, {"route": lookup}, timeout_seconds=timeout)
        if result["status"] != "ok":
            report = {
                "cq_id": "Q18", "status": result["status"],
                "source_count": len(gold), "reason": result["reason"],
                "execution_backend": result["backend"],
            }
        else:
            compared = shared.compare_rows(gold, result["rows"], distinct=True)
            report = {
                "cq_id": "Q18", "status": compared["status"],
                "source_count": len(gold),
                "candidate_count": len(result["rows"]),
                "missing_count": len(compared["missing"]),
                "extra_count": len(compared["extra"]),
                "missing_examples": [str(x) for x in compared["missing"][:15]],
                "extra_examples": [str(x) for x in compared["extra"][:15]],
                "execution_backend": result["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(result["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(result if result["status"] != "ok" else {
                "backend": result["backend"],
                "raw_count": result["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedRecurringWeekday, provenance.MatchingFailure,
            shared.QueryPlanError) as exc:
        report = {
            "cq_id": "Q18",
            "status": exc.kind if isinstance(exc, provenance.MatchingFailure)
                      else "unsupported",
            "source_count": len(gold), "reason": str(exc),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q18"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--graph", type=Path, default=GRAPH)
    a = p.parse_args()
    report = run(out_dir=a.out_dir, timeout=a.timeout, mapping=a.mapping,
                 graph=a.graph)
    print(json.dumps(report, indent=2))
    if report["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
