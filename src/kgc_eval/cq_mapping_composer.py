"""Restricted, mapping-driven multi-node SPARQL composition for source-grounded CQs.

Supported fragment: a single source table, two identity roles with nested key sets,
direct literal mappings, joined RDF object mappings, and row answers. Missing or
ambiguous evidence is UNSUPPORTED, never evidence of information loss.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from typing import Any

from rdflib import Graph, Literal, URIRef
import yaml

from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import parse_source_join_conditions
from kgc_eval.cq_source_matcher import match_cq_source_to_blinkg
from kgc_eval import cq_shared as shared

TEMPLATE = re.compile(r"\{([^{}]+)\}")
PREFIX = re.compile(r"@prefix\s+([A-Za-z][\w.-]*):\s*<([^>]+)>\s*\.")


class UnsupportedMapping(ValueError):
    """The given candidate representation is outside this supported fragment."""


def require(ok: bool, message: str) -> None:
    if not ok:
        raise UnsupportedMapping(message)


def load_mapping(path: Path) -> list[dict[str, str]]:
    return shared.mapping_rows(path)

def load_prefixes(ontology: Path) -> dict[str, str]:
    return shared.rdf_prefixes(ontology)

def iri(term: str, prefixes: dict[str, str]) -> str:
    return expand_curie(term, prefixes, field_name="candidate BLINKG mapping")


def template_columns(value: str) -> set[str]:
    return set(TEMPLATE.findall(value))


def direct_row(row: dict[str, Any]) -> bool:
    return not any((row.get(key) or "").strip() for key in
                   ("Related Entity Class", "Join", "Function Name", "Function Output"))


def mapping_reference(row: dict[str, Any]) -> tuple[str, str] | None:
    try:
        ref = parse_data_reference((row.get("Data Reference") or "").strip())
    except ValueError:
        return None
    return (ref.source, ref.value) if ref.kind == "reference" else None


def source_contract(q: dict) -> dict:
    """Structural CQ contract; does not name Shape, ShapePoint, or GTFS predicates."""
    source = q["source"]
    require(len(source["tables"]) == 1 and not source["joins"],
            "Only one-source CQ requirements are currently supported")
    require(not any(q.get(k) for k in ("parameters", "conditions", "derivations")),
            "Parameterized or derived CQs are not yet supported")
    answer = q["answer"]
    require(answer["kind"] == "rows" and not answer.get("distinct") and
            not answer.get("optional") and not answer.get("aggregate") and
            not answer.get("group_by"), "Only complete, non-distinct row answers supported")
    roles, values = source["entity_roles"], source["value_bindings"]
    require(len(roles) == 2 and bool(values), "Expected exactly two roles and direct values")
    require(set(answer["select"]) == set(roles) | set(values),
            "Answer must project both roles and all direct values")
    alias, table = next(iter(source["tables"].items()))
    require(all(x["source"] == alias for x in list(roles.values()) + list(values.values())),
            "Only same-source roles and values are supported")
    ids = {name: set(r["identity_columns"]) for name, r in roles.items()}
    roots = [(a, b) for a in ids for b in ids if a != b and ids[a] < ids[b]]
    require(len(roots) == 1, "Required identity keys do not define one strict parent-child pair")
    parent, child = roots[0]
    cols = set(table["columns"])
    require(set.union(*ids.values()) | {v["column"] for v in values.values()} <= cols,
            "CQ source fields are missing from declared table inventory")
    return {"source_file": table["file"], "roles": roles, "values": values,
            "keys": ids, "parent": parent, "child": child}


def representation_catalog(mapping: list[dict], file: str, prefixes: dict) -> tuple[dict, list]:
    """Group direct mapping rows by source/class/subject template, not property labels."""
    nodes: dict[tuple[str, str], dict] = {}
    relations = []
    for row in mapping:
        ref = mapping_reference(row)
        if not ref or ref[0] != file:
            continue
        cls, template = (row.get("Entity Class") or "").strip(), (row.get("Subject Generation") or "").strip()
        if not cls or not template:
            continue
        key = (template, iri(cls, prefixes))
        if direct_row(row):
            node = nodes.setdefault(key, {"template": template, "class_iri": key[1],
                                          "template_columns": sorted(template_columns(template)),
                                          "direct_rows": [], "mapping_lines": []})
            node["direct_rows"].append(row)
            node["mapping_lines"].append(row["_line"])
        elif (row.get("Join") or "").strip() and (row.get("Related Entity Class") or "").strip():
            require(not (row.get("Function Name") or "").strip(),
                    "Function on relationship edge is not supported")
            conditions = parse_source_join_conditions(row["Join"], default_source=file)
            require(bool(conditions) and all(p["child_source"] == p["parent_source"] == file
                                             for p in conditions), "Only same-source relationship joins supported")
            relations.append((row, key, iri(row["Related Entity Class"], prefixes), conditions))
    return nodes, relations


def _single(options: list, name: str):
    require(len(options) == 1, f"{name}: expected one unambiguous candidate, got {len(options)}")
    return options[0]


def resolve(q: dict, mapping: list[dict], prefixes: dict) -> dict:
    contract = source_contract(q)
    file, keys = contract["source_file"], contract["keys"]
    nodes, relations = representation_catalog(mapping, file, prefixes)
    require(bool(nodes), "No direct RDF representation nodes found")
    node_ids = {key: "n" + str(i) for i, key in enumerate(sorted(nodes), 1)}
    nodes_by_id = {node_ids[key]: dict(node, node_id=node_ids[key]) for key, node in nodes.items()}

    # A role is evidenced by an explicit mapping of its distinguishing key column,
    # not merely by a template mentioning that column.
    roles = {}
    for role in contract["roles"]:
        distinguishing = keys[role] - (keys[contract["parent"]] if role == contract["child"] else set())
        options = []
        for key, node in nodes.items():
            if set(node["template_columns"]) != keys[role]:
                continue
            refs = {mapping_reference(r) for r in node["direct_rows"]}
            if all((file, col) in refs for col in distinguishing):
                options.append(node_ids[key])
        roles[role] = _single(options, f"role {role}")
    require(roles[contract["parent"]] != roles[contract["child"]],
            "Distinct source roles resolved to same candidate node")

    # Exact file/column references determine the value carrier, regardless of class or path.
    values = {}
    for name, binding in contract["values"].items():
        candidates = []
        for key, node in nodes.items():
            for row in node["direct_rows"]:
                if mapping_reference(row) == (file, binding["column"]):
                    candidates.append((node_ids[key], row))
        node_id, row = _single(candidates, f"value {name}")
        values[name] = {"node": node_id, "property_iri": iri(row["Ontology Property"], prefixes),
                        "source_column": binding["column"], "mapping_line": row["_line"]}
    by_slot = {}
    for name, v in values.items():
        by_slot.setdefault((v["node"], v["property_iri"]), []).append(name)
    require(all(len(slots) == 1 for slots in by_slot.values()),
            "Two required source values share one indistinguishable RDF subject/predicate")

    # Resolve joined object maps: target node is selected by its related class,
    # source file, and join-key compatibility. The mapping (not the ontology)
    # supplies edge direction and predicate.
    edges = []
    for row, subject_key, related_class, joins in relations:
        if subject_key not in nodes:
            continue
        targets = []
        for target_key, target in nodes.items():
            if target["class_iri"] != related_class:
                continue
            left_vars = template_columns(subject_key[0])
            right_vars = template_columns(target_key[0])
            if all(c["child"] in left_vars and c["parent"] in right_vars for c in joins):
                targets.append(node_ids[target_key])
        require(len(targets) <= 1, f"Ambiguous target for mapping line {row['_line']}")
        if targets:
            edges.append({"from": node_ids[subject_key], "to": targets[0],
                          "property_iri": iri(row["Ontology Property"], prefixes),
                          "mapping_line": row["_line"], "join_conditions": joins})

    # Find a *shortest supported path* through explicit mapping edges.
    def shortest_path(start: str, end: str) -> list[dict]:
        if start == end:
            return []
        pending = deque([(start, [])])
        visited = {start: 0}
        solutions = []
        best = None
        while pending:
            current, path = pending.popleft()
            if best is not None and len(path) >= best:
                continue
            for edge in edges:
                if edge["from"] == current:
                    next_node, reverse = edge["to"], False
                elif edge["to"] == current:
                    next_node, reverse = edge["from"], True
                else:
                    continue
                candidate = path + [{**edge, "reversed": reverse}]
                if next_node == end:
                    best = len(candidate)
                    solutions.append(candidate)
                elif len(candidate) <= 3 and visited.get(next_node, 100) >= len(candidate):
                    visited[next_node] = len(candidate)
                    pending.append((next_node, candidate))
        return _single(solutions, f"mapping path {start} -> {end}")

    parent_id, child_id = roles[contract["parent"]], roles[contract["child"]]
    role_path = shortest_path(parent_id, child_id)
    value_paths = {name: shortest_path(child_id, value["node"]) for name, value in values.items()}
    used_edges = {e["mapping_line"]: e for path in [role_path, *value_paths.values()] for e in path}
    involved_nodes = set(roles.values()) | {v["node"] for v in values.values()}
    for e in used_edges.values():
        involved_nodes |= {e["from"], e["to"]}
    return {"status": "supported_restricted_joined_representation", "cq_id": q["id"],
            "source_file": file, "role_identity_keys": {k: sorted(v) for k, v in keys.items()},
            "roles": roles, "nodes": {n: {k: v for k, v in nodes_by_id[n].items() if k != "direct_rows"}
                                  for n in sorted(involved_nodes)},
            "values": values, "role_path": role_path, "value_paths": value_paths,
            "edges": [used_edges[k] for k in sorted(used_edges)],
            "warnings": ["IRI-template coverage does not by itself prove injectivity",
                         "Ambiguous or unsupported paths are not classified as information loss"]}


def _sparql_iri(value: str) -> str:
    require(value.startswith(("http://", "https://", "urn:")) and
            not any(c in value for c in '<>"{}|^\\\r\n\t '), f"Unsafe SPARQL IRI: {value}")
    return "<" + value + ">"


def build_query_ir(q: dict, plan: dict) -> shared.QueryIR:
    """Turn the mapping strategy's resolution into generic, inspectable graph patterns."""
    source_contract(q)
    node_vars = {node_id: role for role, node_id in plan["roles"].items()}
    for node_id in plan["nodes"]:
        if node_id not in node_vars:
            node_vars[node_id] = "intermediate_" + str(
                sum(name.startswith("intermediate_") for name in node_vars.values()))
    ir = shared.QueryIR(select=list(q["answer"]["select"]),
                        distinct=bool(q["answer"].get("distinct")),
                        order_by=[(x["by"], x["direction"]) for x in q["answer"].get("order_by", [])])
    for node_id, node in sorted(plan["nodes"].items()):
        ir.triples.append(shared.Triple(shared.var(node_vars[node_id]),
                        shared.rdf_type(), shared.iri(node["class_iri"])))
    for edge in plan["edges"]:
        ir.triples.append(shared.Triple(
            shared.var(node_vars[edge["from"]]), shared.iri(edge["property_iri"]),
            shared.var(node_vars[edge["to"]]), mapping_line=edge["mapping_line"]))
    for field_name, value in plan["values"].items():
        ir.triples.append(shared.Triple(
            shared.var(node_vars[value["node"]]), shared.iri(value["property_iri"]),
            shared.var(field_name), mapping_line=value["mapping_line"]))
    return ir


