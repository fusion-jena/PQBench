"""Q07 multi-source CQ reconstruction from CQ YAML and executable BLINKG mappings.

Supported fragment: one parameterized route-to-trip association, an inner-join
chain through one event/association resource to a stop, and one direct or
kgc:enumIRI-coded stop property filter. Mapping and preparation provenance,
rather than ontology vocabulary labels, select the RDF graph pattern.

No reference SPARQL is used. Unsupported is not evidence of information loss.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
from urllib.parse import urlparse

from rdflib import Graph, Literal, URIRef
import yaml

from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import parse_source_join_conditions
from kgc_eval.cq_source_matcher import match_cq_source_to_blinkg
from kgc_eval import cq_shared as shared


class UnsupportedQ7(ValueError):
    """This mapping cannot be deterministically composed in the supported fragment."""


PREFIX = re.compile(r"@prefix\s+([A-Za-z][\w.-]*):\s*<([^>]+)>\s*\.")
TEMPLATE = re.compile(r"\{([^{}]+)\}")


def require(condition, message):
    if not condition:
        raise UnsupportedQ7(message)


def csv_rows(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames is not None, f"No CSV header: {path}")
        return list(reader)


def load_mapping(path):
    return shared.mapping_rows(path)

def read_prefixes(path):
    return shared.rdf_prefixes(path)

def term(value, prefixes):
    return expand_curie(value, prefixes, field_name="candidate mapping term")


def absolute_iri(value):
    uri = str(value)
    parsed = urlparse(uri)
    require(bool(parsed.scheme) and (bool(parsed.netloc) or parsed.scheme == "urn")
            and not any(c in uri for c in '<>"{}|^\\\n\r\t '),
            f"Invalid or unsafe candidate IRI: {uri!r}")
    return "<" + uri + ">"


def source_ref(row):
    return shared.data_reference(row)

def variables(template):
    return set(TEMPLATE.findall(template))


def template_iri(template, values):
    require(variables(template) <= set(values), f"Missing template values: {template}")
    result = TEMPLATE.sub(lambda match: str(values[match.group(1)]), template)
    require(not any(c in result for c in '<>"{}|^\\\n\r\t '), "Template requires unsupported IRI escaping")
    absolute_iri(result)
    return result


def prepared_sources(manifest_path):
    raw = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    aliases = {}
    for operation in raw.get("operations", []):
        if operation.get("operation") != "filter_equals":
            continue
        original = Path(operation["input"]).name
        derived = Path(operation["output"]).name
        require(derived not in aliases, f"Ambiguous source preparation for {derived}")
        aliases[derived] = {"original": original,
                            "filter_column": operation["column"],
                            "filter_value": str(operation["value"])}
    return aliases


def mapping_file(source, prepared):
    return prepared.get(source, {}).get("original", source)


def join_pairs(join_text, prepared):
    conditions = parse_source_join_conditions(join_text)
    require(bool(conditions), "Mapping relationship has no explicit source join")
    return [frozenset(((mapping_file(c["child_source"], prepared), c["child"]),
                       (mapping_file(c["parent_source"], prepared), c["parent"])))
            for c in conditions]


def unique(rows, label, identity=None):
    grouped = {}
    for row in rows:
        key = identity(row) if identity else tuple((k, v) for k, v in sorted(row.items()) if k != "_line")
        grouped.setdefault(key, row)
    require(len(grouped) == 1, f"{label}: expected one unambiguous mapping, found {len(grouped)}")
    return next(iter(grouped.values()))


def referenced_role(q, source_alias, column):
    return [name for name, role in q["source"]["entity_roles"].items()
            if role["source"] == source_alias and column in role["identity_columns"]]


def contract(q):
    source = q["source"]
    tables = source["tables"]
    require(len(tables) == 3 and len(source["joins"]) == 2,
            "Q07 fragment requires three source tables and two equality joins")
    require(q["answer"]["kind"] == "rows" and q["answer"].get("distinct") is True
            and len(q["answer"]["select"]) == 1, "Q07 fragment requires one DISTINCT identity")
    selected = q["answer"]["select"][0]
    require(selected in source["entity_roles"], "SELECT must return an identity role")
    require(not q.get("derivations") and not q["answer"].get("aggregate"),
            "Derivations and aggregations are unsupported")
    param = [condition for condition in q["conditions"]
             if isinstance(condition.get("right"), dict) and "parameter" in condition["right"]]
    literal = [condition for condition in q["conditions"]
               if isinstance(condition.get("right"), dict) and "literal" in condition["right"]]
    require(len(param) == 1 and len(literal) == 1 and
            len(q["conditions"]) == 2 and all(c["operator"] == "eq" for c in q["conditions"]),
            "Q07 fragment expects one parameter equality and one literal equality")
    pa, pc = param[0]["left"].split(".", 1)
    fa, fc = literal[0]["left"].split(".", 1)
    output_alias = source["entity_roles"][selected]["source"]
    require(fa == output_alias, "Literal condition must apply to output role's source table")
    require(pa != output_alias and pa in tables and fa in tables, "Invalid route/stop aliases")
    adjacency = {key: [] for key in tables}
    source_joins = {}
    for condition in source["joins"]:
        a, col_a = condition["left"].split(".", 1)
        b, col_b = condition["right"].split(".", 1)
        require(condition["kind"] == "inner" and a != b and a in tables and b in tables,
                "Only inner equality joins between two source tables supported")
        pair = frozenset(((tables[a]["file"], col_a), (tables[b]["file"], col_b)))
        require(len(pair) == 2, "Degenerate source join")
        adjacency[a].append(b)
        adjacency[b].append(a)
        source_joins[frozenset((a, b))] = pair
    require(len(adjacency[pa]) == 1 and len(adjacency[fa]) == 1, "Route and output must be chain endpoints")
    middle = adjacency[pa][0]
    require(middle in adjacency[fa] and len(adjacency[middle]) == 2,
            "Required source associations must form one three-table chain")
    require(pc in tables[pa]["columns"] and fc in tables[fa]["columns"],
            "Condition field absent from source table")
    return {"tables": tables, "parameter": param[0]["right"]["parameter"],
            "parameter_column": pc, "parameter_alias": pa,
            "literal_column": fc, "literal_value": literal[0]["right"]["literal"],
            "stop_alias": fa, "middle_alias": middle, "output_role": selected,
            "source_joins": source_joins}


def source_oracle(q, paths, parameter_value):
    """Independent source-side gold answers: joins, filters, DISTINCT identity."""
    c = contract(q)
    tables = c["tables"]
    loaded = {alias: csv_rows(paths[entry["file"]]) for alias, entry in tables.items()}
    first = c["parameter_alias"]
    joined = [{first: row} for row in loaded[first]]
    progress = [{"stage": "source_start", "alias": first, "rows": len(joined)}]
    for next_alias in (c["middle_alias"], c["stop_alias"]):
        # Match the next table to exactly one previously joined table, including
        # when the intermediate join has produced zero rows.
        existing = {first} if next_alias == c["middle_alias"] else {first, c["middle_alias"]}
        join = [item for item in q["source"]["joins"]
                if next_alias in {item["left"].split(".", 1)[0], item["right"].split(".", 1)[0]}
                and len(existing & {item["left"].split(".", 1)[0],
                                     item["right"].split(".", 1)[0]}) == 1]
        require(len(join) == 1, f"Unable to locate source join for {next_alias}")
        left_alias, left_col = join[0]["left"].split(".", 1)
        right_alias, right_col = join[0]["right"].split(".", 1)
        current_alias, current_col, other_col = (
            (left_alias, left_col, right_col) if right_alias == next_alias
            else (right_alias, right_col, left_col))
        require(current_alias in existing, "Source join is not connected")
        index = {}
        for row in loaded[next_alias]:
            index.setdefault(row[other_col], []).append(row)
        extended = []
        for partial in joined:
            for target in index.get(partial[current_alias][current_col], []):
                extended.append({**partial, next_alias: target})
        joined = extended
        progress.append({"stage": "join", "alias": next_alias, "rows": len(joined),
                         "source_condition": join[0]})
    selected = c["output_role"]
    keys = q["source"]["entity_roles"][selected]["identity_columns"]
    values = sorted({
        tuple(row[c["stop_alias"]][k] for k in keys)
        for row in joined
        if row[c["parameter_alias"]][c["parameter_column"]] == str(parameter_value)
        and row[c["stop_alias"]][c["literal_column"]] == str(c["literal_value"])
    })
    progress.append({"stage": "filtered_distinct", "count": len(values),
                     "parameter": str(parameter_value), "accessibility_code": str(c["literal_value"])})
    return values, progress, loaded


def find_direct(rows, ref, cls=None):
    found = []
    for row in rows:
        if source_ref(row) != ref or (cls is not None and row["Entity Class"] != cls):
            continue
        if (row.get("Join") or "").strip() or (row.get("Function Name") or "").strip():
            continue
        found.append(row)
    return found


def linked_mapping(rows, pair, prepared, label):
    candidates = []
    for row in rows:
        if not (row.get("Join") or "").strip() or not row["Related Entity Class"]:
            continue
        pairs = join_pairs(row["Join"], prepared)
        if len(pairs) == 1 and pairs[0] == pair:
            candidates.append(row)
    return unique(candidates, label)


def target_for_link(rows, relation, prepared, target_ref, expected_keys):
    candidate = []
    for row in rows:
        ref = source_ref(row)
        if ref is None or mapping_file(ref[0], prepared) != target_ref[0] or ref[1] != target_ref[1]:
            continue
        if (row.get("Join") or "").strip() or (row.get("Function Name") or "").strip():
            continue
        if row["Entity Class"] != relation["Related Entity Class"]:
            continue
        if variables(row["Subject Generation"]) != set(expected_keys):
            continue
        candidate.append(row)
    return unique(candidate, f"Target for mapping line {relation['_line']}")


def resolve(q, mapping, manifest_path, prefix_file, route_value):
    c = contract(q)
    prepared = prepared_sources(manifest_path)
    prefixes = read_prefixes(prefix_file)
    tables = c["tables"]
    pa, mid, sa = c["parameter_alias"], c["middle_alias"], c["stop_alias"]
    trip_pair = c["source_joins"][frozenset((pa, mid))]
    stop_pair = c["source_joins"][frozenset((mid, sa))]
    trip_rel = linked_mapping(mapping, trip_pair, prepared, "Trip-to-event join")
    stop_rel = linked_mapping(mapping, stop_pair, prepared, "Event-to-stop join")
    require((trip_rel["Entity Class"], trip_rel["Subject Generation"]) ==
            (stop_rel["Entity Class"], stop_rel["Subject Generation"]),
            "Source joins are not represented by the same RDF association-resource subject")
    event_template = trip_rel["Subject Generation"]
    event_class = trip_rel["Entity Class"]
    require(variables(event_template), "Join resource has no source-key template")

    # Choose the identity corresponding to the parameter side of the join.
    first_ref = next(x for x in trip_pair if x[0] == tables[pa]["file"])
    parent_role_candidates = referenced_role(q, pa, first_ref[1])
    require(len(parent_role_candidates) == 1, "Cannot determine trip identity role from CQ")
    parent_role = parent_role_candidates[0]
    parent_keys = q["source"]["entity_roles"][parent_role]["identity_columns"]
    trip_node = target_for_link(mapping, trip_rel, prepared, first_ref, parent_keys)
    require(variables(trip_node["Subject Generation"]) == set(parent_keys),
            "Trip template cannot represent source identity")

    stop_ref = next(x for x in stop_pair if x[0] == tables[sa]["file"])
    stop_keys = q["source"]["entity_roles"][c["output_role"]]["identity_columns"]
    require(stop_ref[1] in stop_keys, "Stop join does not link the selected identity")
    stop_node = target_for_link(mapping, stop_rel, prepared, stop_ref, stop_keys)

    stop_values = [row for row in mapping
                   if source_ref(row) == (tables[sa]["file"], c["literal_column"])]
    accessibility = unique(stop_values, "Accessibilty value representation")
    require(accessibility["Subject Generation"] == stop_node["Subject Generation"],
            "Accessibility attached to a different RDF identifier than the joined stop")
    require(not (accessibility.get("Join") or "").strip(),
            "Joined accessibility value mapping requires separate lookup reconstruction")

    route_ref = (tables[pa]["file"], c["parameter_column"])
    route_links = [row for row in mapping if source_ref(row) == route_ref
                   and (row.get("Join") or "").strip()
                   and row["Entity Class"] == trip_node["Entity Class"]
                   and row["Subject Generation"] == trip_node["Subject Generation"]]
    route_link = unique(route_links, "Route-parameter object mapping")
    route_joins = parse_source_join_conditions(route_link["Join"])
    require(len(route_joins) == 1 and route_joins[0]["child_source"] == route_ref[0]
            and route_joins[0]["child"] == route_ref[1],
            "Route mapping does not join on the parameter source field")
    route_target_ref = (route_joins[0]["parent_source"], route_joins[0]["parent"])
    route_target = target_for_link(mapping, route_link, prepared, route_target_ref, [route_ref[1]])
    route_iri = template_iri(route_target["Subject Generation"], {route_ref[1]: route_value})
    fn = (accessibility.get("Function Name") or "").strip()
    if fn == "kgc:enumIRI":
        try:
            codes = json.loads(accessibility["Function Output"])
            object_uri = codes[str(c["literal_value"])]
        except (ValueError, TypeError, KeyError) as exc:
            raise UnsupportedQ7("Cannot resolve accessibility code through enumIRI mapping") from exc
        filter_kind = "iri"
    elif not fn and not (accessibility.get("Related Entity Class") or "").strip():
        object_uri = str(c["literal_value"])
        filter_kind = "direct_literal"
    else:
        raise UnsupportedQ7(f"Unsupported accessibility object transformation: {fn or 'join/unknown'}")
    relation_trace = []
    for name, row in (("event_to_trip", trip_rel), ("event_to_stop", stop_rel),
                      ("trip_to_route", route_link)):
        relation_trace.append({"kind": name, "mapping_line": row["_line"],
                               "predicate": term(row["Ontology Property"], prefixes),
                               "source_join": row["Join"],
                               "source_field": row["Data Reference"],
                               "subject_template": row["Subject Generation"],
                               "related_class": term(row["Related Entity Class"], prefixes)})
    return {
        "status": "supported_q7_multisource_fragment",
        "source_joins": [{"source_pair": sorted(list(p)), "mapping_line": row["_line"],
                          "join": row["Join"]} for p, row in ((trip_pair, trip_rel), (stop_pair, stop_rel))],
        "source_aliases": prepared,
        "role_bindings": {
            parent_role: {"source": tables[pa]["file"], "class": term(trip_node["Entity Class"], prefixes),
                          "template": trip_node["Subject Generation"], "mapping_line": trip_node["_line"]},
            c["output_role"]: {"source": tables[sa]["file"], "class": term(stop_node["Entity Class"], prefixes),
                               "template": stop_node["Subject Generation"], "mapping_line": stop_node["_line"]}
        },
        "association_node": {"class": term(event_class, prefixes), "template": event_template},
        "relationships": relation_trace,
        "parameter": {"name": c["parameter"], "source_field": route_ref,
                      "candidate_route_iri": route_iri, "target_mapping_line": route_target["_line"]},
        "literal_filter": {"source_field": (tables[sa]["file"], c["literal_column"]),
                           "source_value": str(c["literal_value"]), "object_kind": filter_kind,
                           "object_value": object_uri,
                           "property": term(accessibility["Ontology Property"], prefixes),
                           "value_subject_class": term(accessibility["Entity Class"], prefixes),
                           "mapping_line": accessibility["_line"], "function": fn},
        "limits": ["Direct candidate edge joins only", "IRI identity under explicit preparation lineage",
                   "Only enumIRI or direct literal value transformations supported",
                   "No inference that failure of query generation implies information loss"],
    }


def build_query_ir(q, plan) -> shared.QueryIR:
    """Convert the Q7 mapping-resolution strategy to the same CQ graph IR as Q1."""
    selected = q["answer"]["select"][0]
    linked_role = next(role for role in plan["role_bindings"] if role != selected)
    trip, stop, association = shared.var(linked_role), shared.var(selected), shared.var("association_0")
    edges = {item["kind"]: item for item in plan["relationships"]}
    accessibility = plan["literal_filter"]
    ir = shared.QueryIR(select=[selected],
                        distinct=bool(q["answer"].get("distinct")),
                        order_by=[(selected, "asc")])
    ir.triples.extend((
        shared.Triple(trip, shared.rdf_type(),
                      shared.iri(plan["role_bindings"][linked_role]["class"])),
        shared.Triple(association, shared.rdf_type(),
                      shared.iri(plan["association_node"]["class"])),
        shared.Triple(stop, shared.rdf_type(),
                      shared.iri(plan["role_bindings"][selected]["class"])),
        shared.Triple(trip, shared.iri(edges["trip_to_route"]["predicate"]),
                      shared.iri(plan["parameter"]["candidate_route_iri"]),
                      mapping_line=edges["trip_to_route"]["mapping_line"]),
        shared.Triple(association, shared.iri(edges["event_to_trip"]["predicate"]),
                      trip, mapping_line=edges["event_to_trip"]["mapping_line"]),
        shared.Triple(association, shared.iri(edges["event_to_stop"]["predicate"]),
                      stop, mapping_line=edges["event_to_stop"]["mapping_line"]),
    ))
    if accessibility["value_subject_class"] != plan["role_bindings"][selected]["class"]:
        ir.triples.append(shared.Triple(
            stop, shared.rdf_type(), shared.iri(accessibility["value_subject_class"])))
    if accessibility["object_kind"] == "iri":
        ir.triples.append(shared.Triple(
            stop, shared.iri(accessibility["property"]),
            shared.iri(accessibility["object_value"]),
            mapping_line=accessibility["mapping_line"]))
    else:
        ir.triples.append(shared.Triple(
            stop, shared.iri(accessibility["property"]), shared.var("condition_value"),
            mapping_line=accessibility["mapping_line"]))
        ir.lexical_filters.append(
            shared.LexicalEquality("condition_value", accessibility["object_value"]))
    return ir


def compose(q, plan):
    return shared.render_query(
        build_query_ir(q, plan),
        comment="Generated from CQ source joins and executable BLINKG mapping provenance")

def align_answers(q, plan, source_tables, rdf_results):
    role = q["answer"]["select"][0]
    alias = q["source"]["entity_roles"][role]["source"]
    keys = q["source"]["entity_roles"][role]["identity_columns"]
    template = plan["role_bindings"][role]["template"]
    lookup = {}
    for row in source_tables[alias]:
        uri = template_iri(template, row)
        identity = tuple(row[col] for col in keys)
        require(uri not in lookup or lookup[uri] == identity,
                f"IRI template collision for output role: {uri}")
        lookup[uri] = identity
    normalized = []
    details = []
    for iri_node in rdf_results:
        require(isinstance(iri_node, URIRef), "Selected output role is not an RDF IRI")
        uri = str(iri_node)
        identity = lookup.get(uri, ("__unmatched_candidate_iri__", uri))
        normalized.append(identity)
        details.append({"candidate_iri": uri, "source_identity": identity})
    return normalized, details


def run(annotations, mapping, source_root, manifest, prefixes, graph_file, output, route_id, cq_id="Q07"):
    data = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))
    questions = [q for q in data["questions"] if q["id"] == cq_id]
    require(len(questions) == 1, "Expected one CQ annotation with this identifier")
    q = questions[0]
    c = contract(q)
    require(c["parameter"] in q["parameters"], "Undefined CQ parameter")
    paths = {entry["file"]: Path(source_root) / entry["file"] for entry in c["tables"].values()}
    gold, progress, source_data = source_oracle(q, paths, route_id)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    rows = load_mapping(mapping)
    (out / "01_mapping_evidence.json").write_text(
        json.dumps(match_cq_source_to_blinkg(q, rows), indent=2) + "\n", encoding="utf-8")
    (out / "05_source_answers.json").write_text(
        json.dumps([list(x) for x in gold], indent=2) + "\n", encoding="utf-8")
    (out / "07_source_join_diagnostics.json").write_text(
        json.dumps(progress, indent=2) + "\n", encoding="utf-8")
    try:
        plan = resolve(q, rows, manifest, prefixes, route_id)
        (out / "02_multisource_resolution.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        ir = build_query_ir(q, plan)
        (out / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n", encoding="utf-8")
        query = shared.render_query(
            ir, comment="Generated from CQ source joins and executable BLINKG mapping provenance")
        (out / "03_generated_query.rq").write_text(query, encoding="utf-8")
        role = c["output_role"]
        alias = q["source"]["entity_roles"][role]["source"]
        stop_lookup = shared.role_iri_lookup(
            source_data[alias], plan["role_bindings"][role]["template"],
            q["source"]["entity_roles"][role]["identity_columns"])
        normalized, rdf_details = shared.execute_rows(
            graph_file, query, q["answer"]["select"], {role: stop_lookup})
        candidate = [row[0] for row in normalized]
        details = [{"candidate_iri": entry["rdf_bindings"][role],
                    "source_identity": value}
                   for entry, value in zip(rdf_details, candidate)]
        (out / "04_candidate_answers.json").write_text(
            json.dumps(details, indent=2) + "\n", encoding="utf-8")
        comparison = shared.compare_rows(gold, candidate, distinct=True)
        missing, extra = comparison["missing"], comparison["extra"]
        report = {"status": "exact_match" if not missing and not extra else "mismatch",
                  "cq_id": cq_id, "parameter": {c["parameter"]: str(route_id)},
                  "source_answer_count": comparison["source_count"],
                  "candidate_answer_count": comparison["candidate_count"],
                  "missing_count": len(missing), "extra_count": len(extra),
                  "missing_examples": missing[:10], "extra_examples": extra[:10],
                  "comparison": "DISTINCT source identity, RDF IRI aligned by candidate template",
                  "note": "Answer mismatch does not prove information irrecoverability"}
    except (UnsupportedQ7, shared.QueryPlanError) as exc:
        report = {"status": "unsupported", "cq_id": cq_id, "parameter": {c["parameter"]: str(route_id)},
                  "source_answer_count": len(gold), "reason": str(exc),
                  "note": "Query-generation failure is not evidence of missing information"}
    (out / "06_comparison.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cq-id", default="Q07")
    parser.add_argument("--route-id", required=True, help="GTFS route_id in the source CSV")
    parser.add_argument("--annotations", type=Path,
                        default=Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"))
    parser.add_argument("--case", type=Path, default=Path("datasets/gtfs_compact"))
    parser.add_argument("--mapping", type=Path,
                        default=Path("datasets/gtfs_compact/reference_mapping.csv"))
    parser.add_argument("--graph", type=Path,
                        default=Path("datasets/gtfs_compact/reference_build/materialized.ttl"))
    parser.add_argument("--prefixes", type=Path,
                        default=Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl"))
    parser.add_argument("--out-dir", type=Path, default=Path("reports/cq_q7_multisource"))
    args = parser.parse_args()
    result = run(args.annotations, args.mapping, args.case / "InputData",
                 args.case / "source_preparation.json", args.prefixes,
                 args.graph, args.out_dir, args.route_id, args.cq_id)
    print(json.dumps(result, indent=2))
    print(f"Inspect stage artifacts in {args.out_dir}")
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
