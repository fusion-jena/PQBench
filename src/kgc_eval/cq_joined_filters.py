"""Source-join-driven Q09/Q13 plans with distinct query variables per role.

Supports explicit joined object mappings, direct numeric latitude and direct
or enum-coded location types. Candidate predicates and templates come from
mapping provenance, never the reference query or the source gold answers.
"""
from __future__ import annotations

import csv
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as prov, cq_shared as shared
from kgc_eval.cq_remaining_audit import _answers
from kgc_eval.cq_sparql_executor import execute_query_ir

XSD = "http://www.w3.org/2001/XMLSchema#"


def require(ok, message, kind="unsupported"):
    prov.require(ok, message, kind)


def unique(options, description):
    require(len(options) == 1, f"{description}: expected one witness, got {len(options)}",
            "ambiguous" if len(options) > 1 else "unsupported")
    return options[0]


def resolve(q, rows, prefixes, lineage, parameters):
    source = q["source"]
    tables = source["tables"]
    graph = prov.catalog(rows, prefixes, lineage)
    nodes = graph["nodes"]
    cid = q["id"]
    require(cid in {"Q09", "Q13"} and q["answer"]["kind"] == "rows"
            and q["answer"]["distinct"] and not q.get("derivations"),
            "Unsupported joined-filter annotation")
    require(len(source["joins"]) == 1 and source["joins"][0]["kind"] == "inner",
            "Expected exactly one inner source join")
    join = source["joins"][0]
    left_alias, left_col = join["left"].split(".", 1)
    right_alias, right_col = join["right"].split(".", 1)
    lf, rf = tables[left_alias]["file"], tables[right_alias]["file"]
    role_specs = source["entity_roles"]
    selected = q["answer"]["select"]
    require(selected == (["trip", "shape"] if cid == "Q09" else ["access", "station"]),
            "Unexpected answer roles")
    require(role_specs[selected[0]]["source"] == left_alias
            and role_specs[selected[1]]["source"] == right_alias,
            "Join direction differs from projected roles")

    def eligible_node(n, role):
        spec = role_specs[role]
        return (n["source"] == tables[spec["source"]]["file"]
                and set(n["template_columns"]) == set(spec["identity_columns"]))

    def object_edges(a, b, first, second):
        result = []
        for edge in graph["edges"]:
            if edge["from"] != a or edge["to"] != b:
                continue
            if prov.matching_join_condition(edge["conditions"], first, second):
                result.append(edge)
        return result

    def direct(node, file, column):
        return [r for r in nodes[node]["direct_rows"]
                if shared.data_reference(r) == (file, column)
                and r["Ontology Property"].strip()]

    def identity(node, role):
        spec = role_specs[role]
        keys = spec["identity_columns"]
        # Require a direct key mapping (including declared distinct-key lineage).
        return any((ref := shared.data_reference(row)) is not None
                   and ref[1] in keys
                   and (ref[0] == nodes[node]["source"] or
                        (lineage.get(ref[0], {}).get("operation") == "distinct_sorted"
                         and lineage[ref[0]]["column"] == ref[1]
                         and prov.original(ref[0], lineage) == nodes[node]["source"]))
                   and not row["Function Name"].strip()
                   for row in nodes[node]["direct_rows"])

    def filter_row(node, file, column, value):
        row = unique(direct(node, file, column), f"filter {file}.{column}")
        pred = shared.rdf_iri(row["Ontology Property"], prefixes)
        if row["Function Name"].strip() == "kgc:enumIRI":
            codes = json.loads(row["Function Output"])
            require(isinstance(codes, dict) and len(codes) == len(set(codes.values()))
                    and value in codes, "Invalid or ambiguous enum codebook")
            return {"predicate": pred, "kind": "iri", "value": codes[value], "line": row["_line"]}
        require(not any(row.get(k, "").strip() for k in
                        ("Function Name", "Function Output", "Related Entity Class", "Language Annotations"))
                and row.get("Object Term Type", "").strip() in {"", "rr:Literal"},
                "Location type must use a direct literal or explicit enumIRI")
        return {"predicate": pred, "kind": "lexical", "value": value, "line": row["_line"]}

    options = []
    for a, na in nodes.items():
        if not eligible_node(na, selected[0]) or not identity(a, selected[0]):
            continue
        for b, nb in nodes.items():
            if not eligible_node(nb, selected[1]) or not identity(b, selected[1]):
                continue
            edges = object_edges(a, b, (lf, left_col), (rf, right_col))
            for predicate in sorted({e["predicate"] for e in edges}):
                matching = [e for e in edges if e["predicate"] == predicate]
                options.append((a, b, predicate, matching))
    a, b, predicate, matching = unique(options, "required source-join object relationship")
    plan = {"cq_id": cid, "roles": {r: {"node": n, "source": nodes[n]["source"],
                "template": nodes[n]["template"], "keys": role_specs[r]["identity_columns"]}
                for r, n in zip(selected, (a,b))},
            "join": {"predicate": predicate, "witnesses": matching}, "filters": []}
    if cid == "Q13":
        require(not parameters and len(q["conditions"]) == 2 and lf == rf,
                "Expected same-source two-role equality filters")
        for role, alias, node in zip(selected, (left_alias, right_alias), (a,b)):
            clause = unique([c for c in q["conditions"] if c["left"].split(".",1)[0] == alias],
                            "role filter")
            require(clause["operator"] == "eq" and "literal" in clause["right"],
                    "Expected role-local source-code equality")
            column = clause["left"].split(".",1)[1]
            plan["filters"].append({"role": role, **filter_row(node, lf, column,
                                                               str(clause["right"]["literal"]))})
    else:
        require(len(q["conditions"]) == 1 and set(parameters) == set(q["parameters"]),
                "Expected one numeric point condition")
        clause = q["conditions"][0]
        alias, col = clause["left"].split(".",1)
        require(clause["operator"] == "gt" and alias == right_alias
                and "parameter" in clause["right"], "Expected greater-than point filter")
        threshold = Decimal(str(parameters[clause["right"]["parameter"]]))
        require(threshold.is_finite(), "Nonfinite threshold")
        point_options = []
        for n, node in nodes.items():
            if n == b or not eligible_node(node, "point"):
                continue
            # The source equality does not impose RDF predicate direction.
            # Accept either explicitly mapped direction; never infer an
            # inverse property or add an edge to the candidate graph.
            directions = [
                (edge, "shape_to_point")
                for edge in object_edges(b, n, (rf, right_col), (rf, right_col))
            ] + [
                (edge, "point_to_shape")
                for edge in object_edges(n, b, (rf, right_col), (rf, right_col))
            ]
            for edge, direction in directions:
                for row in direct(n, rf, col):
                    if any(row.get(k, "").strip() for k in
                           ("Function Name", "Function Output", "Related Entity Class", "Language Annotations")):
                        continue
                    if row.get("Object Term Type", "").strip() not in {"", "rr:Literal"}:
                        continue
                    dt = shared.rdf_iri(row["Datatype"], prefixes) if row.get("Datatype") else ""
                    if dt not in {XSD + x for x in ("decimal", "double", "float", "integer")}:
                        continue
                    point_options.append((edge, row, direction))
        edge, row, direction = unique(point_options, "shape-point and numeric latitude witness")
        plan["point"] = {"edge": edge, "direction": direction, "predicate": shared.rdf_iri(row["Ontology Property"], prefixes),
                         "line": row["_line"], "datatype": shared.rdf_iri(row["Datatype"], prefixes),
                         "threshold": str(threshold)}
        # Distinguish RDF roles even when multiple mapping rows reuse one
        # predicate. The selected edge and attribute witnesses provide
        # explicit asserted types; no ontology-name inference is needed.
        trip_shape_types = {(w["subject_class"], w["target_class"]) for w in matching}
        trip_type, shape_type = unique(sorted(trip_shape_types), "trip-shape witness types")
        edge_shape_type = edge["subject_class"] if direction == "shape_to_point" else edge["target_class"]
        edge_point_type = edge["target_class"] if direction == "shape_to_point" else edge["subject_class"]
        plan["required_types"] = {
            "trip": [trip_type],
            "shape": sorted({shape_type, edge_shape_type}),
            "point": sorted({edge_point_type, shared.rdf_iri(row["Entity Class"], prefixes)}),
        }
    return plan