def compose_sparql(q: dict, plan: dict) -> str:
    return shared.render_query(
        build_query_ir(q, plan),
        comment="Generated from CQ source requirements and candidate BLINKG provenance")

def _normal(value: Any):
    # Only answer values, never identity keys. This is an explicit provisional
    # comparison policy, NOT a datatype committed in the CQ annotation.
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)


def source_answers(q: dict, records: list[dict]) -> list[tuple]:
    roles, values = q["source"]["entity_roles"], q["source"]["value_bindings"]
    results = []
    for row in records:
        role_keys = {name: tuple(row[c] for c in role["identity_columns"]) for name, role in roles.items()}
        literals = {name: _normal(row[entry["column"]]) for name, entry in values.items()}
        results.append(tuple((role_keys | literals)[column] for column in q["answer"]["select"]))
    return results


def iri_alignment(records: list[dict], q: dict, plan: dict) -> dict:
    answer = {}
    for role, node_id in plan["roles"].items():
        template = plan["nodes"][node_id]["template"]
        keys = q["source"]["entity_roles"][role]["identity_columns"]
        lookup = {}
        for row in records:
            uri = TEMPLATE.sub(lambda match: row[match.group(1)], template)
            key = tuple(row[c] for c in keys)
            require(uri not in lookup or lookup[uri] == key, "IRI collision for role " + role)
            lookup[uri] = key
        answer[role] = lookup
    return answer


