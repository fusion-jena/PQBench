"""Q11: source-grounded transit service availability on an ISO calendar date.

This implements the annotated gtfs_service_active_on_date operator, not an
arbitrary date-aware SPARQL rewriting algorithm. The independent source oracle
reads only original GTFS CSVs. The candidate evaluator discovers RDF terms and
paths from BLINKG mapping provenance and uses the same declared date semantics.

Regular service: inclusive calendar bounds AND query weekday enabled.
Exact-date exceptions override the regular result: 1=added, 2=removed.
Absent calendar and absent exception means inactive. Conflicting exceptions
are invalid evidence, not a reason to guess or silently select an answer.
"""
from __future__ import annotations

import argparse
from collections import deque
import csv
from datetime import date
import re
import json
from pathlib import Path
from typing import Any

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF
import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared

XSD_DATE = "http://www.w3.org/2001/XMLSchema#date"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday")


class UnsupportedQ11(ValueError):
    """The candidate mapping does not support this annotated operator."""


def require(test: bool, message: str) -> None:
    if not test:
        raise UnsupportedQ11(message)


def iso_date(value: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("query_date must be ISO YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Invalid ISO query_date") from exc
    if parsed.isoformat() != value:
        raise ValueError("query_date must be ISO YYYY-MM-DD")
    return parsed


def read_csv(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def annotation(path: Path) -> dict:
    questions = yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]
    candidates = [q for q in questions if q["id"] == "Q11"]
    require(len(candidates) == 1, "Expected one annotated Q11")
    q = candidates[0]
    require(q["answer"]["kind"] == "rows" and q["answer"]["select"] == ["trip"]
            and q["answer"].get("distinct") is True,
            "Q11 output must be distinct trip identities")
    require(q["derivations"] and len(q["derivations"]) == 1
            and q["derivations"][0]["method"] == "gtfs_service_active_on_date",
            "Q11 requires the annotated GTFS service-active operator")
    require(len(q["source"]["joins"]) == 2 and
            all(j["kind"] == "left" for j in q["source"]["joins"]),
            "Q11 requires two optional service joins")
    require(set(q["parameters"]) == {"query_date"},
            "Q11 requires only query_date")
    require(q["conditions"] == [{"operator": "eq", "left": "service_active",
                               "right": {"literal": True}}],
            "Q11 requires the declared active=true condition")
    require(q["source"]["entity_roles"]["trip"]["identity_columns"] == ["trip_id"],
            "Unsupported Q11 trip identity")
    return q


def independent_source_oracle(q: dict, source_root: Path, requested: date) -> tuple[list[tuple], dict]:
    """Compute Q11 from original CSVs, independent of candidate mapping/RDF."""
    source = q["source"]["tables"]
    records = {alias: read_csv(source_root / table["file"])
               for alias, table in source.items()}
    require({"t", "c", "e"} <= set(records),
            "Q11 source annotation does not contain required table aliases")

    calendar: dict[str, dict] = {}
    for row in records["c"]:
        key = row["service_id"]
        require(key not in calendar, f"Duplicate calendar service {key}")
        calendar[key] = row

    exceptions: dict[tuple[str, date], str] = {}
    for row in records["e"]:
        d = iso_date(row["date"])
        key = (row["service_id"], d)
        require(row["exception_type"] in {"1", "2"},
                "GTFS exception_type must be 1 or 2")
        require(key not in exceptions,
                f"Duplicate or conflicting exception for {key}")
        exceptions[key] = row["exception_type"]

    weekday = WEEKDAYS[requested.weekday()]
    decisions = {}
    evidence = {"query_date": requested.isoformat(), "weekday": weekday,
                "regular_active": [], "exception_added": [],
                "exception_removed": [], "inactive": [], "no_calendar": []}
    for service in sorted({r["service_id"] for r in records["t"]}):
        rule = calendar.get(service)
        regular = False
        if rule is not None:
            start = iso_date(rule["start_date"])
            end = iso_date(rule["end_date"])
            require(start <= end, f"Inverted calendar interval for {service}")
            require(rule[weekday] in {"0", "1"},
                    f"Invalid weekday flag for {service}")
            regular = start <= requested <= end and rule[weekday] == "1"
        exception = exceptions.get((service, requested))
        active = exception == "1" or (exception is None and regular)
        decisions[service] = active
        if rule is None:
            evidence["no_calendar"].append(service)
        if exception == "1":
            evidence["exception_added"].append(service)
        elif exception == "2":
            evidence["exception_removed"].append(service)
        elif regular:
            evidence["regular_active"].append(service)
        else:
            evidence["inactive"].append(service)

    # Role-valued answers are nested identity tuples, consistent with the
    # existing Q01/Q07 source-aligned comparison contract.
    answers = sorted({((row["trip_id"],),) for row in records["t"]
                      if decisions.get(row["service_id"], False)})
    evidence["source_trip_count"] = len(records["t"])
    evidence["source_answer_count"] = len(answers)
    evidence["active_service_ids"] = sorted(
        key for key, value in decisions.items() if value)
    return answers, evidence


def _proof_of_source_equality(
    path: list[dict], source_first: tuple[str, str],
    source_second: tuple[str, str],
) -> bool:
    """A mapping-edge chain proves equality of *source keys* transitively."""
    parent: dict[tuple[str, str], tuple[str, str]] = {}
    def root(term):
        parent.setdefault(term, term)
        while parent[term] != term:
            term = parent[term]
        return term
    def union(a, b):
        ra, rb = root(a), root(b)
        parent[rb] = ra
    for edge in path:
        for join in edge["conditions"]:
            union((join["child_source"], join["child"]),
                  (join["parent_source"], join["parent"]))
    return root(source_first) == root(source_second)


def source_key_path(
    graph: dict, start: str, end: str,
    source_first: tuple[str, str], source_second: tuple[str, str],
    *, max_depth: int = 6,
) -> list[dict]:
    """Unique shortest mapping-join path preserving a transitive source-key equality.

    A CQ join can correspond to TWO mapping edges through a prepared index
    (trips -> services -> calendar), not necessarily a direct object edge.
    The path is selected by source-column provenance and endpoint identity,
    not by expected ontology predicates or class labels.
    """
    queue = deque([(start, (), frozenset({start}))])
    candidates = []
    min_length = None
    while queue:
        node, path, visited = queue.popleft()
        if min_length is not None and len(path) >= min_length:
            continue
        if len(path) >= max_depth:
            continue
        for edge in graph["edges"]:
            if node == edge["from"]:
                target = edge["to"]
            elif node == edge["to"]:
                target = edge["from"]
            else:
                continue
            if target in visited:
                continue
            next_path = path + (edge,)
            if target == end:
                if _proof_of_source_equality(
                        list(next_path), source_first, source_second):
                    if min_length is None or len(next_path) < min_length:
                        min_length = len(next_path)
                        candidates = [next_path]
                    elif len(next_path) == min_length:
                        candidates.append(next_path)
            else:
                queue.append((target, next_path, visited | {target}))
    require(len(candidates) == 1,
            f"Source-key path {source_first} -> {source_second}: "
            f"{len(candidates)} feasible minimum paths (expected exactly one)")
    return list(candidates[0])


def _role_classes(graph: dict, node: str, key_column: str) -> str:
    candidates = {
        row["Entity Class"] for row in graph["nodes"][node]["direct_rows"]
        if shared.data_reference(row)
        and shared.data_reference(row)[1] == key_column
    }
    require(len(candidates) == 1,
            f"Identity node {node} is missing a unique class witness: {candidates}")
    return next(iter(candidates))


def _single_source_node(graph: dict, source_file: str) -> str:
    nodes = [node_id for node_id, node in graph["nodes"].items()
             if node["source"] == source_file and node["direct_rows"]]
    require(len(nodes) == 1,
            f"Source {source_file} has {len(nodes)} RDF resource representations")
    return nodes[0]


def _attribute(graph: dict, node_id: str, source_ref: tuple[str, str],
               prefixes: dict) -> dict:
    matches = [row for row in graph["nodes"][node_id]["direct_rows"]
               if shared.data_reference(row) == source_ref
               and (row.get("Ontology Property") or "").strip()]
    require(len(matches) == 1,
            f"Missing or ambiguous direct mapping for {source_ref}: {len(matches)}")
    row = matches[0]
    return {
        "property": shared.rdf_iri(row["Ontology Property"], prefixes),
        "mapping_line": row["_line"], "source_reference": list(source_ref),
        "datatype": (row.get("Datatype") or "").strip(),
        "function": ("kgc:enumIRI" if shared.is_enum_function(row["Function Name"].strip())
                     else row["Function Name"].strip()),
        "object_term_type": (row.get("Object Term Type") or "").strip(),
        "language": (row.get("Language Annotations") or "").strip(),
        "related_class": (row.get("Related Entity Class") or "").strip(),
        "function_output": (row.get("Function Output") or "").strip(),
    }


def _enum_codes(attr: dict, allowed: set[str]) -> dict[str, str]:
    if attr["function"] == "kgc:enumIRI":
        require(attr["object_term_type"] in {"", "rr:IRI"} and
                attr["language"] == "", "Transformed enum has incompatible RDF term type")
        try:
            mapping = json.loads(attr["function_output"])
        except ValueError as exc:
            raise UnsupportedQ11("Invalid mapping enumIRI codebook") from exc
        require(allowed <= mapping.keys() and
                len({mapping[k] for k in allowed}) == len(allowed),
                "Incomplete or noninjective enumIRI codebook")
        for value in (mapping[k] for k in allowed):
            shared.iri(value)
        return {key: mapping[key] for key in allowed}
    require(not attr["function"] and not attr["related_class"]
            and attr["object_term_type"] in {"", "rr:Literal"}
            and attr["datatype"].replace("http://www.w3.org/2001/XMLSchema#", "xsd:")
            in {"", "xsd:string", "xsd:integer", "xsd:boolean"}
            and (not attr["language"] or not attr["datatype"]),
            "Only direct literal or enumIRI categorical fields supported")
    if attr["datatype"] in {"xsd:boolean", "http://www.w3.org/2001/XMLSchema#boolean"}:
        require(allowed <= {"0", "1"}, "Boolean literal cannot represent this code domain")
        return {key: "true" if key == "1" else "false" for key in allowed}
    return {key: key for key in allowed}


def _date_attribute(attr: dict) -> None:
    require(not attr["function"] and not attr["related_class"]
            and attr["object_term_type"] in {"", "rr:Literal"}
            and attr["language"] == "" and attr["datatype"] in {
                "xsd:date", "http://www.w3.org/2001/XMLSchema#date",
                "xsd:string", "http://www.w3.org/2001/XMLSchema#string", ""},
            "Date attributes must be direct ISO dates without transformations")


def _attribute_source_node(graph, source_file, fields, prefixes):
    """Select the resource carrying the required direct rule attributes."""
    candidates = []
    for node_id, node in graph["nodes"].items():
        if node["source"] != source_file:
            continue
        try:
            for field in fields:
                _attribute(graph, node_id, (source_file, field), prefixes)
        except UnsupportedQ11:
            continue
        candidates.append(node_id)
    require(len(candidates) == 1,
            f"Source {source_file} has {len(candidates)} attribute-backed rule representations")
    return candidates[0]


def build_provenance_plan(q: dict, mapping: Path, prefixes: Path,
                          *, requested: date | None = None) -> dict:
    """Plan entirely from annotated source columns and candidate BLINKG mappings."""
    pfx = shared.rdf_prefixes(prefixes)
    raw = shared.mapping_rows(mapping)
    graph = provenance.catalog(raw, pfx, {})
    # Ignore unrelated unresolved mapping joins from the full candidate table;
    # each required service path is independently validated below.
    source = q["source"]
    tables = source["tables"]
    # Q11 reuses the provenance graph's generic identity-matching logic.
    # A Service resource is not mandatory: another valid RDF representation
    # can attach calendar and exception rules directly to Trip resources.
    # Detect that using mapping identity evidence, never ontology class names.
    roles = provenance.find_role_nodes({
        "tables": tables, "roles": {"trip": source["entity_roles"]["trip"]}
    }, graph)
    trip_node = roles["trip"]
    trip_source = tables[source["entity_roles"]["trip"]["source"]]["file"]
    required_days = (WEEKDAYS[requested.weekday()],) if requested else WEEKDAYS
    calendar_file = tables["c"]["file"]
    try:
        calendar_node = _attribute_source_node(graph, calendar_file,
                                               (*required_days, "start_date", "end_date"), pfx)
        weekday_nodes = dict.fromkeys(required_days, calendar_node)
    except UnsupportedQ11:
        calendar_node = _attribute_source_node(graph, calendar_file, ("start_date", "end_date"), pfx)
        weekday_nodes = {day: _attribute_source_node(graph, calendar_file, (day,), pfx)
                         for day in required_days}
    exception_node = _attribute_source_node(graph, tables["e"]["file"],
                                            ("date", "exception_type"), pfx)
    service_candidates = [
        node_id for node_id, node in graph["nodes"].items()
        if node_id != trip_node
        and node_id not in {calendar_node, exception_node}
        and node["template_columns"] == ["service_id"]
        and any(
            c["child_source"] == trip_source
            and c["child"] == "service_id"
            and c["parent_source"] == node["source"]
            and c["parent"] == "service_id"
            for edge in graph["edges"] if edge["to"] == node_id
            for c in edge["conditions"])
    ]
    require(len(service_candidates) <= 1,
            "Multiple candidate Service identity representations")
    service_node = service_candidates[0] if service_candidates else trip_node
    flattened = service_node == trip_node
    service_file = graph["nodes"][service_node]["source"]
    calendar_file = tables["c"]["file"]
    exception_file = tables["e"]["file"]
    q_joins = source["joins"]
    require(all(j["left"].split(".")[1] == "service_id"
                and j["right"].split(".")[1] == "service_id"
                for j in q_joins), "Only annotated service_id joins are supported")

    # Prefer the existing explicit paths. Only when no explicit exception
    # path exists, allow a uniquely proven object-to-lexical bridge. The
    # shared helper does not infer a missing graph edge from source rows.
    first_key = (service_file, "service_id")
    exception_key = (exception_file, "service_id")
    # A service may be minted from both original sources. A pair of
    # directly mapped service keys is sufficient only if both resource
    # representations use the same template and asserted class. The
    # exception edge must start at the exception-source representation.
    if not flattened and service_file != exception_file:
        service = graph["nodes"][service_node]
        aliases = [node_id for node_id, node in graph["nodes"].items()
                   if node_id != service_node and node["source"] == exception_file
                   and node["template"] == service["template"]
                   and node["classes"] == service["classes"]
                   and node["template_columns"] == ["service_id"]]
        bridges = provenance.literal_join_edges(
            {"joins": [{"left": first_key, "right": exception_key}]}, graph, pfx)
        graph["edges"].extend(edge for edge in bridges
                              if edge["from"] == service_node and edge["to"] in aliases)
    try:
        exception_path = source_key_path(graph, service_node, exception_node,
                                         first_key, exception_key)
    except UnsupportedQ11 as exc:
        if "0 feasible minimum paths" not in str(exc):
            raise
        mixed = provenance.mixed_source_join_witnesses(first_key, exception_key, graph, pfx)
        require(len(mixed) <= 1, "Expected one mixed exception source-key path")
        if mixed:
            legs, middle, _ = mixed[0]
            require(middle == calendar_node and legs[0]["from"] == service_node
                    and legs[-1]["to"] == exception_node,
                    "Mixed exception path does not connect the selected calendar roles")
            exception_path = list(legs)
        else:
            # A single key resource can be minted from separate original
            # sources without a redundant literal identity on each mapping.
            # Require the established Trip->Service relationship and a real
            # same-source relationship to the exception carrier.
            candidates = []
            if not flattened:
                for first in graph["edges"]:
                    if (first["from"] != trip_node or first["to"] != service_node
                            or not provenance.original_key_edge(
                                first, (trip_source, "service_id"), first_key)):
                        continue
                    for second in graph["edges"]:
                        if not provenance.original_key_edge(second, exception_key, exception_key):
                            continue
                        alias = (second["from"] if second["to"] == exception_node
                                 else second["to"] if second["from"] == exception_node else None)
                        if alias is None:
                            continue
                        bridge = provenance.shared_key_template_bridge(
                            graph, service_node, alias, "service_id", pfx, first, second)
                        if bridge is not None:
                            candidates.append([bridge, second])
            require(len(candidates) == 1, "Expected one source-key-backed shared-template exception path")
            exception_path = candidates[0]
    paths = {
        "trip_to_service": ([] if flattened else source_key_path(
            graph, trip_node, service_node,
            (trip_source, "service_id"), (service_file, "service_id"))),
        "service_to_calendar": source_key_path(
            graph, service_node, calendar_node,
            (service_file, "service_id"), (calendar_file, "service_id")),
        "service_to_exception": exception_path,
    }
    # For a parameterized date CQ only the corresponding weekday is required.
    # Missing mappings for irrelevant weekdays must not incorrectly reject a
    # graph that can answer this particular date.
    required_days = (WEEKDAYS[requested.weekday()],) if requested else WEEKDAYS
    calendar_attrs = {
        field: _attribute(graph, weekday_nodes.get(field, calendar_node), (calendar_file, field), pfx)
        for field in (*required_days, "start_date", "end_date")
    }
    day_paths = {}
    for day, node in weekday_nodes.items():
        if node != calendar_node:
            path = source_key_path(graph, calendar_node, node, (calendar_file, "service_id"),
                                   (calendar_file, "service_id"))
            require(all(provenance.original_key_edge(e, (calendar_file, "service_id"),
                                                      (calendar_file, "service_id")) for e in path),
                    "Weekday assignment needs an explicit same-service join")
            day_paths[day] = {"edges": path, "template": graph["nodes"][node]["template"],
                              "class": shared.rdf_iri(_role_classes(graph, node, day), pfx)}
    exception_attrs = {
        field: _attribute(graph, exception_node, (exception_file, field), pfx)
        for field in ("date", "exception_type")
    }
    for field in ("start_date", "end_date"):
        _date_attribute(calendar_attrs[field])
    _date_attribute(exception_attrs["date"])
    codebooks = {
        field: _enum_codes(calendar_attrs[field], {"0", "1"})
        for field in required_days
    }
    for day in required_days:
        attr = calendar_attrs[day]
        if attr["function"] != "kgc:enumIRI":
            continue
        node = weekday_nodes.get(day, calendar_node)
        for row in graph["nodes"][node]["direct_rows"]:
            ref = shared.data_reference(row)
            if (not ref or ref == (calendar_file, day) or not row["Ontology Property"]
                    or shared.rdf_iri(row["Ontology Property"], pfx) != attr["property"]
                    or not shared.is_enum_function(row["Function Name"].strip())):
                continue
            other = _attribute(graph, node, ref, pfx)
            try:
                outputs = set(json.loads(other["function_output"]).values())
            except (ValueError, AttributeError, TypeError) as exc:
                raise UnsupportedQ11("Invalid overlapping calendar codebook") from exc
            require(codebooks[day]["1"] not in outputs,
                    "Weekday presence has no unique RDF code on this resource")
            if codebooks[day]["0"] in outputs:
                attr["shared_negative_code"] = True
    codebooks["exception_type"] = _enum_codes(
        exception_attrs["exception_type"], {"1", "2"})
    nodes = {}
    for key, node_id, key_col in (
            ("trip", trip_node, "trip_id"),
            ("service", service_node, "service_id"),
            ("calendar", calendar_node, "start_date"),
            ("exception", exception_node, "date")):
        resource = graph["nodes"][node_id]
        nodes[key] = {
            "node": node_id, "source": resource["source"],
            "template": resource["template"],
            "class": shared.rdf_iri(
                _role_classes(graph, node_id,
                              "trip_id" if flattened and key == "service"
                              else key_col), pfx),
        }
    return {
        "cq_id": "Q11", "operator": q["derivations"][0]["method"],
        "nodes": nodes,
        "paths": paths,
        "service_representation": (
            "flattened_trip_rule_links" if flattened
            else "separate_service_resource"),
        "weekday_paths": day_paths,
        "calendar_attributes": calendar_attrs,
        "exception_attributes": exception_attrs,
        "codebooks": codebooks,
        "source_join_requirements": q_joins,
        "unresolved_other_mapping_edges": graph["unresolved_edges"],
        "mixed_exception_path": any(edge.get("kind") == "literal_equality" for edge in exception_path),
        "mapping_line_evidence": sorted({
            line for path in paths.values() for edge in path
            for line in edge.get("mapping_lines", [edge["mapping_line"]])
        } | {v["mapping_line"] for v in (
            list(calendar_attrs.values()) + list(exception_attrs.values()))}),
        "limits": [
            "Only the explicitly annotated GTFS service-active-on-date semantics",
            "Dates must be untransformed ISO calendar literals",
            "Every source-key path must have a unique minimum-length provenance proof",
            "Calendar and exception rule branches are independently optional",
        ],
    }


def _linked(graph: Graph, start: URIRef, path: list[dict],
            first_node: str, target_type: str) -> set[URIRef]:
    """Traverse candidate RDF paths with direction from the mapping provenance."""
    nodes = {start}
    at = first_node
    for edge in path:
        direction = edge["from"] == at
        if not direction and edge["to"] != at:
            raise UnsupportedQ11("Noncontiguous mapping provenance path")
        updated = set()
        mixed = any(leg.get("kind") == "literal_equality" for leg in path)
        for item in nodes:
            if mixed:
                from_class = URIRef(edge["subject_class"] if direction else edge["target_class"])
                if (item, RDF.type, from_class) not in graph:
                    continue
            if edge.get("kind") == "cross_source_template_coreference":
                candidates = (item,)
            elif edge.get("kind") == "literal_equality":
                first_pred = URIRef(edge["from_predicate"] if direction else edge["to_predicate"])
                next_pred = URIRef(edge["to_predicate"] if direction else edge["from_predicate"])
                candidates = (target for value in graph.objects(item, first_pred)
                              for target in graph.subjects(next_pred, value))
            else:
                pred = URIRef(edge["predicate"])
                candidates = (graph.objects(item, pred) if direction
                              else graph.subjects(pred, item))
            for target in candidates:
                if isinstance(target, URIRef):
                    if mixed:
                        to_class = URIRef(edge["target_class"] if direction else edge["subject_class"])
                        if (target, RDF.type, to_class) not in graph:
                            continue
                    updated.add(target)
        nodes = updated
        at = edge["to"] if direction else edge["from"]
    type_iri = URIRef(target_type)
    return {node for node in nodes if (node, RDF.type, type_iri) in graph}


def _objects(graph: Graph, subject: URIRef, property_iri: str) -> set:
    return set(graph.objects(subject, URIRef(property_iri)))


def _matching_literal(term, attr: dict) -> bool:
    if not isinstance(term, Literal):
        return False
    language = (attr.get("language") or "").lower()
    if language or term.language:
        return language == (term.language or "").lower()
    xsd = "http://www.w3.org/2001/XMLSchema#"
    datatype = (attr.get("datatype") or "xsd:string").replace("xsd:", xsd)
    return str(term.datatype or (xsd + "string")) == datatype


def _iso_literal_values(graph: Graph, subject: URIRef, attr: dict) -> set[date]:
    results = set()
    for term in _objects(graph, subject, attr["property"]):
        if _matching_literal(term, attr):
            try:
                results.add(iso_date(str(term)))
            except ValueError:
                # Malformed/missing values do not satisfy a date condition.
                pass
    return results


def _mapped_flag(graph: Graph, subject: URIRef, attr: dict, codebook: dict) -> set[str]:
    result = set()
    for term in _objects(graph, subject, attr["property"]):
        if attr["function"] == "kgc:enumIRI" and isinstance(term, URIRef):
            result.update(k for k, iri in codebook.items() if str(term) == iri)
        elif not attr["function"] and _matching_literal(term, attr):
            result.update(k for k, mapped in codebook.items() if str(term) == mapped)
    return result


def evaluate_candidate(plan: dict, graph_path: Path, source_trips: list[dict],
                       requested: date) -> tuple[list[tuple], dict]:
    """Execute Q11's annotated date operator on provenance-reconstructed RDF."""
    graph = shared.load_graph(str(Path(graph_path).resolve()))
    nodes, paths = plan["nodes"], plan["paths"]
    lookups = shared.role_iri_lookup(
        source_trips, nodes["trip"]["template"], ["trip_id"])
    active_by_kind = {"exception_added": set(), "exception_removed": set(),
                      "regular_active": set(), "inactive": set()}
    records = []
    for trip_iri in set(graph.subjects(RDF.type, URIRef(nodes["trip"]["class"]))):
        if not isinstance(trip_iri, URIRef):
            continue
        service_iris = _linked(graph, trip_iri, paths["trip_to_service"],
                               nodes["trip"]["node"], nodes["service"]["class"])
        for service_iri in service_iris:
            exceptions = _linked(
                graph, service_iri, paths["service_to_exception"],
                nodes["service"]["node"], nodes["exception"]["class"])
            decisions = set()
            matching_exceptions = []
            for exception_iri in exceptions:
                if requested not in _iso_literal_values(
                        graph, exception_iri,
                        plan["exception_attributes"]["date"]):
                    continue
                flags = _mapped_flag(
                    graph, exception_iri,
                    plan["exception_attributes"]["exception_type"],
                    plan["codebooks"]["exception_type"])
                require(len(flags) == 1,
                        f"Date-matched exception has invalid/ambiguous code: {exception_iri}")
                decisions.update(flags)
                matching_exceptions.append(str(exception_iri))
            require(len(decisions) <= 1,
                    f"Conflicting date-matched exception codes for {service_iri}")
            if decisions:
                status = "exception_added" if "1" in decisions else "exception_removed"
                active = "1" in decisions
            else:
                rule_iris = _linked(
                    graph, service_iri, paths["service_to_calendar"],
                    nodes["service"]["node"], nodes["calendar"]["class"])
                regular = False
                for rule in rule_iris:
                    starts = _iso_literal_values(
                        graph, rule, plan["calendar_attributes"]["start_date"])
                    ends = _iso_literal_values(
                        graph, rule, plan["calendar_attributes"]["end_date"])
                    day = WEEKDAYS[requested.weekday()]
                    carriers = {rule}
                    weekday = plan.get("weekday_paths", {}).get(day)
                    if weekday:
                        carriers = {s for s in _linked(graph, rule, weekday["edges"],
                                                      nodes["calendar"]["node"], weekday["class"])
                                    if re.fullmatch(shared.template_pattern(weekday["template"]), str(s))}
                    weekdays = set().union(*(_mapped_flag(graph, s, plan["calendar_attributes"][day],
                                                          plan["codebooks"][day]) for s in carriers))
                    require(len(starts) <= 1 and len(ends) <= 1 and
                            (len(weekdays) <= 1 or plan["calendar_attributes"][day].get("shared_negative_code")),
                            f"Ambiguous regular calendar RDF values for {rule}")
                    regular |= bool(starts and ends and "1" in weekdays
                                    and next(iter(starts)) <= requested <= next(iter(ends)))
                active = regular
                status = "regular_active" if regular else "inactive"
            active_by_kind[status].add(str(service_iri))
            if active:
                identity = lookups.get(str(trip_iri),
                                       ("__unmatched_candidate_iri__", str(trip_iri)))
                records.append({
                    "trip_iri": str(trip_iri), "service_iri": str(service_iri),
                    "identity": list(identity), "reason": status,
                    "matching_exception_rules": matching_exceptions,
                })
    answers = sorted({(tuple(row["identity"]),) for row in records})
    diagnostics = {
        "candidate_trip_count": len(set(graph.subjects(
            RDF.type, URIRef(nodes["trip"]["class"])))),
        "candidate_answer_count": len(answers),
        "service_decision_summary": {
            key: sorted(value) for key, value in active_by_kind.items()
        },
        "execution_backend": "indexed_rdf_path_traversal_with_annotated_date_operator",
        "note": "SPARQL is emitted for inspection; the candidate result is evaluated "
                "by the indexed RDF traversal and explicit date operator",
    }
    return answers, {"rows": records, "diagnostics": diagnostics}


def _path_triples(
    path: list[dict], from_node: str, first_var: str,
    last_var: str, stem: str,
) -> tuple[shared.Triple, ...]:
    """Compile source-witnessed RDF paths into reusable typed triple patterns."""
    triples: list[shared.Triple] = []
    current_node, current_var = from_node, first_var
    for index, edge in enumerate(path):
        if edge["from"] == current_node:
            next_node, forward = edge["to"], True
        elif edge["to"] == current_node:
            next_node, forward = edge["from"], False
        else:
            raise UnsupportedQ11("Noncontiguous provenance query path")
        if edge.get("kind") == "cross_source_template_coreference":
            require(index < len(path) - 1, "Shared-template path requires an actual target relationship")
            # Same RDF term: keep the current variable, emit no fictitious edge.
            current_node = next_node
            continue
        next_var = (last_var if index == len(path) - 1
                    else f"{stem}_{index}")
        subject = current_var if forward else next_var
        target = next_var if forward else current_var
        if edge.get("kind") == "literal_equality":
            # Use a branch-local variable: the added and NOT EXISTS
            # exception patterns must not share an accidental binding.
            value = shared.var(f"{stem}_key_{index}")
            triples.extend([
                shared.Triple(shared.var(subject), shared.iri(edge["from_predicate"]),
                              value, mapping_line=edge["from_mapping_line"]),
                shared.Triple(shared.var(target), shared.iri(edge["to_predicate"]),
                              value, mapping_line=edge["to_mapping_line"]),
            ])
        else:
            triples.append(shared.Triple(
                shared.var(subject), shared.iri(edge["predicate"]),
                shared.var(target), mapping_line=edge["mapping_line"]))
        if any(leg.get("kind") == "literal_equality" for leg in path):
            for var, cls in ((subject, edge["subject_class"]), (target, edge["target_class"])):
                guard = shared.Triple(shared.var(var), shared.rdf_type(), shared.iri(cls))
                if guard not in triples:
                    triples.append(guard)
        current_node, current_var = next_node, next_var
    return tuple(triples)


def build_query_ir(plan: dict, requested: date) -> shared.QueryIR:
    """Translate mapping-derived Q11 paths and annotated date rules into QueryIR.

    The *operator definition* is specific to the annotated GTFS CQ. All
    graph patterns, Boolean connectives, typed comparisons and IRI values are
    generic typed nodes supplied by cq_shared. No SPARQL fragments are
    embedded in the generated QueryIR.
    """
    nodes, paths = plan["nodes"], plan["paths"]
    day = WEEKDAYS[requested.weekday()]
    calendar = plan["calendar_attributes"]
    exceptions = plan["exception_attributes"]
    query_date = shared.literal(requested.isoformat(), XSD_DATE)

    def field_triple(subject: str, attribute: dict,
                     value: shared.Term) -> shared.Triple:
        return shared.Triple(
            shared.var(subject), shared.iri(attribute["property"]), value,
            mapping_line=attribute["mapping_line"])

    def type_triple(subject: str, role: str) -> shared.Triple:
        return shared.Triple(shared.var(subject), shared.rdf_type(),
                             shared.iri(nodes[role]["class"]))

    trip_links = _path_triples(
        paths["trip_to_service"], nodes["trip"]["node"],
        "trip", "service", "trip_mid") if paths["trip_to_service"] else ()
    ir = shared.QueryIR(
        select=["trip"], distinct=True, order_by=[("trip", "asc")],
        triples=([type_triple("trip", "trip"), *trip_links,
                  type_triple("service", "service")]
                 if trip_links else [type_triple("trip", "trip")]),
        bindings=([shared.AliasBinding("trip", "service")]
                  if not paths["trip_to_service"] else []),
    )
    exception_links = _path_triples(
        paths["service_to_exception"], nodes["service"]["node"],
        "service", "exception", "exc_mid")
    absent_exception_links = _path_triples(
        paths["service_to_exception"], nodes["service"]["node"],
        "service", "anyException", "any_mid")
    calendar_links = _path_triples(
        paths["service_to_calendar"], nodes["service"]["node"],
        "service", "calendar", "cal_mid")

    def date_test(var, attr, operator):
        dtype = attr["datatype"].replace("xsd:", "http://www.w3.org/2001/XMLSchema#")
        value = shared.var(var)
        bound = query_date
        if dtype != XSD_DATE:
            value = shared.ScalarCall("iso_midnight", (value,))
            bound = shared.literal(requested.isoformat() + "T00:00:00", XSD_DATE + "Time")
        return (shared.literal_guard(var, dtype), shared.Comparison(value, operator, bound))

    def flag_test(var, attr, code):
        if attr["function"] == "kgc:enumIRI":
            return shared.iri(code), ()
        dtype = attr["datatype"].replace("xsd:", "http://www.w3.org/2001/XMLSchema#")
        value = shared.var(var)
        return value, (shared.literal_guard(var, dtype, attr["language"]),
                       shared.Comparison(shared.ScalarCall("str", (value,)), "=", shared.literal(code)))

    code, added_tests = flag_test("additionCode", exceptions["exception_type"],
                                  plan["codebooks"]["exception_type"]["1"])
    added = shared.GraphPattern(triples=(
        *exception_links, type_triple("exception", "exception"),
        field_triple("exception", exceptions["date"], shared.var("addedDate")),
        field_triple("exception", exceptions["exception_type"], code),
    ), comparisons=(*date_test("addedDate", exceptions["date"], "="), *added_tests))
    any_date = shared.GraphPattern(triples=(
        *absent_exception_links, type_triple("anyException", "exception"),
        field_triple("anyException", exceptions["date"], shared.var("exceptionDate")),
    ), comparisons=date_test("exceptionDate", exceptions["date"], "="))
    weekday = plan.get("weekday_paths", {}).get(day)
    carrier = "weekdayRule" if weekday else "calendar"
    weekday_links = (_path_triples(weekday["edges"], nodes["calendar"]["node"],
                                   "calendar", carrier, "day_mid") if weekday else ())
    flag, flag_tests = flag_test("dayCode", calendar[day], plan["codebooks"][day]["1"])
    regular = shared.GraphPattern(
        triples=(
            *calendar_links, type_triple("calendar", "calendar"), *weekday_links,
            field_triple("calendar", calendar["start_date"], shared.var("start")),
            field_triple("calendar", calendar["end_date"], shared.var("end")),
            field_triple(carrier, calendar[day], flag),
        ),
        comparisons=(*date_test("start", calendar["start_date"], "<="),
                     *date_test("end", calendar["end_date"], ">="), *flag_tests),
        regex_filters=(shared.RegexFilter(shared.ScalarCall("str", (shared.var(carrier),)),
                                         shared.template_pattern(weekday["template"])),) if weekday else (),
    )
    ir.condition = shared.AnyOf((
        shared.Exists(added),
        shared.AllOf((shared.Exists(any_date, negate=True),
                      shared.Exists(regular))),
    ))
    return ir


def generate_sparql(plan: dict, requested: date) -> str:
    """Render conditional Q11 SPARQL with the shared, typed QueryIR renderer."""
    return shared.render_query(
        build_query_ir(plan, requested),
        comment="Candidate BLINKG provenance -> annotated Q11 GTFS date operator")

def run(annotations: Path, mapping: Path, source_root: Path, graph_file: Path,
        prefix_file: Path, out_dir: Path, *, query_date: str,
        execution_backend: str = "indexed", sparql_timeout: int = 60,
        check_indexed_parity: bool = False) -> dict:
    if execution_backend not in {"indexed", "sparql"}:
        raise ValueError("Q11 execution backend must be indexed or sparql")
    if check_indexed_parity and execution_backend != "sparql":
        raise ValueError("Indexed parity requires the sparql execution backend")
    if sparql_timeout < 1:
        raise ValueError("SPARQL hard timeout must be positive")
    q = annotation(Path(annotations))
    requested = iso_date(query_date)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, source_details = independent_source_oracle(q, Path(source_root), requested)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps(source_details, indent=2) + "\n", encoding="utf-8")
    (out_dir / "05_source_answers.json").write_text(
        json.dumps([{"trip_id": row[0][0]} for row in gold], indent=2) + "\n",
        encoding="utf-8")
    try:
        plan = build_provenance_plan(
            q, Path(mapping), Path(prefix_file), requested=requested)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        query_ir = build_query_ir(plan, requested)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(query_ir), indent=2) + "\n",
            encoding="utf-8")
        sparql = shared.render_query(
            query_ir, comment="Candidate BLINKG provenance -> annotated Q11 GTFS date operator")
        (out_dir / "03_generated_query.rq").write_text(sparql, encoding="utf-8")
        trips = read_csv(Path(source_root) / q["source"]["tables"]["t"]["file"])
        if execution_backend == "sparql":
            from kgc_eval.cq_sparql_executor import execute_query_ir
            lookup = shared.role_iri_lookup(
                trips, plan["nodes"]["trip"]["template"], ["trip_id"])
            execution = execute_query_ir(
                Path(graph_file), query_ir, {"trip": lookup},
                timeout_seconds=sparql_timeout)
            if execution["status"] != "ok":
                result = {
                    "status": execution["status"], "cq_id": "Q11",
                    "query_date": query_date, "reason": execution["reason"],
                    "execution_backend": execution["backend"],
                    "note": "Execution failure is not an empty CQ answer",
                }
                (out_dir / "07_evaluation_diagnostics.json").write_text(
                    json.dumps(execution, indent=2) + "\n", encoding="utf-8")
                (out_dir / "06_comparison.json").write_text(
                    json.dumps(result, indent=2) + "\n", encoding="utf-8")
                return result
            candidate = execution["rows"]
            result_details = {
                "rows": execution["details"],
                "diagnostics": {
                    "execution_backend": execution["backend"],
                    "raw_count": execution["raw_count"],
                    "timeout_seconds": sparql_timeout,
                },
            }
            if check_indexed_parity:
                indexed, _ = evaluate_candidate(
                    plan, Path(graph_file), trips, requested)
                parity = shared.compare_rows(
                    indexed, candidate, distinct=True, order_by=[])
                result_details["diagnostics"]["indexed_regression"] = {
                    "status": parity["status"],
                    "indexed_count": len(indexed),
                    "missing_count": len(parity["missing"]),
                    "extra_count": len(parity["extra"]),
                }
        else:
            candidate, result_details = evaluate_candidate(
                plan, Path(graph_file), trips, requested)
        (out_dir / "04_candidate_answers.json").write_text(
            json.dumps(result_details["rows"], indent=2) + "\n", encoding="utf-8")
        (out_dir / "07_evaluation_diagnostics.json").write_text(
            json.dumps(result_details["diagnostics"], indent=2) + "\n",
            encoding="utf-8")
        compare = shared.compare_rows(gold, candidate, distinct=True, order_by=[])
        result = {
            **{k: v for k, v in compare.items() if k not in {"missing", "extra"}},
            "cq_id": "Q11", "query_date": query_date,
            "status": compare["status"], "source_answer_count": len(gold),
            "candidate_answer_count": len(candidate),
            "missing_count": len(compare["missing"]),
            "extra_count": len(compare["extra"]),
            "missing_examples": [list(row) for row in compare["missing"][:10]],
            "extra_examples": [list(row) for row in compare["extra"][:10]],
            "execution_backend": result_details["diagnostics"]["execution_backend"],
        }
        if check_indexed_parity:
            result["indexed_regression"] = result_details["diagnostics"]["indexed_regression"]
            if result["indexed_regression"]["status"] != "exact_match":
                result["status"] = "regression_mismatch"
    except (UnsupportedQ11, provenance.MatchingFailure,
            shared.QueryPlanError) as exc:
        result = {
            "status": "unsupported", "cq_id": "Q11", "query_date": query_date,
            "reason": str(exc),
            "note": "Unsupported query reconstruction does not prove absent source information",
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--execution-backend", choices=["indexed", "sparql"], default="indexed")
    parser.add_argument("--sparql-timeout", type=int, default=60)
    parser.add_argument("--check-indexed-parity", action="store_true")
    parser.add_argument("--annotations", type=Path, default=Path(
        "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"))
    parser.add_argument("--mapping", type=Path, default=Path(
        "datasets/gtfs_compact/reference_mapping.csv"))
    parser.add_argument("--source-root", type=Path, default=Path(
        "datasets/gtfs_compact/InputData"))
    parser.add_argument("--graph", type=Path, default=Path(
        "datasets/gtfs_compact/reference_build/materialized.ttl"))
    parser.add_argument("--prefixes", type=Path, default=Path(
        "datasets/gtfs_compact/Ontologies/ontology_complete.ttl"))
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    folder = args.out_dir or Path("reports/cq_q11") / args.query_date
    result = run(args.annotations, args.mapping, args.source_root, args.graph,
                 args.prefixes, folder, query_date=args.query_date,
                 execution_backend=args.execution_backend,
                 sparql_timeout=args.sparql_timeout,
                 check_indexed_parity=args.check_indexed_parity)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