def query_ir(plan):
    roles = list(plan["roles"])
    a, b = map(shared.var, roles)
    ir = shared.QueryIR(select=roles, distinct=True, triples=[
        shared.Triple(a, shared.iri(plan["join"]["predicate"]), b,
                      mapping_line=plan["join"]["witnesses"][0]["mapping_line"])])
    for i, f in enumerate(plan["filters"]):
        obj = shared.iri(f["value"]) if f["kind"] == "iri" else shared.var(f"filter_{i}")
        ir.triples.append(shared.Triple(shared.var(f["role"]), shared.iri(f["predicate"]),
                                        obj, mapping_line=f["line"]))
        if f["kind"] == "lexical":
            ir.lexical_filters.append(shared.LexicalEquality(obj.value, f["value"]))
    if "point" in plan:
        p = plan["point"]
        point = shared.var("point")
        direction = p.get("direction", "shape_to_point")
        require(direction in {"shape_to_point", "point_to_shape"}, "Unsupported point edge direction")
        subject, object_ = (b, point) if direction == "shape_to_point" else (point, b)
        ir.triples.extend([
            shared.Triple(subject, shared.iri(p["edge"]["predicate"]), object_,
                          mapping_line=p["edge"]["mapping_line"]),
            shared.Triple(shared.var("point"), shared.iri(p["predicate"]), shared.var("latitude"),
                          mapping_line=p["line"])])
        ir.comparisons.append(shared.literal_guard("latitude", p["datatype"]))
        ir.comparisons.append(shared.Comparison(shared.var("latitude"), ">",
                             shared.literal(p["threshold"], XSD + "decimal")))
    for role, classes in plan.get("required_types", {}).items():
        for cls in classes:
            ir.triples.append(shared.Triple(shared.var(role), shared.rdf_type(), shared.iri(cls)))
    return ir


