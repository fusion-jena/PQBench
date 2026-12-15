"""Source-grounded grouped COUNT(DISTINCT entity) over provenance paths.

This module exercises reusable provenance graph reconstruction and the shared
typed grouped aggregate QueryIR. It does not hard-code RDF predicates or
IRIs and does not use candidate RDF/mappings when calculating source gold.

The annotated optional routes.csv label join is intentionally discarded:
route_name is not projected, and an unused LEFT JOIN must not alter count
semantics. The release annotation includes zero-count routes.
"""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
SOURCE = Path("datasets/gtfs_compact/InputData")
MANIFEST = Path("datasets/gtfs_compact/source_preparation.json")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedGroupedCount(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise UnsupportedGroupedCount(message)


def question(annotations: Path = ANNOTATIONS, cq_id: str = "Q12") -> dict:
    questions = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))["questions"]
    matches = [q for q in questions if q["id"] == cq_id]
    require(len(matches) == 1, "Expected one grouped CQ annotation")
    q = matches[0]
    answer = q["answer"]
    require(answer["kind"] == "grouped" and
            len(answer["group_by"]) == 1 and
            len(answer["aggregate"]) == 1 and
            answer["aggregate"][0]["function"] == "count_distinct" and
            answer["select"] == [
                answer["group_by"][0], answer["aggregate"][0]["name"]],
            "Only grouped COUNT DISTINCT of a source-backed entity is supported")
    require(not q["parameters"] and not q.get("derivations"),
            "Grouped fragment cannot have parameters or derivations")
    require(len(q["conditions"]) == 1 and
            q["conditions"][0]["operator"] == "eq" and
            "literal" in q["conditions"][0]["right"],
            "Grouped fragment expects one source literal equality")
    return q


def essential_source_query(q: dict) -> tuple[dict, list[dict]]:
    """Remove only annotations that cannot affect selected grouped results.

    An unused source LEFT JOIN must not constrain or multiply the source bag.
    Mandatory joins are retained. A LEFT JOIN required by an aggregate or
    filter is outside this fragment and must be rejected, never dropped.
    """
    import copy
    adapted = copy.deepcopy(q)
    answer = adapted["answer"]
    grouped_role = answer["group_by"][0]
    operand_role = answer["aggregate"][0]["of"]
    if answer.get("include_zero_groups", False):
        # The group universe is ALL routes.csv entities. The qualifying
        # inner path still starts from Trip.route_id, so use that source-key
        # binding only for building the positive-match subgraph. The outer
        # group remains anchored to the original routes.csv identity.
        role = adapted["source"]["entity_roles"][grouped_role]
        require(role["source"] == "r" and
                role["identity_columns"] == ["route_id"]
                and adapted["source"]["tables"]["r"]["file"] == "routes.csv"
                and any(j["kind"] == "left"
                        and j["left"] == "t.route_id"
                        and j["right"] == "r.route_id"
                        for j in adapted["source"]["joins"]),
                "Zero-group Route baseline must originate from a declared routes.csv join")
        adapted["source"]["entity_roles"][grouped_role]["source"] = "t"
    require(grouped_role in adapted["source"]["entity_roles"] and
            operand_role in adapted["source"]["entity_roles"],
            "Aggregation requires source-backed entity roles")
    source = adapted["source"]
    selected = {grouped_role, operand_role}
    for name, role in list(source["entity_roles"].items()):
        if name not in selected:
            del source["entity_roles"][name]
    filter_columns = {
        item["left"].split(".", 1)[0] for item in adapted["conditions"]
    }
    essential = {
        source["entity_roles"][name]["source"] for name in selected
    } | filter_columns
    kept = []
    dropped = []
    for join in source["joins"]:
        left_alias = join["left"].split(".", 1)[0]
        right_alias = join["right"].split(".", 1)[0]
        if join["kind"] == "left":
            require(right_alias not in essential,
                    "Cannot discard a LEFT JOIN needed by a selected/filter value")
            dropped.append(join)
        else:
            kept.append(join)
            essential.update({left_alias, right_alias})
    source["joins"] = kept
    source["tables"] = {
        alias: table for alias, table in source["tables"].items()
        if alias in essential
    }
    source["value_bindings"] = {
        label: binding for label, binding in source["value_bindings"].items()
        if any(binding["source"] == item["left"].split(".", 1)[0]
               and binding["column"] == item["left"].split(".", 1)[1]
               for item in adapted["conditions"])
    }
    adapted["answer"] = {
        "kind": "rows", "select": [grouped_role, operand_role],
        "distinct": False,
    }
    return adapted, dropped


