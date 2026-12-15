"""Q04 source-backed LEFT JOIN of two entity roles via candidate mapping provenance.

A source-level left join is compiled into one mandatory entity pattern and
one OPTIONAL group containing the candidate-mapped relationship and optional
entity type. Both IRI templates and the relationship predicate/direction
must be justified by source references and equality joins in BLINKG.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import yaml

from kgc_eval import cq_shared as shared
from kgc_eval import cq_provenance as provenance
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
SOURCE = Path("datasets/gtfs_compact/InputData")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedLeftJoin(ValueError):
    """The requested source relationship cannot be proven from the mapping."""


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise UnsupportedLeftJoin(msg)


def read_source(root: Path, filename: str) -> list[dict[str, str]]:
    with (Path(root) / filename).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def annotation(path: Path = ANNOTATIONS) -> dict:
    questions = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
    matches = [q for q in questions if q.get("id") == "Q04"]
    require(len(matches) == 1, "Expected one Q04 annotation")
    q = matches[0]
    require(q["answer"]["kind"] == "rows" and
            q["answer"]["distinct"] is True and
            not q["conditions"] and not q["derivations"] and
            not q["parameters"], "Unsupported left-join answer shape")
    source = q["source"]
    require(len(source["tables"]) == 2 and
            len(source["entity_roles"]) == 2 and
            len(source["joins"]) == 1, "Expected exactly two source identity roles")
    join = source["joins"][0]
    require(join["kind"] == "left", "Q04 requires an annotated left join")
    require(len(q["answer"]["select"]) == 2 and
            q["answer"]["optional"] == [q["answer"]["select"][1]],
            "Expected one required and one optional entity projection")
    require(set(q["answer"]["select"]) == set(source["entity_roles"]),
            "Projected roles must correspond to both source identities")
    primary, secondary = q["answer"]["select"]
    primary_role, secondary_role = (source["entity_roles"][primary],
                                   source["entity_roles"][secondary])
    require(len(primary_role["identity_columns"]) == 1 and
            len(secondary_role["identity_columns"]) == 1,
            "Composite source identity is not yet supported")
    primary_alias, secondary_alias = (primary_role["source"], secondary_role["source"])
    require(join["left"].split(".", 1)[0] == primary_alias and
            join["right"].split(".", 1)[0] == secondary_alias,
            "Left join must preserve the required role's source")
    return q


def source_specs(q: dict) -> tuple[dict, dict, tuple[str, str]]:
    roles, tables = q["source"]["entity_roles"], q["source"]["tables"]
    required_name, optional_name = q["answer"]["select"]
    required, optional = roles[required_name], roles[optional_name]
    join = q["source"]["joins"][0]
    left_alias, left_col = join["left"].split(".", 1)
    right_alias, right_col = join["right"].split(".", 1)
    return (
        {"role": required_name, "file": tables[required["source"]]["file"],
         "key": required["identity_columns"][0],
         "join_column": left_col},
        {"role": optional_name, "file": tables[optional["source"]]["file"],
         "key": optional["identity_columns"][0],
         "join_column": right_col},
        (left_alias, right_alias),
    )


def source_oracle(q: dict, source_root: Path) -> tuple[list[tuple], dict]:
    required, optional, _ = source_specs(q)
    parents = read_source(source_root, required["file"])
    children = read_source(source_root, optional["file"])
    parent_keys = set()
    for parent in parents:
        require(parent.get(required["key"]) and
                parent.get(required["join_column"]) is not None,
                "Missing required source identity/join column")
        parent_keys.add(parent[required["join_column"]])
    children_by_fk: dict[str, set[str]] = {}
    for child in children:
        require(child.get(optional["key"]) and
                child.get(optional["join_column"]) is not None,
                "Missing optional source identity/join column")
        children_by_fk.setdefault(child[optional["join_column"]], set()).add(
            child[optional["key"]])
    results = set()
    for parent in parents:
        related = children_by_fk.get(parent[required["join_column"]], set())
        for child in related:
            results.add(((parent[required["key"]],), (child,)))
        if not related:
            results.add(((parent[required["key"]],), None))
    gold = sorted(results, key=repr)
    return gold, {
        "required_source_file": required["file"],
        "optional_source_file": optional["file"],
        "required_input_rows": len(parents),
        "optional_input_rows": len(children),
        "distinct_result_rows": len(gold),
        "null_optional_rows": sum(row[1] is None for row in gold),
        "unmatched_optional_source_ids": sorted({
            child[optional["key"]] for child in children
            if child[optional["join_column"]] not in parent_keys
        }),
        "independent_of_candidate_mapping_and_rdf": True,
        "left_join_interpretation": "annotated source-level left join, not original GTFS-bench inner join",
    }


def mapping_plan(q: dict, mapping: Path, prefixes: Path) -> dict:
    required, optional, _ = source_specs(q)
    rows = shared.mapping_rows(mapping)
    vocab = shared.rdf_prefixes(prefixes)
    def carrier(spec):
        matches = [
            r for r in rows if
            shared.data_reference(r) == (spec["file"], spec["key"]) and
            not r["Join"].strip() and not r["Function Name"].strip() and
            r["Entity Class"].strip() and r["Subject Generation"].strip() and
            set(shared.TEMPLATE.findall(r["Subject Generation"])) == {spec["key"]}
        ]
        combinations = {(r["Entity Class"], r["Subject Generation"]) for r in matches}
        if len(combinations) > 1:
            endpoints = set()
            for row in rows:
                if not row["Join"].strip():
                    continue
                try:
                    joins = provenance.join_conditions(row["Join"], {})
                except (ValueError, provenance.MatchingFailure):
                    continue
                if len(joins) == 1 and {
                    (joins[0]["child_source"], joins[0]["child"]),
                    (joins[0]["parent_source"], joins[0]["parent"])
                } == {(r["file"], r["join_column"]) for r in (required, optional)}:
                    if shared.data_reference(row) == (spec["file"], spec["join_column"]):
                        endpoints.add((row["Entity Class"], row["Subject Generation"]))
                    else:
                        endpoints.update(c for c in combinations if c[0] == row["Related Entity Class"])
            combinations &= endpoints
        require(len(combinations) == 1,
                f"Missing or ambiguous mapping identity for {spec['role']}")
        cls, template = next(iter(combinations))
        return {"name": spec["role"], "class": shared.rdf_iri(cls, vocab),
                "class_curie": cls, "template": template,
                "source": spec["file"], "key": spec["key"]}
    parent = carrier(required)
    child = carrier(optional)
    relationships = []
    for row in rows:
        if not row["Join"].strip() or not row["Related Entity Class"].strip():
            continue
        try:
            conditions = provenance.join_conditions(row["Join"], {})
        except (ValueError, provenance.MatchingFailure):
            continue
        if len(conditions) != 1:
            continue
        join = conditions[0]
        expected = {
            (optional["file"], optional["join_column"]),
            (required["file"], required["join_column"]),
        }
        actual = {
            (join["child_source"], join["child"]),
            (join["parent_source"], join["parent"]),
        }
        if actual != expected:
            continue
        source_ref = shared.data_reference(row)
        if (source_ref == (optional["file"], optional["join_column"]) and
                join["child_source"] == optional["file"] and
                row["Entity Class"] == child["class_curie"] and
                row["Related Entity Class"] == parent["class_curie"] and
                row["Subject Generation"] == child["template"]):
            direction = "optional_to_required"
        elif (source_ref == (required["file"], required["join_column"]) and
                join["child_source"] == required["file"] and
                row["Entity Class"] == parent["class_curie"] and
                row["Related Entity Class"] == child["class_curie"] and
                row["Subject Generation"] == parent["template"]):
            direction = "required_to_optional"
        else:
            continue
        relationships.append({
            "predicate": shared.rdf_iri(row["Ontology Property"], vocab),
            "direction": direction, "mapping_line": row["_line"],
            "join": row["Join"],
        })
    require(len(relationships) == 1,
            "Missing or ambiguous source-key-backed candidate join between entity roles")
    return {
        "operator": "source_left_join_nullable_entity",
        "required": parent, "optional": child, "relation": relationships[0],
        "source_join": q["source"]["joins"][0],
        "interpretation": "source joins via source columns, not vocabulary-name matching",
    }


def query_ir(plan: dict) -> shared.QueryIR:
    required, optional = plan["required"], plan["optional"]
    relation = plan["relation"]
    if relation["direction"] == "optional_to_required":
        subject, obj = optional["name"], required["name"]
    elif relation["direction"] == "required_to_optional":
        subject, obj = required["name"], optional["name"]
    else:
        raise UnsupportedLeftJoin("Unsupported candidate edge direction")
    # Group the optional resource type with the relationship triple:
    # putting the type outside OPTIONAL would turn this into an inner join.
    return shared.QueryIR(
        select=[required["name"], optional["name"]], distinct=True,
        triples=[shared.Triple(
            shared.var(required["name"]), shared.rdf_type(),
            shared.iri(required["class"]))],
        regex_filters=[shared.RegexFilter(shared.ScalarCall("str", (shared.var(required["name"]),)),
                                          shared.template_pattern(required["template"]))],
        optional_patterns=[shared.GraphPattern(triples=(
            shared.Triple(shared.var(subject), shared.iri(relation["predicate"]),
                          shared.var(obj), mapping_line=relation["mapping_line"]),
            shared.Triple(shared.var(optional["name"]), shared.rdf_type(),
                          shared.iri(optional["class"])),
        ))],
        optional_select=[optional["name"]],
    )


def run(*, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        source_root: Path = SOURCE, prefixes: Path = PREFIXES,
        graph: Path = GRAPH, out_dir: Path = Path("reports/cq_unified/Q04"),
        timeout: int = 90) -> dict:
    question = annotation(annotations)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, oracle = source_oracle(question, source_root)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**oracle, "answer_rows": gold}, indent=2) + "\n",
        encoding="utf-8")
    try:
        plan = mapping_plan(question, mapping, prefixes)
        tree = query_ir(plan)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(tree), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(tree, comment="Q04 source-backed agency-route LEFT JOIN"),
            encoding="utf-8")
        lookups = {
            spec["name"]: shared.role_iri_lookup(
                read_source(source_root, spec["source"]),
                spec["template"], [spec["key"]])
            for spec in (plan["required"], plan["optional"])
        }
        response = execute_query_ir(
            graph, tree, lookups, timeout_seconds=timeout)
        if response["status"] != "ok":
            result = {
                "cq_id": "Q04", "status": response["status"],
                "reason": response["reason"], "source_count": len(gold),
                "execution_backend": response["backend"],
            }
        else:
            compared = shared.compare_rows(gold, response["rows"], distinct=True)
            result = {
                "cq_id": "Q04", "status": compared["status"],
                "source_count": len(gold),
                "candidate_count": len(response["rows"]),
                "source_unmatched_required_rows": oracle["null_optional_rows"],
                "missing_count": len(compared["missing"]),
                "extra_count": len(compared["extra"]),
                "missing_examples": [str(x) for x in compared["missing"][:15]],
                "extra_examples": [str(x) for x in compared["extra"][:15]],
                "execution_backend": response["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(response["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(response if response["status"] != "ok" else {
                "execution_backend": response["backend"],
                "raw_count": response["raw_count"], "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedLeftJoin, shared.QueryPlanError,
            provenance.MatchingFailure) as exc:
        result = {"cq_id": "Q04", "status": "unsupported",
                  "source_count": len(gold), "reason": str(exc)}
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--annotations", type=Path, default=ANNOTATIONS)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--source-root", type=Path, default=SOURCE)
    p.add_argument("--prefixes", type=Path, default=PREFIXES)
    p.add_argument("--graph", type=Path, default=GRAPH)
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q04"))
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args()
    report = run(annotations=args.annotations, mapping=args.mapping,
                 source_root=args.source_root, prefixes=args.prefixes,
                 graph=args.graph, out_dir=args.out_dir, timeout=args.timeout)
    print(json.dumps(report, indent=2))
    if report["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