def run(*, cq_id, annotations, mapping, prefixes, source_root, graph, parameters,
        out_dir, timeout=180, manifest=None):
    q = unique([q for q in yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))["questions"]
                if q["id"] == cq_id], "CQ annotation")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def dump(name, value):
        (out_dir / name).write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8")

    gold, evidence = _answers(q, source_root, parameters)
    dump("01_source_oracle.json", {**evidence, "answer_rows": gold})
    report = {"cq_id": cq_id, "source_count": len(gold)}
    try:
        plan = resolve(q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefixes),
                       prov.load_lineage(manifest), parameters)
        ir = query_ir(plan)
        dump("02_provenance_plan.json", plan)
        dump("02b_query_ir.json", shared.to_report(ir))
        (out_dir / "03_generated_query.rq").write_text(shared.render_query(ir), encoding="utf-8")
        lookups = {}
        for role, spec in plan["roles"].items():
            with (Path(source_root) / spec["source"]).open(encoding="utf-8-sig", newline="") as stream:
                records = list(csv.DictReader(stream))
            lookups[role] = shared.role_iri_lookup(records, spec["template"], spec["keys"])
        result = execute_query_ir(graph, ir, lookups, timeout_seconds=timeout)
        if result["status"] != "ok":
            report.update(status=result["status"], reason=result["reason"])
            dump("07_execution_diagnostics.json", result)
        else:
            comp = shared.compare_rows(gold, result["rows"], distinct=True)
            report.update(status=comp["status"], candidate_count=len(result["rows"]),
                          missing_count=len(comp["missing"]), extra_count=len(comp["extra"]),
                          execution_backend=result["backend"])
            dump("04_candidate_answers.json", result["details"])
    except (prov.MatchingFailure, shared.QueryPlanError, ValueError, KeyError, InvalidOperation) as exc:
        report.update(status=getattr(exc, "kind", "unsupported"), reason=str(exc))
    dump("06_comparison.json", report)
    return report