def _read(root: Path, file: str) -> list[dict[str, str]]:
    with (Path(root) / file).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def source_oracle(q: dict, source_root: Path) -> tuple[list[tuple], dict]:
    adapted, discarded = essential_source_query(q)
    req = provenance.requirements(adapted, {})
    source_rows, _, trace = provenance.source_oracle(adapted, req, source_root, {})
    accum: dict[tuple, set[tuple]] = {}
    for group, value in source_rows:
        accum.setdefault(group, set()).add(value)
    # Q12 includes the full route domain when requested by the annotation.
    if q["answer"].get("include_zero_groups", False):
        # The group domain is all source Routes, not only Routes participating
        # in the filtered stop graph. Never derive zero-count Route identities
        # from candidate RDF or from trips.csv alone.
        route_source = q["source"]["tables"]["r"]["file"]
        require(route_source != "", "Source Route domain not declared")
        universe = {
            (record["route_id"],) for record in _read(source_root, route_source)
        }
        require(all(key[0] for key in universe), "Blank source Route identity")
        require(set(accum) <= universe, "Matched source Route missing from declared Route domain")
        answers = sorted([
            (group, Decimal(len(accum.get(group, set()))))
            for group in universe
        ], key=repr)
    else:
        answers = sorted([
            (group, Decimal(len(values)))
            for group, values in accum.items()
        ], key=repr)
    return answers, {
        "source_answer_count": len(answers),
        "matched_source_rows": len(source_rows),
        "dropped_unused_left_joins": discarded,
        "group_count": len(answers),
        "original_source_only": True,
        "zero_member_groups_included": bool(q["answer"].get("include_zero_groups", False)),
        "zero_member_group_count": sum(row[1] == 0 for row in answers),
        "source_trace": trace,
        "groups": {
            group[0]: len(values) for group, values in accum.items()
        },
    }


def build_plan(q: dict, mapping: Path, prefixes: Path,
               manifest: Path) -> tuple[dict, shared.QueryIR, dict]:
    adapted, dropped = essential_source_query(q)
    plan = provenance.resolve(
        adapted, shared.mapping_rows(mapping), shared.rdf_prefixes(prefixes),
        provenance.load_lineage(manifest), {}, source_manifest=manifest,
    )
    ir = provenance.build_query_ir(adapted, plan)
    group = q["answer"]["group_by"][0]
    measure = q["answer"]["aggregate"][0]
    ir.select = list(q["answer"]["select"])
    ir.distinct = False
    ir.grouped_count = shared.GroupedCount(
        group_by=(group,), operand=measure["of"],
        output=measure["name"], distinct=True,
    )
    if q["answer"].get("include_zero_groups", False):
        # Start with all Route resources. All filtered Trip/StopTime/Stop
        # patterns belong inside OPTIONAL; otherwise an inner join drops
        # the zero-count groups before GROUP BY.
        route_node = plan["roles"][group]
        route_types = [
            t for t in ir.triples
            if t.predicate.kind == "rdf_type"
            and t.subject.kind == "variable"
            and t.subject.value == group
        ]
        require(bool(route_types), "Route baseline lacks mapped RDF identity class")
        for t in ir.triples:
            require(t not in route_types or t.subject.value == group,
                    "Unexpected grouping identity carrier")
        optional = [t for t in ir.triples if t not in route_types]
        require(bool(optional), "Accessible-stop OPTIONAL pattern is empty")
        # Filter type constraints inside the OPTIONAL group, not in the
        # mandatory WHERE. They may constrain an optional Stop or Trip.
        ir.triples = route_types
        filters = [shared.literal_guard(name, dtype)
                   for name, dtype in ir.datatype_filters.items()]
        filters.extend(shared.Comparison(
            shared.ScalarCall("str", (shared.var(item.variable),)),
            "=", shared.literal(item.text)) for item in ir.lexical_filters)
        ir.optional_patterns = [
            shared.GraphPattern(triples=tuple(optional), comparisons=tuple(filters))
        ]
        ir.datatype_filters.clear()
        ir.lexical_filters.clear()
        optimized = shared.optimize_optional_bound_type_constraints(ir)
    else:
        optimized = shared.optimize_bound_type_constraints(ir)
    return plan, ir, {
        "dropped_noncontributing_source_joins": dropped,
        "rewritten_type_constraints": optimized,
        "type_optimization_scope": (
            "optional_pattern_correlated_EXISTS"
            if q["answer"].get("include_zero_groups", False)
            else "mandatory_pattern_correlated_EXISTS"
        ),
        "aggregate": "COUNT(DISTINCT source_entity)",
        "zero_member_groups_included": bool(q["answer"].get("include_zero_groups", False)),
    }