def pretty_tuple(q: dict, values: tuple) -> dict:
    roles = q["source"]["entity_roles"]
    converted = {}
    for key, val in zip(q["answer"]["select"], values):
        converted[key] = dict(zip(roles[key]["identity_columns"], val)) if key in roles else str(val)
    return converted


def evaluate(q: dict, plan: dict, query: str, source_path: Path, graph_path: Path) -> tuple[dict, list, list]:
    with Path(source_path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        require(reader.fieldnames is not None and
                set.union(*(set(x["identity_columns"]) for x in q["source"]["entity_roles"].values())) <= set(reader.fieldnames),
                "Missing identity keys in source")
        records = list(reader)
    gold = source_answers(q, records)
    align = iri_alignment(records, q, plan)
    candidate, rdf_details = shared.execute_rows(graph_path, query, q["answer"]["select"], align)
    candidate_details = [
        {"rdf_bindings": record["rdf_bindings"],
         "source_aligned": pretty_tuple(q, candidate[i])}
        for i, record in enumerate(rdf_details)
    ]
    select = q["answer"]["select"]
    ordering = [(select.index(item["by"]), item["direction"])
                for item in q["answer"].get("order_by", [])]
    comparison = shared.compare_rows(gold, candidate,
                                     distinct=bool(q["answer"].get("distinct")),
                                     order_by=ordering)
    missing, extra = comparison["missing"], comparison["extra"]
    correctly_ordered = comparison["order_correct"]
    return {"status": "exact_match" if not missing and not extra and correctly_ordered else "mismatch",
            "cq_id": q["id"], "source_row_count": len(gold), "candidate_row_count": len(candidate),
            "missing_count": len(missing), "extra_count": len(extra), "order_correct": correctly_ordered,
            "missing_examples": [pretty_tuple(q, x) for x in missing[:10]],
            "extra_examples": [pretty_tuple(q, x) for x in extra[:10]],
            "comparison_policy": "source identity strings; numeric-normalized answer literals; multiset comparison",
            "note": "Unsupported generation is not evidence of information loss; successful fixture comparison is not general completeness proof"}, candidate_details, [pretty_tuple(q, x) for x in gold]


def run(annotation: Path, mapping: Path, source: Path, ontology: Path, graph: Path, out_dir: Path,
        cq_id: str = "Q01") -> dict:
    annotations = yaml.safe_load(Path(annotation).read_text(encoding="utf-8"))
    questions = [q for q in annotations["questions"] if q["id"] == cq_id]
    require(len(questions) == 1, "CQ is missing or duplicated")
    q = questions[0]
    contract = source_contract(q)
    require(Path(source).name == contract["source_file"], "Source filename does not match CQ annotation")
    rows = load_mapping(mapping)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence = match_cq_source_to_blinkg(q, rows)
    (out_dir / "01_mapping_evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    try:
        plan = resolve(q, rows, load_prefixes(ontology))
        (out_dir / "02_representation_graph.json").write_text(json.dumps(plan, indent=2) + "\n")
        ir = build_query_ir(q, plan)
        (out_dir / "02b_query_ir.json").write_text(json.dumps(shared.to_report(ir), indent=2) + "\n")
        query = shared.render_query(ir, comment="Generated from CQ source requirements and candidate BLINKG provenance")
        (out_dir / "03_generated_query.rq").write_text(query)
        comparison, rdf_answers, source_gold = evaluate(q, plan, query, source, graph)
        (out_dir / "04_candidate_answers.json").write_text(json.dumps(rdf_answers, indent=2) + "\n")
        (out_dir / "05_source_answers.json").write_text(json.dumps(source_gold, indent=2) + "\n")
    except (UnsupportedMapping, shared.QueryPlanError) as exc:
        comparison = {"status": "unsupported", "cq_id": q["id"], "reason": str(exc),
                      "note": "No conclusion about information loss or pragmatic quality"}
    (out_dir / "06_comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    return comparison


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path,
                        default=Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"))
    parser.add_argument("--case", type=Path, default=Path("datasets/gtfs_compact"))
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--ontology", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("reports/cq_q1_generalized"))
    args = parser.parse_args()
    case = args.case
    output = run(args.annotations, args.mapping or case / "reference_mapping.csv",
                 args.source or case / "InputData/shapes.csv",
                 args.ontology or case / "Ontologies/ontology_complete.ttl",
                 args.graph or case / "reference_build/materialized.ttl", args.out_dir)
    print(json.dumps(output, indent=2))
    if output["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