def run(
    *, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
    prefixes: Path = PREFIXES, source_root: Path = SOURCE,
    manifest: Path = MANIFEST, graph: Path = GRAPH,
    out_dir: Path = Path("reports/cq_unified/Q12"),
    timeout: int = 90,
) -> dict:
    q = question(annotations)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, source = source_oracle(q, source_root)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**source, "answer_rows": [
            [list(a), str(b)] for a, b in gold
        ]}, indent=2) + "\n", encoding="utf-8")
    try:
        plan, ir, options = build_plan(q, mapping, prefixes, manifest)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps(options, indent=2) + "\n", encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Source-backed grouped count distinct"),
            encoding="utf-8")
        adapted, _ = essential_source_query(q)
        req = provenance.requirements(adapted, {})
        _, records, _ = provenance.source_oracle(adapted, req, source_root, {})
        group = q["answer"]["group_by"][0]
        role = adapted["source"]["entity_roles"][group]
        template = plan["nodes"][plan["roles"][group]]["template"]
        # Match Route IRIs against the full declared source group domain,
        # including Routes with no Trip records. The relational match plan
        # may use trips.csv for its inner optional edge witnesses, but this
        # lookup must not be restricted to routes appearing in trips.csv.
        source_role_records = (
            _read(source_root, q["source"]["tables"]["r"]["file"])
            if q["answer"].get("include_zero_groups", False)
            else records[role["source"]]
        )
        lookup = shared.role_iri_lookup(
            source_role_records, template, role["identity_columns"])
        execution = execute_query_ir(
            graph, ir, {group: lookup}, timeout_seconds=timeout)
        if execution["status"] != "ok":
            result = {
                "cq_id": q["id"], "status": execution["status"],
                "reason": execution["reason"],
                "source_count": len(gold),
                "execution_backend": execution["backend"],
            }
        else:
            comparison = shared.compare_rows(
                gold, execution["rows"], distinct=True)
            result = {
                "cq_id": q["id"], "status": comparison["status"],
                "source_count": len(gold),
                "candidate_count": len(execution["rows"]),
                "missing_count": len(comparison["missing"]),
                "extra_count": len(comparison["extra"]),
                "missing_examples": [
                    [str(val) for val in row]
                    for row in comparison["missing"][:15]
                ],
                "extra_examples": [
                    [str(val) for val in row]
                    for row in comparison["extra"][:15]
                ],
                "execution_backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok" else {
                "backend": execution["backend"],
                "raw_count": execution["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedGroupedCount, provenance.MatchingFailure,
            shared.QueryPlanError) as exc:
        result = {
            "cq_id": q["id"], "status": "unsupported",
            "reason": str(exc), "source_count": len(gold),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q12"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--graph", type=Path, default=GRAPH)
    args = p.parse_args()
    result = run(out_dir=args.out_dir, timeout=args.timeout,
                 mapping=args.mapping, graph=args.graph)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
