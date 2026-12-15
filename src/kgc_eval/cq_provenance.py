"""Provenance-based CQ-to-RDF path matching over a supported conjunctive fragment.

Unlike the earlier Q01/Q07 planners, this resolver does not dispatch on CQ ID,
ontology names, or source-table count. It constructs a representation graph
from candidate BLINKG rows, then connects source-grounded role/value/condition
requirements to RDF nodes and explicit mapping joins.

Supported: same-source identities, multi-table inner joins, direct values,
enumIRI source-code filters, IRI-template parameters, DISTINCT, ordering,
and SPARQL scalar COUNT(DISTINCT identity) with optional date/dateTime bounds.
Unsupported or ambiguous provenance is not proof that a CQ is unanswerable.
"""
from __future__ import annotations

import argparse
from collections import deque
from copy import deepcopy
from itertools import product
import csv
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any
import yaml

from kgc_eval import cq_shared as shared
from kgc_eval.cq_dataset import SOURCE_FORMATS
from kgc_eval.blinkg_adapter.validation import parse_source_join_conditions
from kgc_eval.blinkg_adapter.prefixes import expand_iri_template
from kgc_eval.cq_parent_provenance import asserted_class
from kgc_eval.cq_source_matcher import match_cq_source_to_blinkg
from kgc_eval.evaluation.source_identity import subject_iri
from kgc_eval.evaluation.source_equivalence import (
    unique_nonempty_index, verified_fk_agreement, lexical_column_equivalence, source_pair,
)
from kgc_eval.benchmark_contracts import ContractError


class MatchingFailure(ValueError):
    def __init__(self, kind: str, message: str):
        assert kind in {"unsupported", "ambiguous"}
        super().__init__(message)
        self.kind = kind


def require(condition: bool, message: str, kind: str = "unsupported") -> None:
    if not condition:
        raise MatchingFailure(kind, message)


def load_lineage(manifest: Path | None) -> dict[str, dict]:
    """Resolve only declared source-preserving preparation operations.

    filter_equals preserves keys for a row subset; distinct_sorted
    generates exactly one resource-key row for each distinct source value.
    Both transformations retain the declared source column and may
    witness an RDF identity or a mapping object join. No arbitrary
    prepared-file names or inferred semantic equivalences are accepted.
    """
    if manifest is None:
        return {}
    operations = json.loads(Path(manifest).read_text(encoding="utf-8")).get("operations", [])
    aliases: dict[str, dict] = {}
    for op in operations:
        kind = op.get("operation")
        if kind not in {"filter_equals", "distinct_sorted"}:
            continue
        require(op.get("input") and op.get("output") and op.get("column"),
                f"Incomplete {kind} source lineage", "unsupported")
        source, derived = Path(op["input"]).name, Path(op["output"]).name
        require(source != derived and derived not in aliases,
                f"Ambiguous prepared-source lineage for {derived}", "ambiguous")
        entry = {"source": source, "operation": kind, "column": op["column"]}
        if kind == "filter_equals":
            require("value" in op, "Missing source-row filter value")
            entry.update({
                "filter_column": op["column"],
                "filter_value": str(op["value"]),
            })
        aliases[derived] = entry
    return aliases


def load_identity_preparations(manifest: Path | None) -> dict[str, dict]:
    """Discover documented source identity changes without assuming GTFS names.

    Declared normalize_integer operations can justify a prepared numeric
    projection even when an IRI template retains the original identity.
    Only operations with an explicitly declared iri_column justify identity
    substitutions. This does not approve imputed scientific meanings.
    """
    if manifest is None:
        return {}
    operations = json.loads(Path(manifest).read_text(encoding="utf-8")).get(
        "operations", [])
    result = {}
    for op in operations:
        if op.get("operation") != "normalize_integer":
            continue
        source = Path(op["input"]).name
        require(source not in result,
                f"Ambiguous normalization declarations for {source}", "ambiguous")
        require(op.get("column") and op.get("integer_column")
                and op.get("output") and op.get("unique_key"),
                "Incomplete identity normalization provenance")
        require(op["column"] in op["unique_key"],
                "Normalization identity must contain the original column")
        result[source] = op
    return result


def original(file: str, lineage: dict[str, dict]) -> str:
    """Resolve only explicitly declared filter lineage, fail on cycles."""
    seen = set()
    while file in lineage:
        require(file not in seen, f"Cycle in source lineage for {file}")
        seen.add(file)
        file = lineage[file]["source"]
    return file


def join_conditions(text: str, lineage: dict[str, dict]) -> list[dict[str, str]]:
    parsed = parse_source_join_conditions(text)
    require(bool(parsed), "Empty BLINKG relationship join")
    normalized = []
    for p in parsed:
        normalized.append({
            "child_source": original(p["child_source"], lineage),
            "child": p["child"],
            "parent_source": original(p["parent_source"], lineage),
            "parent": p["parent"],
            "physical_child_source": p["child_source"],
            "physical_parent_source": p["parent_source"],
        })
    return normalized


def matching_join_condition(conditions, first, second):
    """An explicit conjunct witnesses a directed source equality.

    Additional conjuncts may restrict coverage, but cannot negate the
    required equality. Only homogeneous child/parent physical-source
    pairs are supported. The actual RDF edges, not source rows, are
    queried; stricter joins therefore remain visible as missing answers.
    """
    matches = [
        c for c in conditions
        if (c["child_source"], c["child"]) == tuple(first)
        and (c["parent_source"], c["parent"]) == tuple(second)
    ]
    if len(matches) != 1:
        return None
    match = matches[0]
    source_fields = ("child_source", "parent_source",
                     "physical_child_source", "physical_parent_source")
    if any(any(c.get(field) != match.get(field) for field in source_fields)
           for c in conditions):
        return None
    return match


def catalog(mapping: list[dict], prefixes: dict, lineage: dict[str, dict], *, executed_ir: dict | None = None) -> dict:
    """One node per originating source + IRI template; collect all RDF classes.

    This intentionally coalesces gtfs:Stop from prepared stops_stop.csv and
    gtfs:Location from original stops.csv when both mint the same Stop IRI.
    That preserves the common resource identity, not an OWL subclass inference.
    """
    groups: dict[tuple[str, str], dict] = {}
    relationship_rows = []
    for row in mapping:
        ref = shared.data_reference(row)
        if ref is None:
            continue
        file, col = ref
        source = original(file, lineage)
        template = (row.get("Subject Generation") or "").strip()
        cls = (row.get("Entity Class") or "").strip()
        if not template or not cls:
            continue
        key = (source, template)
        node = groups.setdefault(key, {
            "source": source, "template": template,
            "template_columns": sorted(set(shared.TEMPLATE.findall(template))),
            "physical_sources": set(), "classes": set(),
            "rows": [], "direct_rows": [],
        })
        node["physical_sources"].add(file)
        node["classes"].add(shared.rdf_iri(cls, prefixes))
        node["rows"].append(row)
        if (row.get("Join") or "").strip() and (row.get("Related Entity Class") or "").strip():
            relationship_rows.append((row, key))
        elif not (row.get("Join") or "").strip():
            node["direct_rows"].append(row)
    ids = {key: "n" + str(i) for i, key in enumerate(sorted(groups), 1)}
    nodes = {}
    for key, node in groups.items():
        nodes[ids[key]] = {
            **node, "physical_sources": sorted(node["physical_sources"]),
            "classes": sorted(node["classes"]),
        }
    edges, unresolved = [], []
    maps = {tm["id"]: tm for tm in executed_ir["triples_maps"]} if executed_ir is not None else {}
    if executed_ir is not None:
        require(len(maps) == len(executed_ir["triples_maps"]), "Duplicate executed TriplesMap IDs")

    def executed_group(node, physical_source, cls):
        template = expand_iri_template(node["template"], prefixes)
        return [tm for tm in maps.values()
                if tm["logical_source"] == physical_source
                and tm["subject_map"] == {"term_type": "iri", "template": template}
                and asserted_class(tm, cls)]

    for row, subject_key in relationship_rows:
        source_node = nodes[ids[subject_key]]
        try:
            conditions = join_conditions(row["Join"], lineage)
        except (ValueError, KeyError) as exc:
            unresolved.append({"mapping_line": row["_line"], "reason": str(exc)})
            continue
        related_cls = shared.rdf_iri(row["Related Entity Class"], prefixes)
        candidates = []
        parent_sources = {p["physical_parent_source"] for p in conditions}
        child_sources = {p["physical_child_source"] for p in conditions}
        child_cls = shared.rdf_iri(row["Entity Class"], prefixes)
        predicate = shared.rdf_iri(row["Ontology Property"], prefixes)
        # Join columns are matching criteria, not necessarily identity fields.
        # The executed object map is authoritative when available.
        pointer = None
        if executed_ir is not None:
            if len(child_sources) == len(parent_sources) == 1 and child_sources <= set(source_node["physical_sources"]):
                child = executed_group(source_node, next(iter(child_sources)), child_cls)
                expected_conditions = [{"child": p["child"], "parent": p["parent"]}
                                       for p in conditions]
                pointers = {pom["object_map"]["parent_triples_map"]
                            for tm in child for pom in tm["predicate_object_maps"]
                            if pom.get("predicate_constant") == predicate
                            and "parent_triples_map" in pom.get("object_map", {})
                            and pom["object_map"].get("join_conditions") == expected_conditions}
                if len(child) == 1 and len(pointers) == 1:
                    pointer = next(iter(pointers))
            if pointer is None or pointer not in maps:
                unresolved.append({"mapping_line": row["_line"],
                                   "reason": "Executed parent pointer not uniquely witnessed"})
                continue
        for node_id, candidate in nodes.items():
            if related_cls not in candidate["classes"] or len(parent_sources) != 1:
                continue
            parent_source = next(iter(parent_sources))
            if parent_source not in candidate["physical_sources"]:
                continue
            if executed_ir is not None and not any(
                    tm["id"] == pointer for tm in executed_group(candidate, parent_source, related_cls)):
                continue
            candidates.append(node_id)
        # Historical standalone GTFS fixtures predate the compiler and may
        # distinguish several same-class groups by their join-key templates.
        # Retain this legacy fallback only without an executed IR.
        if executed_ir is None and len(candidates) > 1:
            keyed = [nid for nid in candidates if all(
                p["parent"] in nodes[nid]["template_columns"] for p in conditions)]
            if len(keyed) == 1:
                candidates = keyed
        if len(candidates) != 1:
            unresolved.append({
                "mapping_line": row["_line"],
                "reason": "Target unresolved" if not candidates else "Target ambiguous",
                "candidate_nodes": candidates,
            })
            continue
        edges.append({
            "from": ids[subject_key], "to": candidates[0],
            "predicate": shared.rdf_iri(row["Ontology Property"], prefixes),
            "subject_class": shared.rdf_iri(row["Entity Class"], prefixes),
            "target_class": related_cls,
            "mapping_line": row["_line"], "conditions": conditions,
            **({"executed_parent_map": pointer} if pointer is not None else {}),
        })
    return {"nodes": nodes, "edges": edges, "unresolved_edges": unresolved}


def requirements(q: dict, parameters: dict, *,
                 infer_filter_bindings: bool = False) -> dict:
    """Parse source requirements without consulting RDF ontology labels."""
    source = q["source"]
    tables = source["tables"]
    require(bool(tables), "CQ declares no source tables")
    answer = q["answer"]
    require(answer["kind"] in {"rows", "scalar"} and not q.get("derivations"),
            "Only non-derived row and scalar answers are supported")
    select = answer["select"]
    require(bool(select), "CQ requires a nonempty SELECT")
    aggregate = None
    if answer["kind"] == "scalar":
        aggregates = answer.get("aggregate", [])
        require(len(aggregates) == 1 and len(select) == 1,
                "Scalar answer requires one aggregate output")
        spec = aggregates[0]
        require(spec.get("function") == "count_distinct" and spec.get("name") == select[0]
                and spec.get("of") in source["entity_roles"] and spec["of"] != select[0]
                and not answer.get("order_by") and not answer.get("distinct"),
                "Only scalar count_distinct of a source identity is supported")
        aggregate = dict(spec)
    else:
        require(set(select) <= set(source["entity_roles"]) | set(source["value_bindings"]),
                "SELECT includes a field without a source binding")
    for role, spec in source["entity_roles"].items():
        require(spec["source"] in tables and bool(spec["identity_columns"]),
                f"Role {role} has no declared source identity")
    for value, spec in source["value_bindings"].items():
        require(spec["source"] in tables and spec["column"] in tables[spec["source"]]["columns"],
                f"Value {value} is not linked to a declared source column")
    for param in parameters:
        require(param in q.get("parameters", {}), f"Undeclared CQ parameter {param}")
    for param in q.get("parameters", {}):
        require(param in parameters, f"Missing CQ parameter {param}")
    joins = []
    for item in source.get("joins", []):
        require(item["kind"] == "inner", "Only inner source joins supported")
        left_alias, left_col = item["left"].split(".", 1)
        right_alias, right_col = item["right"].split(".", 1)
        require(left_alias in tables and right_alias in tables, "Unknown source alias in join")
        joins.append({
            "left": (tables[left_alias]["file"], left_col),
            "right": (tables[right_alias]["file"], right_col),
            "aliases": (left_alias, right_alias),
        })
    conditions = []
    temporal_types = {}
    for item in q.get("conditions", []):
        operator = item["operator"]
        require(operator in {"eq", "gte", "lt"},
                "Only equality and ISO date/dateTime bounds are supported")
        alias, col = item["left"].split(".", 1)
        require(alias in tables and col in tables[alias]["columns"], "Invalid filter source")
        right = item["right"]
        require(isinstance(right, dict) and len(right) == 1, "Invalid filter operand")
        if "parameter" in right:
            kind, value = "parameter", parameters[right["parameter"]]
        elif "literal" in right:
            kind, value = "literal", right["literal"]
        else:
            raise MatchingFailure("unsupported", "Only literal and parameter filters supported")
        temporal = {}
        if operator != "eq":
            datatype, _ = _temporal_bound(str(value))
            previous = temporal_types.setdefault((alias, col), datatype)
            require(previous == datatype,
                    "Temporal bounds for one source column must have matching precision")
            temporal["datatype"] = datatype
        conditions.append({"alias": alias, "file": tables[alias]["file"],
                           "column": col, "kind": kind, "value": str(value),
                           "operator": operator, **temporal})
    # A declared value_binding may provide context without being selected or
    # filtered (Q08's source stop_sequence). Adding it to the query would
    # impose extra RDF requirements and could fabricate information loss.
    selected_or_filtered = {
        label for label in select if label in source["value_bindings"]
    } | {
        label for label, spec in source["value_bindings"].items()
        if any(spec["source"] == clause["alias"] and
               spec["column"] == clause["column"] for clause in conditions)
    }
    values = {
        label: spec for label, spec in source["value_bindings"].items()
        if label in selected_or_filtered
    }
    if infer_filter_bindings:
        for clause in conditions:
            if any(binding["source"] == clause["alias"] and
                   binding["column"] == clause["column"]
                   for binding in values.values()):
                continue
            # Source annotations already declare the source column and
            # equality condition. Internal filter-only bindings do not
            # introduce a new RDF predicate or ungrounded join.
            label = "filter_" + clause["alias"] + "_" + clause["column"]
            require(label not in values and label not in select and
                    label not in source["entity_roles"],
                    "Filter-only binding variable collides with CQ answer")
            values[label] = {
                "source": clause["alias"], "column": clause["column"],
            }
    return {"tables": tables, "joins": joins, "conditions": conditions,
            "roles": source["entity_roles"],
            "values": values,
            "select": select, "distinct": bool(q["answer"].get("distinct")),
            "order_by": q["answer"].get("order_by", []), "aggregate": aggregate}


XSD_DATE = "http://www.w3.org/2001/XMLSchema#date"
XSD_DATETIME = "http://www.w3.org/2001/XMLSchema#dateTime"


def _iso_date(value: str) -> date | None:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _iso_datetime(value: str) -> datetime | None:
    """Bounded ISO dateTime: seconds precision, no timezone or coercion."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return None
    return parsed if parsed.isoformat(timespec="seconds") == value else None


def _temporal_bound(value: str) -> tuple[str, date | datetime]:
    day = _iso_date(value)
    if day is not None:
        return XSD_DATE, day
    timestamp = _iso_datetime(value)
    if timestamp is not None:
        return XSD_DATETIME, timestamp
    raise MatchingFailure(
        "unsupported",
        "Date bounds require YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS without timezone",
    )


def _matches_condition(value: str, clause: dict) -> bool:
    if clause["operator"] == "eq":
        return value == clause["value"]
    datatype, bound = _temporal_bound(clause["value"])
    require(clause.get("datatype", datatype) == datatype,
            "Temporal condition datatype does not match its bound")
    if datatype == XSD_DATETIME:
        if not value:
            return False
        actual = _iso_datetime(value)
        require(actual is not None,
                "Nonempty source dateTime must use timezone-free ISO seconds precision")
    else:
        actual = _iso_date(value)
        if actual is None:
            require(_iso_datetime(value) is None,
                    "Source dateTime cannot be compared to a date-only bound")
            return False
    return actual >= bound if clause["operator"] == "gte" else actual < bound


def find_role_nodes(req: dict, graph: dict,
                    preparations: dict[str, dict] | None = None,
                    lineage: dict[str, dict] | None = None,
                    source_records: dict | None = None) -> dict[str, str]:
    nodes, edges = graph["nodes"], graph["edges"]
    preparations = preparations or {}
    lineage = lineage or {}
    assigned = {}
    for role, spec in req["roles"].items():
        file = req["tables"][spec["source"]]["file"]
        keys = set(spec["identity_columns"])
        direct_candidates = []
        for node_id, node in nodes.items():
            if node["source"] != file or set(node["template_columns"]) != keys:
                continue
            mapped_columns = set()
            for row in node["direct_rows"]:
                ref = shared.data_reference(row)
                if ref is None:
                    continue
                physical_source, col = ref
                if physical_source == file:
                    mapped_columns.add(col)
                elif (physical_source in lineage and
                      lineage[physical_source].get("operation") == "distinct_sorted" and
                      lineage[physical_source]["source"] == file and
                      lineage[physical_source]["column"] == col and
                      col in keys and
                      node["template_columns"] == [col]):
                    # A declared distinct-key projection mints the same
                    # resource identity as its originating source key.
                    # Do not equate arbitrary aggregations or computed keys.
                    mapped_columns.add(col)
            if mapped_columns & keys:
                direct_candidates.append(node_id)
        if len(direct_candidates) > 1:
            # An explicit same-key link connects alternative representations.
            # A projected attribute can establish which endpoint owns the role.
            fields = {v["column"] for v in req.get("values", {}).values() if v["source"] == spec["source"]}
            owners = [n for n in direct_candidates if fields and fields <= {
                ref[1] for row in nodes[n]["direct_rows"] if (ref := shared.data_reference(row))
                and ref[0] == file}]
            if len(owners) == 1 and len(keys) == 1:
                key = (file, next(iter(keys)))
                if all(n == owners[0] or any({e["from"], e["to"]} == {n, owners[0]}
                           and original_key_edge(e, key, key) for e in edges) for n in direct_candidates):
                    direct_candidates = owners
        if len(direct_candidates) == 1:
            assigned[role] = direct_candidates[0]
            continue
        require(not direct_candidates,
                f"Role {role}: multiple direct RDF representations {direct_candidates}",
                "ambiguous")
        # A candidate resource identity may use a declared prepared IRI
        # column instead of one source identity column (e.g. a normalized
        # sequence). Require exact template-column substitution and the
        # documented prepared numeric field to be mapped by that RDF node.
        preparation = preparations.get(file)
        if (preparation and preparation.get("iri_column")
                and preparation["column"] in keys):
            prepared_keys = (
                keys - {preparation["column"]}
            ) | {preparation["iri_column"]}
            prepared_candidates = []
            for node_id, node in nodes.items():
                if (node["source"] != file or
                        set(node["template_columns"]) != prepared_keys):
                    continue
                rows = node["direct_rows"]
                if any(shared.data_reference(row) ==
                       (file, preparation["integer_column"])
                       for row in rows):
                    prepared_candidates.append(node_id)
            require(len(prepared_candidates) <= 1,
                    f"Role {role}: ambiguous preparation-backed identities "
                    f"{prepared_candidates}", "ambiguous")
            if prepared_candidates:
                assigned[role] = prepared_candidates[0]
                continue
        # A nonidentical key may preserve the same entity partition even
        # without retaining every original key column. Require the complete
        # source snapshot, a direct original-key mapping and collision-free
        # template rendering. Never choose by answer agreement.
        records = (source_records or {}).get(spec["source"], [])
        alternatives = []
        for node_id, node in nodes.items():
            if node["source"] != file or not shared.verified_alternative_key(
                    records, node["template_columns"], keys):
                continue
            strict_superkey = shared.verified_superkey(records, node["template_columns"], keys)
            if not strict_superkey and node.get("physical_sources", [file]) != [file]:
                continue
            if any(shared.data_reference(row) in {(file, k) for k in keys}
                   and (strict_superkey or not any((row.get(field) or "").strip()
                           for field in ("Function Name", "Function Output", "Join",
                                         "Related Entity Class")))
                   for row in node["direct_rows"]):
                shared.alternative_key_iri_lookup(records, node["template"], spec["identity_columns"])
                alternatives.append(node_id)
        require(len(alternatives) <= 1,
                f"Role {role}: multiple verified source alternative keys {alternatives}", "ambiguous")
        if alternatives:
            assigned[role] = alternatives[0]
            continue
        # A CQ identity can originate as a FK in one source and be instantiated
        # as a resource from a joined target source (Q07 route_id -> routes.csv).
        fallback = []
        for edge in edges:
            target = nodes[edge["to"]]
            if set(target["template_columns"]) != keys:
                continue
            if any(p["child_source"] == file and p["child"] in keys
                   and p["parent_source"] == target["source"]
                   and p["parent"] in keys for p in edge["conditions"]):
                fallback.append(edge["to"])
        fallback = sorted(set(fallback))
        require(len(fallback) == 1,
                f"Role {role}: expected one source-grounded RDF identity, got {len(fallback)}",
                "ambiguous" if len(fallback) > 1 else "unsupported")
        assigned[role] = fallback[0]
    require(len(set(assigned.values())) == len(assigned),
            "Two distinct CQ roles matched the same RDF resource representation",
            "ambiguous")
    return assigned


def role_candidates(req, graph, preparations, lineage, source_records):
    """Preserve established identity witnesses; extend unsupported exact-key cases.

    Explicit competing key mappings/preparations remain ambiguous. Candidate
    answer values and reference mappings are not used in role selection.
    """
    options, proofs = {}, {}
    for role, spec in req["roles"].items():
        single = {**req, "roles": {role: spec}}
        error, legacy = None, None
        try:
            legacy = find_role_nodes(single, graph, preparations, lineage, source_records)[role]
        except MatchingFailure as exc:
            error = exc
            if "expected one source-grounded RDF identity" not in str(exc):
                raise
        file = req["tables"][spec["source"]]["file"]
        keys = set(spec["identity_columns"])
        records = (source_records or {}).get(spec["source"], [])
        if legacy is not None:
            node = graph["nodes"][legacy]
            if (node["source"] != file or set(node["template_columns"]) != keys
                    or any(shared.data_reference(row) in {(file, k) for k in keys}
                           for row in node["direct_rows"])
                    or node.get("physical_sources") != [file]):
                options[role] = [legacy]
                continue
        candidates = []
        for node_id, node in graph["nodes"].items():
            if (node["source"] != file or node.get("physical_sources") != [file]
                    or set(node["template_columns"]) != keys):
                continue
            try:
                lookup, suppressed = shared.verified_template_identity_lookup(
                    records, node["template"], spec["identity_columns"])
            except shared.QueryPlanError:
                continue
            candidates.append(node_id)
            proofs.setdefault(role, {})[node_id] = {
                "policy": "exact_source_key_template_v1",
                "source_file": file,
                "source_identity_columns": list(spec["identity_columns"]),
                "template_columns": sorted(keys),
                "aligned_iri_count": len(lookup),
                "suppressed_blank_template_rows": suppressed,
            }
        if candidates:
            options[role] = sorted(candidates)
        elif legacy is not None:
            options[role] = [legacy]
        else:
            raise error
    return options, proofs


def find_value_nodes(req: dict, graph: dict,
                     prefixes: dict,
                     preparations: dict[str, dict] | None = None) -> dict[str, dict]:
    """Resolve direct source fields or source-manifest-backed prepared values."""
    found = {}
    preparations = preparations or {}
    for label, spec in req["values"].items():
        source = req["tables"][spec["source"]]["file"]
        matches = []
        for node_id, node in graph["nodes"].items():
            if node["source"] != source:
                continue
            for row in node["direct_rows"]:
                if shared.data_reference(row) == (source, spec["column"]) and row.get("Ontology Property"):
                    matches.append((node_id, row))
        def shared_property(node, row):
            pred = shared.rdf_iri(row["Ontology Property"], prefixes)
            return any(shared.data_reference(other) != (source, spec["column"])
                       and shared.rdf_iri(other["Ontology Property"], prefixes) == pred
                       for other in graph["nodes"][node]["direct_rows"] if other["Ontology Property"])

        if len(matches) > 1 and len({node for node, _ in matches}) == 1:
            isolated = [(n, r) for n, r in matches if not shared_property(n, r)
                        and not any(r.get(k, "").strip() for k in ("Function Name", "Related Entity Class"))
                        and r.get("Object Term Type", "").strip() in {"", "rr:Literal"}]
            if len(isolated) == 1:
                matches = isolated
        prepared_value = None
        if not matches:
            op = preparations.get(source)
            if op and op["column"] == spec["column"]:
                for node_id, node in graph["nodes"].items():
                    if node["source"] != source:
                        continue
                    for row in node["direct_rows"]:
                        if (shared.data_reference(row) ==
                                (source, op["integer_column"])
                                and row.get("Ontology Property")
                                and not any((row.get(field) or "").strip()
                                            for field in (
                                                "Join", "Related Entity Class",
                                                "Function Name", "Function Output",
                                                "Language Annotations"))):
                            matches.append((node_id, row))
                if matches:
                    prepared_value = {
                        "source_file": source,
                        "original_column": spec["column"],
                        "prepared_column": op["integer_column"],
                        "prepared_file": Path(op["output"]).name,
                        "iri_column": op.get("iri_column"),
                    }
        require(len(matches) == 1, f"Value {label}: {len(matches)} mapping candidates",
                "ambiguous" if len(matches) > 1 else "unsupported")
        node_id, row = matches[0]
        if prepared_value is not None:
            dtype = shared.rdf_iri(row["Datatype"], prefixes)
            require(dtype in {
                "http://www.w3.org/2001/XMLSchema#integer",
                "http://www.w3.org/2001/XMLSchema#nonNegativeInteger",
                "http://www.w3.org/2001/XMLSchema#decimal",
            }, "Prepared numeric source value has incompatible RDF datatype")
            prepared_value["datatype"] = dtype
        function = (row.get("Function Name") or "").strip()
        if shared.is_enum_function(function):
            function = "kgc:enumIRI"
        found[label] = {
            "node": node_id,
            "property": row["Ontology Property"],
            "guard_datatype": (shared.rdf_iri(row["Datatype"], prefixes)
                               if row.get("Datatype") and not function and shared_property(node_id, row)
                               and not row.get("Related Entity Class") else None),
            "mapping_line": row["_line"],
            "function": function,
            "function_output": (row.get("Function Output") or "").strip(),
            "related_class": (row.get("Related Entity Class") or "").strip(),
            "entity_class": row["Entity Class"],
            "datatype": (row.get("Datatype") or "").strip(),
            "language": (row.get("Language Annotations") or "").strip(),
            "object_term_type": (row.get("Object Term Type") or "").strip(),
            "prepared_source_value": prepared_value,
        }
    return found


def _source_preserving_literal(row: dict, source_ref: tuple[str, str]) -> bool:
    """Conservatively recognize untransformed lexical source values.

    Literal joins require exact source-column provenance on *both* endpoints.
    Datatype, language and IRI transformations can destroy lexical equality.
    No general inverse or normalization is inferred here.
    """
    if shared.data_reference(row) != source_ref:
        return False
    if not (row.get("Ontology Property") or "").strip():
        return False
    if any((row.get(field) or "").strip() for field in (
            "Join", "Related Entity Class", "Function Name",
            "Function Output", "Language Annotations")):
        return False
    if (row.get("Object Term Type") or "").strip() not in ("", "rr:Literal"):
        return False
    return (row.get("Datatype") or "").strip() in (
        "", "xsd:string", "http://www.w3.org/2001/XMLSchema#string")


def literal_join_edges(req: dict, graph: dict, prefixes: dict) -> list[dict]:
    """Construct RDF value-equality bridges for *declared CQ source joins*.

    Each endpoint must be a BLINKG direct literal mapping of the exact source
    join column, with no function, language tag, or IRI object conversion.
    One shared RDF literal variable then represents the CSV key equality.

    This creates an RDF query *representation*, not a claimed RDF object edge.
    The source requirement proposes equality; two independent mapping rows
    prove that both lexical values can be retrieved without transformation.
    """
    index: dict[tuple[str, str], list[tuple[str, dict]]] = {}
    for node_id, node in graph["nodes"].items():
        for row in node["direct_rows"]:
            ref = shared.data_reference(row)
            if ref is not None and _source_preserving_literal(row, ref):
                index.setdefault(ref, []).append((node_id, row))

    candidates = []
    seen = set()
    # Prefer explicit RDF object relationships whenever a mapping edge already
    # witnesses the same source join. Otherwise C's Visit->Stop object edge
    # and its incidental rawStopIdentifier literal would create two equally
    # minimal solutions although the explicit object representation suffices.
    explicit_pairs = {
        source_pair(c["child_source"], c["child"],
                    c["parent_source"], c["parent"])
        for edge in graph["edges"]
        for c in edge["conditions"]
    }
    for join in req["joins"]:
        first, second = join["left"], join["right"]
        if first == second or source_pair(*first, *second) in explicit_pairs:
            continue
        for first_node, first_row in index.get(first, []):
            for second_node, second_row in index.get(second, []):
                if first_node == second_node:
                    # Equality inside one resource is not a relationship
                    # between two CQ identity representations.
                    continue
                dtype_a = (first_row.get("Datatype") or "").strip()
                dtype_b = (second_row.get("Datatype") or "").strip()
                canonical = lambda dtype: (
                    "xsd:string" if dtype == "http://www.w3.org/2001/XMLSchema#string"
                    else dtype)
                if canonical(dtype_a) != canonical(dtype_b):
                    continue

                lines = (first_row["_line"], second_row["_line"])
                key = (first_node, second_node, lines)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append({
                    "kind": "literal_equality",
                    "from": first_node, "to": second_node,
                    "from_predicate": shared.rdf_iri(
                        first_row["Ontology Property"], prefixes),
                    "to_predicate": shared.rdf_iri(
                        second_row["Ontology Property"], prefixes),
                    "subject_class": shared.rdf_iri(
                        first_row["Entity Class"], prefixes),
                    "target_class": shared.rdf_iri(
                        second_row["Entity Class"], prefixes),
                    "from_mapping_line": lines[0],
                    "to_mapping_line": lines[1],
                    "mapping_lines": list(lines),
                    "mapping_line": min(lines),
                    "literal_variable": "join_literal_" + str(lines[0])
                                        + "_" + str(lines[1]),
                    "datatype": canonical(dtype_a) or "plain_literal",
                    "witness_origin": "CQ source join + two direct literal mappings",
                    "conditions": [{
                        "child_source": first[0], "child": first[1],
                        "parent_source": second[0], "parent": second[1],
                        "physical_child_source": first[0],
                        "physical_parent_source": second[0],
                    }],
                })
    return sorted(candidates, key=lambda edge: (
        edge["from"], edge["to"], edge["from_mapping_line"],
        edge["to_mapping_line"]))


def mixed_source_join_witnesses(first, second, graph, prefixes):
    """One explicit object join followed by one direct RDF lexical equality.

    Only a same-named source key and a single-key intermediate resource are
    supported. Both legs must meet at the SAME mapped RDF node. No source
    value is inserted into a graph pattern, and no new RDF edge is asserted.
    Returns witnesses oriented in the order of the requested source join.
    """
    if first[0] == second[0] or first[1] != second[1]:
        return []
    key = first[1]
    pair = source_pair(*first, *second)
    if any(source_pair(c["child_source"], c["child"],
                       c["parent_source"], c["parent"]) == pair
           for edge in graph["edges"] for c in edge["conditions"]):
        return []
    if literal_join_edges({"joins": [{"left": first, "right": second}]}, graph, prefixes):
        return []
    options = []
    for outer, other, reverse in ((first, second, False), (second, first, True)):
        for edge in graph["edges"]:
            if edge.get("kind") == "literal_equality" or len(edge["conditions"]) != 1:
                continue
            condition = edge["conditions"][0]
            # Require FK-to-key direction and a source-backed target resource.
            if (condition["child_source"], condition["child"]) != outer:
                continue
            via = condition["parent_source"]
            if via in {first[0], second[0]} or condition["parent"] != key:
                continue
            middle = edge["to"]
            node = graph["nodes"][middle]
            if (graph["nodes"][edge["from"]]["source"] != outer[0]
                    or node["source"] != via or node["template_columns"] != [key]):
                continue
            # This request is derived from the exact transitive source-key
            # equality, not merely from matching predicate or column names.
            join = {"left": (via, key), "right": other}
            for bridge in literal_join_edges({"joins": [join]}, graph, prefixes):
                if bridge["from"] != middle or graph["nodes"][bridge["to"]]["source"] != other[0]:
                    continue
                # Use the same class as the object target, not a different
                # role coalesced under the same template.
                if bridge["subject_class"] != edge["target_class"]:
                    continue
                legs = (bridge, edge) if reverse else (edge, bridge)
                options.append((legs, middle, via))
    return options


def expand_mixed_source_joins(req, graph, prefixes):
    """Expand only uniquely evidenced mixed paths; keep other joins intact."""
    import copy
    rewritten = copy.deepcopy(req)
    joins, proofs = [], []
    for join in req["joins"]:
        first, second = join["left"], join["right"]
        options = mixed_source_join_witnesses(first, second, graph, prefixes)
        require(len(options) <= 1, "Ambiguous mixed source join: " + repr(join), "ambiguous")
        if not options:
            joins.append(join)
            continue
        legs, middle, via = options[0]
        joins.extend([
            {"left": first, "right": (via, first[1]), "aliases": join["aliases"]},
            {"left": (via, second[1]), "right": second, "aliases": join["aliases"]},
        ])
        proofs.append({
            "original_source_join": join, "intermediate_source": via,
            "intermediate_rdf_node": middle,
            "required_mapping_lines": sorted({
                line for edge in legs for line in edge.get("mapping_lines", [edge["mapping_line"]])
            }),
            "policy": "explicit_object_join_then_direct_literal_equality",
        })
    rewritten["joins"] = joins
    return rewritten, proofs


def expand_shared_parent_joins(req, graph):
    """Two explicit FK-to-key edges converging on the same mapped RDF node.

    Restrict to a third original source with a single-key subject template,
    matching target classes and the exact annotated source column pair.
    This is query planning, not RDF edge or source data construction.
    """
    import copy

    rewritten = copy.deepcopy(req)
    joins, proofs = [], []
    for join in req["joins"]:
        first, second = join["left"], join["right"]
        pair = source_pair(*first, *second)
        if first[0] == second[0] or first[1] != second[1] or any(
                source_pair(c["child_source"], c["child"], c["parent_source"], c["parent"]) == pair
                for e in graph["edges"] for c in e["conditions"]):
            joins.append(join)
            continue
        def incoming(endpoint):
            for edge in graph["edges"]:
                if edge.get("kind") == "literal_equality" or len(edge["conditions"]) != 1:
                    continue
                cond = edge["conditions"][0]
                via = cond["parent_source"]
                target = graph["nodes"][edge["to"]]
                if ((cond["child_source"], cond["child"]) == endpoint
                        and via not in {first[0], second[0]}
                        and cond["parent"] == first[1]
                        and cond["physical_parent_source"] == via
                        and cond["physical_child_source"] == endpoint[0]
                        and graph["nodes"][edge["from"]]["source"] == endpoint[0]
                        and target["source"] == via
                        and target["template_columns"] == [first[1]]):
                    yield edge, via
        options = [(a, b, via) for a, via in incoming(first)
                   for b, other in incoming(second)
                   if via == other and a["to"] == b["to"]
                   and a["target_class"] == b["target_class"]]
        require(len(options) <= 1, "Ambiguous shared parent join: " + repr(join), "ambiguous")
        if not options:
            joins.append(join)
            continue
        a, b, via = options[0]
        joins.extend([{"left": first, "right": (via, first[1]), "aliases": join["aliases"]},
                      {"left": (via, second[1]), "right": second, "aliases": join["aliases"]}])
        proofs.append({"original_source_join": join, "intermediate_source": via,
                       "intermediate_rdf_node": a["to"],
                       "required_mapping_lines": sorted([a["mapping_line"], b["mapping_line"]]),
                       "policy": "two_explicit_joins_to_shared_parent_identity"})
    rewritten["joins"] = joins
    return rewritten, proofs


def expand_verified_shared_key_paths(req, graph, prefixes, source_root, source_format):
    """Compose two explicit original-source joins through one RDF key node.

    RDF direction is irrelevant. The full unfiltered original source
    relations must establish that every joining endpoint key has a unique
    intermediate row. Subject IRIs must preserve their incident join key.
    No source rows are added to RDF or used as answer bindings.
    """
    if source_root is None:
        return req, []
    root = Path(source_root).resolve()
    cache = {}

    def rows(file):
        if file not in cache:
            path = (root / file).resolve()
            if Path(file).name != file or path.parent != root or not path.is_file():
                cache[file] = []
            else:
                with path.open(newline="", encoding="utf-8-sig") as stream:
                    cache[file] = list(csv.DictReader(
                        stream, delimiter=SOURCE_FORMATS[source_format]))
        return cache[file]

    def key_preserving(node, file, key):
        data = rows(file)
        if not data or node["source"] != file or node["physical_sources"] != [file]:
            return False
        observed = {}
        try:
            template = expand_iri_template(node["template"], prefixes)
            for row in data:
                if not row.get(key):
                    return False
                iri = subject_iri({"term_type": "iri", "template": template}, row)
                if iri in observed and observed[iri] != row[key]:
                    return False
                observed[iri] = row[key]
        except (ContractError, ValueError, KeyError):
            return False
        return True

    def incident(endpoint, excluded):
        for edge in graph["edges"]:
            if edge.get("kind") or len(edge["conditions"]) != 1:
                continue
            c = edge["conditions"][0]
            if any(c["physical_" + side + "_source"] != c[side + "_source"]
                   for side in ("child", "parent")):
                continue
            for side, other, origin, middle in (
                    ("child", "parent", edge["from"], edge["to"]),
                    ("parent", "child", edge["to"], edge["from"])):
                if (c[side + "_source"], c[side]) != endpoint:
                    continue
                via, key = c[other + "_source"], c[other]
                if via in excluded:
                    continue
                node = graph["nodes"][middle]
                if (node["template_columns"] != [key]
                        or not key_preserving(node, via, key)
                        or not key_preserving(graph["nodes"][origin], *endpoint)):
                    continue
                yield edge, middle, via, key

    rewritten = deepcopy(req)
    joins, proofs = [], []
    for join in req["joins"]:
        first, second = map(tuple, (join["left"], join["right"]))
        if first[0] == second[0] or any(
                _edge_satisfies(edge, {"kind": "source_join",
                                     "source_pair": [first, second]})
                for edge in graph["edges"]):
            joins.append(join)
            continue
        endpoint_files = {first[0], second[0]}
        left, right = rows(first[0]), rows(second[0])
        if (not left or not right or not all(r.get(first[1]) for r in left)
                or not all(r.get(second[1]) for r in right)):
            joins.append(join)
            continue
        matched = {r[first[1]] for r in left} & {r[second[1]] for r in right}
        options = []
        for a, node, via, key in incident(first, endpoint_files):
            for b, other, other_via, other_key in incident(second, endpoint_files):
                if (node, via, key) != (other, other_via, other_key) or a == b:
                    continue
                index = unique_nonempty_index(rows(via), key)
                if not matched or index is None or not matched <= index.keys():
                    continue
                options.append((a, b, node, via, key))
        require(len(options) <= 1, "Ambiguous verified shared-key path: " + repr(join), "ambiguous")
        if not options:
            joins.append(join)
            continue
        a, b, node, via, key = options[0]
        joins.extend([{"left": first, "right": (via, key), "aliases": join["aliases"]},
                      {"left": (via, key), "right": second, "aliases": join["aliases"]}])
        proofs.append({
            "original_source_join": join, "intermediate_source": via,
            "intermediate_key": key, "intermediate_rdf_node": node,
            "required_mapping_lines": sorted([a["mapping_line"], b["mapping_line"]]),
            "checked_endpoint_rows": [len(left), len(right)],
            "checked_intermediate_rows": len(rows(via)),
            "covered_join_keys": len(matched),
            "policy": "two_explicit_joins_full_snapshot_shared_key_v1",
        })
    rewritten["joins"] = joins
    return rewritten, proofs


def shared_key_template_bridge(graph, first_node, second_node, key, prefixes,
                               first_edge, second_edge):
    """Prove co-reference between original-source representations of one key.

    Both endpoints must use the same expanded single-variable IRI template
    and the same asserted class on their respective real relationship edges.
    A template is a deterministic RDF term constructor, so equal source keys
    mint the same RDF term. No complete source coverage is assumed: only
    actual graph bindings through both relationships count as answers.
    """
    if first_node == second_node or first_edge.get("kind") or second_edge.get("kind"):
        return None
    a, b = graph["nodes"][first_node], graph["nodes"][second_node]
    if (a["source"] == b["source"] or a["physical_sources"] != [a["source"]]
            or b["physical_sources"] != [b["source"]]
            or a["template_columns"] != [key] or b["template_columns"] != [key]
            or shared.TEMPLATE.findall(a["template"]) != [key]
            or shared.TEMPLATE.findall(b["template"]) != [key]):
        return None
    def endpoint_class(edge, node):
        if edge["from"] == node:
            return edge["subject_class"]
        if edge["to"] == node:
            return edge["target_class"]
        return None
    cls = endpoint_class(first_edge, first_node)
    if not cls or cls != endpoint_class(second_edge, second_node):
        return None
    if cls not in a["classes"] or cls not in b["classes"]:
        return None
    try:
        ta = expand_iri_template(a["template"], prefixes)
        tb = expand_iri_template(b["template"], prefixes)
        if ta != tb:
            return None
        # Reject malformed or non-IRI template constructors.
        subject_iri({"term_type": "iri", "template": ta}, {key: "witness"})
    except (ValueError, ContractError):
        return None
    lines = sorted({first_edge["mapping_line"], second_edge["mapping_line"]})
    return {
        "kind": "cross_source_template_coreference",
        "from": first_node, "to": second_node,
        "subject_class": cls, "target_class": cls,
        "mapping_line": lines[0], "mapping_lines": lines,
        "template": ta, "key_column": key,
        "policy": "identical_single_key_iri_constructor_and_relationship_class_v1",
        "conditions": [{
            "child_source": a["source"], "child": key,
            "parent_source": b["source"], "parent": key,
            "physical_child_source": a["source"],
            "physical_parent_source": b["source"],
        }],
    }


def original_key_edge(edge, first, second):
    """Check a directed original-source key conjunct, retaining all others."""
    if edge.get("kind"):
        return False
    c = matching_join_condition(edge["conditions"], first, second)
    return bool(c and c["physical_child_source"] == first[0]
                and c["physical_parent_source"] == second[0])


def expand_cross_source_template_joins(req, graph, prefixes):
    """Replace a missing equality with two real edges and a shared IRI witness.

    Pattern: outer FK -> keyed resource A, resource B -> (or <-) record
    carrier in the other original table. A and B have identical constructors.
    Existing direct/composed witnesses take precedence. Both object edges
    and the co-reference must be selected; the bridge emits no RDF triple.
    """
    rewritten = deepcopy(req)
    joins, proofs, bridges = [], [], []
    required = list(rewritten.get("required_mapping_edges", []))
    real_edges = [e for e in graph["edges"] if not e.get("kind")]
    for join in req["joins"]:
        first, second = map(tuple, (join["left"], join["right"]))
        obligation = {"kind": "source_join",
                      "source_pair": [list(x) for x in sorted(source_pair(*first, *second))]}
        if (first[0] == second[0] or first[1] != second[1]
                or any(_edge_satisfies(e, obligation) for e in graph["edges"])):
            joins.append(join)
            continue
        key = first[1]
        options = []
        for outer, other in ((first, second), (second, first)):
            for a in real_edges:
                left = graph["nodes"][a["to"]]
                via = (left["source"], key)
                if (via[0] in {outer[0], other[0]}
                        or graph["nodes"][a["from"]]["source"] != outer[0]
                        or not original_key_edge(a, outer, via)):
                    continue
                for b in real_edges:
                    # Both ends of the second relationship originate in
                    # the other table; one is its key resource, the other
                    # a distinct record carrier with a more specific key.
                    if not original_key_edge(b, other, other):
                        continue
                    for alias, carrier in ((b["from"], b["to"]), (b["to"], b["from"])):
                        n = graph["nodes"][carrier]
                        if (n["source"] != other[0]
                                or n["physical_sources"] != [other[0]]
                                or not {key} < set(n["template_columns"])):
                            continue
                        bridge = shared_key_template_bridge(
                            graph, a["to"], alias, key, prefixes, a, b)
                        if bridge is not None:
                            options.append((a, b, bridge, via, outer, other))
        require(len(options) <= 1, "Ambiguous shared-template source join: " + repr(join), "ambiguous")
        if not options:
            joins.append(join)
            continue
        a, b, bridge, via, outer, other = options[0]
        joins.extend([
            {"left": outer, "right": via, "aliases": join["aliases"]},
            {"left": via, "right": other, "aliases": join["aliases"]},
        ])
        for edge in (a, b, bridge):
            required.append({"kind": edge.get("kind", "object"),
                             **{k: edge[k] for k in ("from", "to", "mapping_line")}})
        bridges.append(bridge)
        proofs.append({
            "original_source_join": join, "intermediate_source": via[0],
            "required_mapping_lines": sorted({a["mapping_line"], b["mapping_line"]}),
            "bridge": bridge, "policy": bridge["policy"],
        })
    rewritten["joins"] = joins
    rewritten["required_mapping_edges"] = required
    rewritten["cross_source_template_proofs"] = proofs
    return rewritten, bridges


def fk_template_edges(req: dict, graph: dict, roles: dict,
                      records: dict[str, list[dict]]) -> list[dict]:
    """Prove single-column FK/PK template co-reference on original sources.

    This deliberately supports only a parent identity carrier and a structural
    FK-carrier mapping whose outgoing relation identifies a unique child row
    in the same source. No same-class-only or observed-value-only merging.
    Edges are planning witnesses, not materialized RDF properties.
    """
    result = []
    explicit_pairs = {
        source_pair(c["child_source"], c["child"],
                    c["parent_source"], c["parent"])
        for edge in graph["edges"] for c in edge["conditions"]
    }

    def template_shape(node, column):
        template = node["template"]
        if shared.TEMPLATE.findall(template) != [column]:
            return None
        shape = shared.TEMPLATE.sub("", template)
        if "{" in shape or "}" in shape:
            return None
        match = shared.TEMPLATE.search(template)
        return template[:match.start()], template[match.end():]

    def render(node, column, keys):
        return {key: subject_iri(
            {"term_type": "iri", "template": node["template"]},
            {column: key}) for key in keys}

    for join in req["joins"]:
        first, second = join["left"], join["right"]
        if first[0] == second[0] or source_pair(*first, *second) in explicit_pairs:
            continue
        candidates = []
        # The source annotation is an equality, not a directional FK claim.
        # Infer direction only when one endpoint is a declared identity role.
        for child, parent, child_alias, parent_alias in (
                (first, second, *join["aliases"]),
                (second, first, *reversed(join["aliases"]))):
            parents = {
                roles[label] for label, spec in req["roles"].items()
                if spec["source"] == parent_alias
                and spec["identity_columns"] == [parent[1]]
            }
            child_rows, parent_rows = records.get(child_alias, []), records.get(parent_alias, [])
            if len(parents) != 1 or not child_rows or not parent_rows:
                continue
            parent_id = next(iter(parents))
            parent_node = graph["nodes"][parent_id]
            if parent_node["source"] != parent[0] or parent_node["physical_sources"] != [parent[0]]:
                continue
            parent_shape = template_shape(parent_node, parent[1])
            if parent_shape is None:
                continue
            identity_rows = [
                row for row in parent_node["direct_rows"]
                if _source_preserving_literal(row, parent)
            ]
            if not identity_rows:
                continue
            pkeys = [row.get(parent[1]) for row in parent_rows]
            ckeys = [row.get(child[1]) for row in child_rows]
            if (not all(pkeys) or not all(ckeys)
                    or len(pkeys) != len(set(pkeys))
                    or not set(ckeys) <= set(pkeys)):
                continue
            for child_id, child_node in graph["nodes"].items():
                if (child_node["source"] != child[0]
                        or child_node["physical_sources"] != [child[0]]
                        or template_shape(child_node, child[1]) != parent_shape
                        or child_node["direct_rows"]):
                    continue
                common_classes = set(child_node["classes"]) & set(parent_node["classes"])
                if len(common_classes) != 1:
                    continue
                common_class = next(iter(common_classes))
                # Prove the structural relation retains the originating child
                # row rather than grouping all child rows by the parent FK.
                carriers = []
                for edge in graph["edges"]:
                    if (edge["from"] != child_id or edge.get("kind")
                            or edge["subject_class"] != common_class
                            or len(edge["conditions"]) != 1):
                        continue
                    condition = edge["conditions"][0]
                    target = graph["nodes"][edge["to"]]
                    key = condition["child"]
                    if (condition["physical_child_source"] != child[0]
                            or condition["physical_parent_source"] != child[0]
                            or condition["parent"] != key or key == child[1]
                            or target["physical_sources"] != [child[0]]
                            or template_shape(target, key) is None):
                        continue
                    row_keys = [row.get(key) for row in child_rows]
                    if not all(row_keys) or len(row_keys) != len(set(row_keys)):
                        continue
                    carriers.append(edge["mapping_line"])
                if not carriers:
                    continue
                try:
                    p_iris = render(parent_node, parent[1], set(pkeys))
                    c_iris = render(child_node, child[1], set(ckeys))
                except ContractError:
                    continue
                if (len(set(p_iris.values())) != len(p_iris)
                        or any(p_iris[key] != iri for key, iri in c_iris.items())):
                    continue
                lines = sorted({row["_line"] for row in identity_rows} | set(carriers))
                candidates.append({
                    "kind": "fk_template_coreference",
                    "from": child_id, "to": parent_id,
                    "subject_class": common_class, "target_class": common_class,
                    "mapping_line": min(lines), "mapping_lines": lines,
                    "required_carrier_lines": sorted(set(carriers)),
                    "witness_origin": "declared source equality + identical IRI template shape + unique parent and child-row keys",
                    "parent_template": parent_node["template"],
                    "child_template": child_node["template"],
                    "parent_key_count": len(pkeys),
                    "child_row_count": len(ckeys),
                    "conditions": [{
                        "child_source": child[0], "child": child[1],
                        "parent_source": parent[0], "parent": parent[1],
                        "physical_child_source": child[0],
                        "physical_parent_source": parent[0],
                    }],
                })
        require(len(candidates) <= 1,
                f"Ambiguous FK-template co-reference for {first} = {second}", "ambiguous")
        result.extend(candidates)
    return result


def observed_explicit_binding_relation(rdf_graph, graph, edges, ordered_nodes,
                                       snapshots, prefixes):
    """Align the complete observed binding relation of a small explicit RDF path.

    All nodes must have collision-free original-source templates and one class.
    Compare whole unfiltered source-identity tuples, including intermediates,
    not gold CQ answers or counts. No RDF edges or bindings are manufactured.
    Return None on missing, unaligned, unsupported or excessive evidence.
    """
    from rdflib import URIRef
    from rdflib.namespace import RDF

    if (not edges or len(set(ordered_nodes)) != len(ordered_nodes)
            or set(ordered_nodes) != {n for e in edges for n in (e["from"], e["to"])}
            or len(edges) > 10):
        return None
    nodes, lookups, signature = graph["nodes"], {}, []
    for nid in ordered_nodes:
        node = nodes[nid]
        file = node["source"]
        keys = node["template_columns"]
        if (node["physical_sources"] != [file] or not keys
                or len(node["classes"]) != 1 or file not in snapshots):
            return None
        try:
            lookup, suppressed = shared.verified_template_identity_lookup(
                snapshots[file], expand_iri_template(node["template"], prefixes), keys)
        except (shared.QueryPlanError, ContractError, KeyError, ValueError):
            return None
        if suppressed:
            return None
        lookups[nid] = lookup
        signature.append((file, tuple(keys)))

    relations = []
    for edge in edges:
        if edge.get("kind") or len(edge["conditions"]) != 1:
            return None
        origin, target = edge["from"], edge["to"]
        c = edge["conditions"][0]
        if (origin == target or c["child_source"] != nodes[origin]["source"]
                or c["parent_source"] != nodes[target]["source"]
                or c["physical_child_source"] != c["child_source"]
                or c["physical_parent_source"] != c["parent_source"]
                or nodes[origin]["classes"] != [edge["subject_class"]]
                or nodes[target]["classes"] != [edge["target_class"]]):
            return None
        pairs = set()
        for s, o in rdf_graph.subject_objects(URIRef(edge["predicate"])):
            if ((s, RDF.type, URIRef(edge["subject_class"])) not in rdf_graph
                    or (o, RDF.type, URIRef(edge["target_class"])) not in rdf_graph):
                continue
            if (not isinstance(s, URIRef) or not isinstance(o, URIRef)
                    or str(s) not in lookups[origin] or str(o) not in lookups[target]):
                return None
            pairs.add((s, o))
            if len(pairs) > 50000:
                return None
        if not pairs:
            return None
        relations.append((origin, target, pairs))

    # Natural join on the actual RDF terms, never on a reconstructed source FK.
    origin, target, pairs = relations.pop(0)
    bindings = [{origin: s, target: o} for s, o in pairs]
    reached = {origin, target}
    while relations:
        index = next((i for i, (a, b, _) in enumerate(relations)
                      if {a, b} & reached), None)
        if index is None:
            return None
        origin, target, pairs = relations.pop(index)
        pair_index = {}
        pivot = origin if origin in reached else target
        for s, o in pairs:
            row = {origin: s, target: o}
            pair_index.setdefault(row[pivot], []).append(row)
        updated = []
        for binding in bindings:
            for row in pair_index.get(binding[pivot], []):
                if all(binding[n] == row[n] for n in binding.keys() & row.keys()):
                    updated.append({**binding, **row})
                    if len(updated) > 50000:
                        return None
        if not updated:
            return None
        bindings = updated
        reached.update((origin, target))
    aligned = frozenset(tuple(lookups[n][str(row[n])] for n in ordered_nodes)
                        for row in bindings)
    return (tuple(signature), aligned) if aligned else None


def verified_observed_record_attachment(rdf, graph, left, right, snapshots, prefixes):
    """Prove different RDF anchors can be joined on the complete record key.

    Equal endpoint projections alone do not justify substituting a path
    within a larger query with filters or other attachments. For distinct
    anchors, require a chain of actual full-key, same-original-record
    mappings with complete observed one-to-one identity relations.
    """
    if left == right:
        return True
    nodes = graph["nodes"]
    first, second = nodes[left], nodes[right]
    file = first["source"]
    keys = first["template_columns"]
    if (second["source"] != file or first["physical_sources"] != [file]
            or second["physical_sources"] != [file]
            or len(keys) != 1 or second["template_columns"] != keys):
        return False
    key = keys[0]
    index = unique_nonempty_index(snapshots.get(file, []), key)
    if index is None:
        return False
    expected = frozenset(((k,), (k,)) for k in index)
    reached = {left}
    pending = deque([left])
    while pending:
        node = pending.popleft()
        for edge in graph["edges"]:
            if (edge.get("kind") or len(edge["conditions"]) != 1
                    or node not in (edge["from"], edge["to"])):
                continue
            other = edge["to"] if edge["from"] == node else edge["from"]
            if other in reached:
                continue
            target = nodes[other]
            c = edge["conditions"][0]
            if (target["source"] != file or target["physical_sources"] != [file]
                    or target["template_columns"] != keys
                    or c["child_source"] != file or c["parent_source"] != file
                    or c["physical_child_source"] != file or c["physical_parent_source"] != file
                    or c["child"] != key or c["parent"] != key):
                continue
            observed = observed_explicit_binding_relation(
                rdf, graph, [edge], [node, other], snapshots, prefixes)
            if observed is None or observed[1] != expected:
                continue
            if other == right:
                return True
            reached.add(other)
            pending.append(other)
    return False


def original_snapshots(req, records):
    """Reject inconsistent aliases of one original relation."""
    snapshots = {}
    for alias, table in req["tables"].items():
        if alias not in records:
            continue
        file, rows = table["file"], records[alias]
        if file in snapshots and snapshots[file] != rows:
            return None
        snapshots[file] = rows
    return snapshots


def observed_equivalent_identity_plans(req, graph, roles, edges, alternative_graph,
                                       alternative_roles, alternative_edges,
                                       template_proofs, source_records, prefixes,
                                       observed_graph_file):
    """Resolve competing direct identity plans only for unfiltered DISTINCT roles.

    Each candidate must witness every original source join directly and project
    all participating RDF nodes using exact source identity templates. This is
    equivalence of observed source relations, not equivalence of RDF classes.
    """
    if (observed_graph_file is None or not req["distinct"] or req["aggregate"]
            or req["conditions"] or req["values"] or req["order_by"]
            or set(req["select"]) != set(req["roles"])
            or len(edges) != len(req["joins"])
            or len(alternative_edges) != len(req["joins"])):
        return None
    if not all(roles[r] in template_proofs.get(r, {})
               and alternative_roles[r] in template_proofs.get(r, {})
               for r in roles if roles[r] != alternative_roles[r]):
        return None
    snapshots = original_snapshots(req, source_records or {})
    if snapshots is None:
        return None

    def eligible(candidate_graph, candidate_roles, candidate_edges):
        for role, nid in candidate_roles.items():
            spec = req["roles"][role]
            node = candidate_graph["nodes"][nid]
            if (node["source"] != req["tables"][spec["source"]]["file"]
                    or set(node["template_columns"]) != set(spec["identity_columns"])):
                return False
        for join in req["joins"]:
            obligation = {"kind": "source_join",
                          "source_pair": [join["left"], join["right"]]}
            # Only exact original pairs; no inferred, substituted or composed
            # join witnesses are admitted by this direct-role rule.
            if not any(len(e["conditions"]) == 1
                       and source_pair(e["conditions"][0]["child_source"],
                                       e["conditions"][0]["child"],
                                       e["conditions"][0]["parent_source"],
                                       e["conditions"][0]["parent"])
                       == frozenset(map(tuple, obligation["source_pair"]))
                       for e in candidate_edges):
                return False
        return True

    if not (eligible(graph, roles, edges)
            and eligible(alternative_graph, alternative_roles, alternative_edges)):
        return None
    rdf = shared.load_graph(str(observed_graph_file))
    first = observed_explicit_binding_relation(
        rdf, graph, edges, [roles[r] for r in req["select"]], snapshots, prefixes)
    second = observed_explicit_binding_relation(
        rdf, alternative_graph, alternative_edges,
        [alternative_roles[r] for r in req["select"]], snapshots, prefixes)
    if first is None or first != second:
        return None
    return {"policy": "equal_observed_full_direct_identity_relation_v1",
            "observed_binding_count": len(first[1]),
            "alternative_roles": alternative_roles,
            "selected_mapping_lines": sorted(e["mapping_line"] for e in edges),
            "alternative_mapping_lines": sorted(e["mapping_line"] for e in alternative_edges)}


def expand_verified_fk_paths(req, graph, roles, records, source_root, source_format,
                             *, prefixes=None, observed_graph_file=None):
    """Replace a missing source join with a verified FK-to-intermediate path.

    The intermediate table must be an original source, not a reference graph
    or a prepared answer file. The child row has a unique mapped single-key
    identity. Its mapped FK resolves to one intermediate row, and the
    intermediate FK equals the original annotated join column on every child
    row. The second leg is either an explicit object mapping in either RDF
    direction or the established GTFS template co-reference carrier proof.
    All constituent mapping edges must be selected, not merely reachable.
    """
    import copy

    rewritten = copy.deepcopy(req)
    if source_root is None or not records:
        return rewritten, [], []
    source_root = Path(source_root).resolve()
    joins, proofs, new_edges = [], [], []
    files = {table["file"] for table in req["tables"].values()}
    original_edges = [e for e in graph["edges"] if not e.get("kind")]
    cache = {}

    def intermediate_rows(file):
        if file not in cache:
            path = (source_root / file).resolve()
            if Path(file).name != file or path.parent != source_root or not path.is_file():
                cache[file] = []
            else:
                with path.open(newline="", encoding="utf-8-sig") as stream:
                    cache[file] = list(csv.DictReader(
                        stream, delimiter=SOURCE_FORMATS[source_format]))
        return cache[file]


    def injective_iris(node, key, index):
        try:
            iris = [subject_iri({"term_type": "iri", "template": node["template"]},
                                {key: value}) for value in index]
        except ContractError:
            return False
        return len(iris) == len(set(iris))

    def edge_identity(edge):
        return {k: edge[k] for k in ("from", "to", "mapping_line")} | {
            "kind": edge.get("kind", "object")}

    required_edges = []
    for join in req["joins"]:
        first, second = join["left"], join["right"]
        obligation = {"kind": "source_join",
                      "source_pair": [list(x) for x in (first, second)]}
        if any(_edge_satisfies(e, obligation) for e in graph["edges"]):
            joins.append(join)
            continue
        if first[0] == second[0]:
            joins.append(join)
            continue
        options = []
        for child, parent, child_alias, parent_alias in (
                (first, second, *join["aliases"]),
                (second, first, *reversed(join["aliases"]))):
            child_rows, parent_rows = records.get(child_alias, []), records.get(parent_alias, [])
            parent_index = unique_nonempty_index(parent_rows, parent[1])
            if not child_rows or parent_index is None:
                continue
            # A parent role need not be projected or declared in the CQ.
            # Identify the parent by its exact source key and a direct
            # lexical identity mapping, not by an ontology label.
            declared = {roles[label] for label, spec in req["roles"].items()
                        if spec["source"] == parent_alias}
            parent_nodes = [
                node_id for node_id, node in graph["nodes"].items()
                if node["source"] == parent[0]
                and node["physical_sources"] == [parent[0]]
                and node["template_columns"] == [parent[1]]
                and any(_source_preserving_literal(row, parent)
                        for row in node["direct_rows"])
                and (not declared or node_id in declared)
            ]
            # Explicit paths need no redundant literal of the parent key.
            # The same-source template, full unique key index and compiler-
            # compatible rendering establish the identity correspondence.
            explicit_parent_nodes = [
                node_id for node_id, node in graph["nodes"].items()
                if node["source"] == parent[0]
                and node["physical_sources"] == [parent[0]]
                and node["template_columns"] == [parent[1]]
                and injective_iris(node, parent[1], parent_index)
                and (not declared or node_id in declared)
            ]
            if not parent_nodes and not explicit_parent_nodes:
                continue
            for edge in original_edges:
                if len(edge["conditions"]) != 1:
                    continue
                cond = edge["conditions"][0]
                via, via_key = cond["parent_source"], cond["parent"]
                child_fk = cond["child"]
                origin, middle = graph["nodes"][edge["from"]], graph["nodes"][edge["to"]]
                if (cond["child_source"] != child[0] or child_fk == child[1]
                        or via in files or cond["physical_child_source"] != child[0]
                        or cond["physical_parent_source"] != via
                        or origin["source"] != child[0]
                        or origin["physical_sources"] != [child[0]]
                        or len(origin["template_columns"]) != 1
                        or middle["source"] != via or middle["physical_sources"] != [via]
                        or middle["template_columns"] != [via_key]):
                    continue
                origin_key = origin["template_columns"][0]
                child_index = unique_nonempty_index(child_rows, origin_key)
                if child_index is None or not injective_iris(origin, origin_key, child_index):
                    continue
                via_rows = intermediate_rows(via)
                via_index = unique_nonempty_index(via_rows, via_key)
                if via_index is None or not injective_iris(middle, via_key, via_index):
                    continue
                # Existing FK -> unique intermediate key is the first leg.
                # A second object mapping may point from intermediate to
                # parent OR from parent to intermediate. RDF direction is
                # independent of source key ownership.
                for second_edge in original_edges:
                    if len(second_edge["conditions"]) != 1:
                        continue
                    sc = second_edge["conditions"][0]
                    if second_edge["from"] == edge["to"]:
                        target, via_side, parent_side = second_edge["to"], "child", "parent"
                    elif second_edge["to"] == edge["to"]:
                        target, via_side, parent_side = second_edge["from"], "parent", "child"
                    else:
                        continue
                    via_fk = sc[via_side]
                    if (target not in explicit_parent_nodes
                            or sc[f"{via_side}_source"] != via
                            or sc[f"physical_{via_side}_source"] != via
                            or sc[f"{parent_side}_source"] != parent[0]
                            or sc[f"physical_{parent_side}_source"] != parent[0]
                            or sc[parent_side] != parent[1]
                            or via_fk == via_key):
                        continue
                    # Both referenced key columns are unique in their source
                    # tables. Check every original child row, before filtering,
                    # so this is a source-relation proof, not an answer match.
                    if not verified_fk_agreement(child_rows, child[1], child_fk, via_index,
                                                 via_fk, parent_index):
                        continue
                    via_alias = "__verified_fk_intermediate__"
                    require(via_alias not in req["tables"], "Reserved intermediate alias collision")
                    leg = {"left": (child[0], child_fk), "right": (via, via_key),
                           "aliases": (child_alias, via_alias)}
                    synthetic_join = {"left": (via, via_fk), "right": parent,
                                      "aliases": (via_alias, parent_alias)}
                    options.append((leg, synthetic_join, edge, second_edge, None, via, via_fk,
                                    len(child_rows), len(via_rows)))

                for carrier in original_edges:
                    if (carrier["to"] != edge["to"] or carrier["from"] == edge["from"]
                            or carrier["target_class"] != edge["target_class"]
                            or len(carrier["conditions"]) != 1):
                        continue
                    carrier_cond = carrier["conditions"][0]
                    carrier_node = graph["nodes"][carrier["from"]]
                    if (carrier_node["source"] != via
                            or len(carrier_node["template_columns"]) != 1
                            or carrier_cond["child_source"] != via
                            or carrier_cond["parent_source"] != via
                            or carrier_cond["child"] != via_key
                            or carrier_cond["parent"] != via_key):
                        continue
                    via_fk = carrier_node["template_columns"][0]
                    if via_fk == via_key:
                        continue
                    # Check the whole original child relation, not the
                    # filtered CQ answers or observed candidate RDF.
                    if not verified_fk_agreement(child_rows, child[1], child_fk, via_index,
                                                 via_fk, parent_index):
                        continue
                    via_alias = "__verified_fk_intermediate__"
                    require(via_alias not in req["tables"], "Reserved intermediate alias collision")
                    synthetic_join = {
                        "left": (via, via_fk), "right": parent,
                        "aliases": (via_alias, parent_alias),
                    }
                    for parent_node in parent_nodes:
                        synthetic = {"joins": [synthetic_join], "roles": {
                            "verified_parent": {"source": parent_alias,
                                                "identity_columns": [parent[1]]}}}
                        # Reuse the same strict structural co-reference proof
                        # as a direct annotated FK/PK join.
                        co_refs = fk_template_edges(
                            synthetic, graph, {"verified_parent": parent_node},
                            {via_alias: via_rows, parent_alias: parent_rows})
                        for co_ref in co_refs:
                            if (co_ref["from"] != carrier["from"]
                                    or carrier["mapping_line"] not in co_ref["required_carrier_lines"]):
                                continue
                            leg = {"left": (child[0], child_fk), "right": (via, via_key),
                                   "aliases": (child_alias, via_alias)}
                            options.append((leg, synthetic_join, edge, carrier, co_ref, via, via_fk,
                                            len(child_rows), len(via_rows)))
        observed_equivalence = None
        if (len(options) > 1 and observed_graph_file is not None
                and req.get("distinct") and all(option[4] is None for option in options)):
            # Every option already passed full-source FK agreement. Compare
            # the observed child/intermediate/parent relation, not the CQ
            # projection or gold answers. Keep old ambiguity if any differ.
            snapshots = original_snapshots(req, records)
            rdf = shared.load_graph(str(observed_graph_file))
            signatures, anchors = [], []
            if snapshots is not None:
                for leg_, join_, first_edge, second_edge, _, via_, _, _, _ in options:
                    rows_ = dict(snapshots)
                    rows_[via_] = intermediate_rows(via_)
                    middle = first_edge["to"]
                    parent_node = (second_edge["from"] if second_edge["to"] == middle
                                   else second_edge["to"])
                    anchors.append(([first_edge["from"], middle, parent_node], rows_))
                    signatures.append(observed_explicit_binding_relation(
                        rdf, graph, [first_edge, second_edge],
                        anchors[-1][0], rows_, prefixes or {}))
            if (signatures and signatures[0] is not None
                    and all(s == signatures[0] for s in signatures)
                    and all(verified_observed_record_attachment(
                        rdf, graph, a, b, anchors[0][1], prefixes or {})
                        for candidate, _ in anchors[1:]
                        for a, b in zip(anchors[0][0], candidate))):
                options.sort(key=lambda o: (o[2]["mapping_line"], o[3]["mapping_line"],
                                            o[2]["from"], o[3]["to"]))
                observed_equivalence = {
                    "policy": "equal_observed_full_explicit_fk_path_relation_v2",
                    "distinct_anchors_require_complete_record_attachment": True,
                    "observed_binding_count": len(signatures[0][1]),
                    "alternatives": [[o[2]["mapping_line"], o[3]["mapping_line"]]
                                     for o in options],
                    "selected_mapping_lines": [options[0][2]["mapping_line"],
                                               options[0][3]["mapping_line"]],
                }
                options = options[:1]
        require(len(options) <= 1, "Ambiguous verified FK path: " + repr(join), "ambiguous")
        if not options:
            joins.append(join)
            continue
        leg, synthetic_join, edge, carrier, co_ref, via, via_fk, n_child, n_via = options[0]
        joins.extend([leg, synthetic_join])
        if co_ref is not None:
            new_edges.append(co_ref)
        identities = [edge_identity(e) for e in (edge, carrier, co_ref) if e is not None]
        required_edges.extend(identities)
        proofs.append({
            "original_source_join": join,
            "intermediate_source": via,
            "intermediate_fk": via_fk,
            "derived_source_joins": [leg, synthetic_join],
            "checked_child_rows": n_child,
            "checked_intermediate_rows": n_via,
            "required_edges": identities,
            **({"observed_equivalence": observed_equivalence} if observed_equivalence else {}),
            "policy": ("unique_intermediate_key_and_full_source_fk_agreement"
                       if co_ref is not None else "explicit_two_edge_full_source_fk_agreement_v1"),
        })
    rewritten["joins"] = joins
    rewritten["required_mapping_edges"] = required_edges
    return rewritten, proofs, new_edges


def _required_edge_witnesses(req: dict) -> list[dict]:
    """Describe *source-provenance* obligations independently of RDF predicates.

    A source join must be represented by a mapping edge with the exact
    source-column pair. Two nested identities from the same source must retain
    an explicit equality for each shared parent identity key.
    """
    obligations: dict[tuple, dict] = {}
    for join in req["joins"]:
        pair = tuple(sorted(source_pair(*join["left"], *join["right"])))
        key = ("source_join", pair)
        obligations[key] = {"kind": "source_join", "source_pair": [list(x) for x in pair]}

    items = list(req["roles"].items())
    for i, (_, first) in enumerate(items):
        for _, second in items[i + 1:]:
            if first["source"] != second["source"]:
                continue
            first_keys, second_keys = (
                set(first["identity_columns"]), set(second["identity_columns"]))
            if not (first_keys < second_keys or second_keys < first_keys):
                continue
            file = req["tables"][first["source"]]["file"]
            for column in sorted(first_keys & second_keys):
                key = ("nested_identity", file, column)
                obligations[key] = {
                    "kind": "nested_identity", "source": file, "column": column,
                }
    for edge in req.get("required_mapping_edges", []):
        key = ("mapping_edge", edge["kind"], edge["from"], edge["to"], edge["mapping_line"])
        obligations[key] = {"kind": "mapping_edge", "edge": edge}
    return list(obligations.values())


def add_snapshot_equivalent_join_witnesses(req, graph, records):
    """Annotate actual object edges with verified lexical column substitution.

    A single endpoint may use a different original source column only when
    every row of that source has identical, nonblank lexical values in both
    columns. This is a snapshot-specific pragmatic witness, not a schema
    equivalence axiom. Do not change the original mapping, join condition,
    gold oracle, RDF graph or answer projection.
    """
    for join in req["joins"]:
        first, second = map(tuple, (join["left"], join["right"]))
        if first[0] == second[0]:
            continue
        obligation = {"kind": "source_join",
                      "source_pair": [list(x) for x in sorted(source_pair(*first, *second))]}
        if any(_edge_satisfies(edge, obligation) for edge in graph["edges"]):
            continue
        for edge in graph["edges"]:
            if edge.get("kind") or len(edge["conditions"]) != 1:
                continue
            c = edge["conditions"][0]
            if (c["physical_child_source"] != c["child_source"]
                    or c["physical_parent_source"] != c["parent_source"]):
                continue
            actual = ((c["child_source"], c["child"]),
                      (c["parent_source"], c["parent"]))
            if graph["nodes"][edge["from"]]["source"] != actual[0][0] or (
                    graph["nodes"][edge["to"]]["source"] != actual[1][0]):
                continue
            for expected, aliases in (
                    ((first, second), join["aliases"]),
                    ((second, first), tuple(reversed(join["aliases"])))):
                if [x[0] for x in actual] != [x[0] for x in expected]:
                    continue
                differing = [i for i in range(2) if actual[i] != expected[i]]
                if len(differing) != 1:
                    continue
                i = differing[0]
                original_col, candidate_col = expected[i][1], actual[i][1]
                alias = aliases[i]
                if req["tables"][alias]["file"] != expected[i][0]:
                    continue
                snapshot = records.get(alias, [])
                proof = lexical_column_equivalence(snapshot, original_col, candidate_col)
                if proof is None:
                    continue
                edge.setdefault("snapshot_equivalent_join_witnesses", []).append({
                    **proof,
                    "source_pair": obligation["source_pair"],
                    "actual_source_pair": [list(x) for x in actual],
                    "substituted_source": expected[i][0],
                    "mapping_line": edge["mapping_line"],
                })


def _edge_satisfies(edge: dict, obligation: dict) -> bool:
    if obligation["kind"] == "source_join":
        requested = frozenset(tuple(x) for x in obligation["source_pair"])
        if any(frozenset(tuple(x) for x in proof["source_pair"]) == requested
               for proof in edge.get("snapshot_equivalent_join_witnesses", [])):
            return True
    if obligation["kind"] == "mapping_edge":
        expected = obligation["edge"]
        return (edge.get("kind", "object") == expected["kind"]
                and all(edge[k] == expected[k] for k in ("from", "to", "mapping_line")))
    for condition in edge["conditions"]:
        if obligation["kind"] == "source_join":
            if (source_pair(condition["child_source"], condition["child"],
                            condition["parent_source"], condition["parent"])
                    == frozenset(tuple(x) for x in obligation["source_pair"])):
                return True
        elif obligation["kind"] == "nested_identity":
            if (condition["child_source"] == condition["parent_source"]
                    == obligation["source"]
                    and condition["child"] == condition["parent"]
                    == obligation["column"]):
                return True
    return False


def expand_declared_composed_joins(
    req: dict, graph: dict, manifest: Path | None
) -> tuple[dict, list[dict]]:
    """Replace an indirect source join only with a documented two-edge path.

    A declared union_distinct_sorted source, two genuine BLINKG source-key
    edges, and their shared RDF intermediate node are all required.
    Candidate ontology names are never used to manufacture relationships.
    """
    import copy

    rewritten = copy.deepcopy(req)
    if manifest is None:
        return rewritten, []
    operations = json.loads(Path(manifest).read_text(encoding="utf-8")).get(
        "operations", [])
    new_joins = []
    proofs = []
    for join in req["joins"]:
        first, second = join["left"], join["right"]
        original_pair = source_pair(*first, *second)
        if any(
            source_pair(c["child_source"], c["child"],
                        c["parent_source"], c["parent"]) == original_pair
            for edge in graph["edges"] for c in edge["conditions"]
        ):
            new_joins.append(join)
            continue
        candidates = []
        if first[1] == second[1]:
            for op in operations:
                if (op.get("operation") != "union_distinct_sorted"
                        or op.get("column") != first[1]
                        or not op.get("output")):
                    continue
                via = Path(op["output"]).name
                sources = {Path(p).name for p in op.get("inputs", [])}
                if second[0] not in sources and first[0] not in sources:
                    continue
                first_pair = source_pair(*first, via, first[1])
                second_pair = source_pair(via, second[1], *second)
                first_edges = [
                    edge for edge in graph["edges"]
                    if any(source_pair(c["child_source"], c["child"],
                                       c["parent_source"], c["parent"]) ==
                           first_pair for c in edge["conditions"])
                ]
                second_edges = [
                    edge for edge in graph["edges"]
                    if any(source_pair(c["child_source"], c["child"],
                                       c["parent_source"], c["parent"]) ==
                           second_pair for c in edge["conditions"])
                ]
                for edge_a in first_edges:
                    for edge_b in second_edges:
                        shared_nodes = [
                            node for node in (
                                {edge_a["from"], edge_a["to"]}
                                & {edge_b["from"], edge_b["to"]}
                            )
                            if graph["nodes"][node]["source"] == via
                        ]
                        if len(shared_nodes) == 1:
                            candidates.append(
                                (edge_a, edge_b, shared_nodes[0], via))
        require(len(candidates) <= 1,
                "Ambiguous composed mapping witnesses for " + repr(join),
                "ambiguous")
        if not candidates:
            new_joins.append(join)
            continue
        edge_a, edge_b, middle, via = candidates[0]
        new_joins.extend([
            {"left": first, "right": (via, first[1]),
             "aliases": join["aliases"]},
            {"left": (via, second[1]), "right": second,
             "aliases": join["aliases"]},
        ])
        proofs.append({
            "original_source_join": join,
            "prepared_source": via,
            "operation": "union_distinct_sorted",
            "intermediate_rdf_node": middle,
            "required_mapping_lines": [
                edge_a["mapping_line"], edge_b["mapping_line"]
            ],
            "policy": "two_mapping_edges_with_declared_union_intermediate",
        })
    rewritten["joins"] = new_joins
    return rewritten, proofs


def prefer_record_attachment(solutions, edges, req, graph, roles, values, source_records):
    """Resolve only a triangle differing in one leaf attachment.

    Prefer an executed full-record self-join to a cross-table detour
    through the same declared source-column pair as an already retained
    core edge. This preserves the source-row association instead of
    assuming that a shared foreign key identifies an individual record.
    Require positive source evidence, never answers or ontology labels.
    """
    terminals = {v["node"] for v in values.values()} - set(roles.values())
    snapshots = {}
    for alias, table in req["tables"].items():
        if alias in source_records:
            snapshots.setdefault(table["file"], []).append(source_records[alias])

    def explicit(edge):
        return (not edge.get("kind") and edge.get("executed_parent_map")
                and len(edge["conditions"]) == 1)

    def source_signature(edge):
        c = edge["conditions"][0]
        if (c["child_source"] != c["physical_child_source"]
                or c["parent_source"] != c["physical_parent_source"]):
            return None
        return source_pair(c["child_source"], c["child"],
                           c["parent_source"], c["parent"])

    def dominates(a, b):
        if len(a-b) != 1 or len(b-a) != 1:
            return False
        direct, detour = edges[next(iter(a-b))], edges[next(iter(b-a))]
        if not explicit(direct) or not explicit(detour):
            return False
        shared = {direct["from"], direct["to"]} & {detour["from"], detour["to"]}
        if len(shared) != 1:
            return False
        terminal = next(iter(shared))
        core = {n for i in a & b for n in (edges[i]["from"], edges[i]["to"])}
        if terminal not in terminals or terminal in core:
            return False
        anchor = next(n for n in (direct["from"], direct["to"]) if n != terminal)
        via = next(n for n in (detour["from"], detour["to"]) if n != terminal)
        if anchor not in core or via not in core:
            return False
        node, record, other = (graph["nodes"][n] for n in (terminal, anchor, via))
        file = node["source"]
        cond = direct["conditions"][0]
        key = cond["child"]
        if (record["source"] != file or other["source"] == file
                or node["physical_sources"] != [file] or record["physical_sources"] != [file]
                or cond["child_source"] != file or cond["parent_source"] != file
                or cond["physical_child_source"] != file or cond["physical_parent_source"] != file
                or cond["parent"] != key or record["template_columns"] != [key]):
            return False
        signature = source_signature(detour)
        if signature is None or not any(
                explicit(edges[i]) and {edges[i]["from"], edges[i]["to"]} == {anchor, via}
                and source_signature(edges[i]) == signature for i in a & b):
            return False
        # The original cross-table equality must actually connect the
        # expected files, not unrelated source columns with equal values.
        if {f for f, _ in signature} != {file, other["source"]}:
            return False
        copies = snapshots.get(file, [])
        if not copies or any(rows != copies[0] for rows in copies):
            return False
        rows = copies[0]
        if unique_nonempty_index(rows, key) is None or not node["template_columns"]:
            return False
        # Verify the full record-key projection and terminal template over
        # the unfiltered snapshot, including compiler-compatible rendering.
        try:
            record_iris = [subject_iri({"term_type": "iri", "template": record["template"]}, row)
                           for row in rows]
            terminal_iris = [subject_iri({"term_type": "iri", "template": node["template"]}, row)
                             for row in rows]
        except (ContractError, KeyError, ValueError):
            return False
        return (all(all(row.get(col) for col in node["template_columns"]) for row in rows)
                and len(set(record_iris)) == len(rows)
                and not (set(record_iris) & set(terminal_iris)))

    winners = [a for a in solutions if all(a == b or dominates(a, b) for b in solutions)]
    return winners[0] if len(winners) == 1 else None


def select_edges(req: dict, graph: dict, roles: dict, values: dict,
                 *, max_edges: int = 10, max_states: int = 25_000, source_records=None
                 ) -> tuple[list[dict], dict]:
    """Search minimal *connected* RDF edge sets satisfying all source witnesses.

    Unlike shortest-path-first, required joins are constraints of the search
    itself, not a post-hoc filter on an already fixed shortest path.

    All candidate edges are from actual BLINKG object mappings; no ontology
    label-based conjectures, inverse edges, or inferred joins are added.
    Exploration is bounded and fails explicitly rather than returning an
    arbitrary approximation when resources are exhausted.
    """
    require(max_edges >= 0 and max_states >= 1, "Invalid path-search resource limits")
    anchors = [roles[label] for label in req["select"] if label in roles]
    if not anchors:
        anchors = list(roles.values())
    require(bool(anchors), "No identity anchor available for graph reconstruction")
    root = anchors[0]
    terminals = set(roles.values()) | {value["node"] for value in values.values()}
    obligations = _required_edge_witnesses(req)
    edges = graph["edges"]

    witness_by_edge = [
        frozenset(i for i, obligation in enumerate(obligations)
                  if _edge_satisfies(edge, obligation))
        for edge in edges
    ]
    for i, obligation in enumerate(obligations):
        require(any(i in witnessed for witnessed in witness_by_edge),
                "No mapping-edge witness for required source constraint: "
                + json.dumps(obligation, sort_keys=True))

    # Fail early when a required source representation cannot even be reached
    # through candidate object-property mappings.
    reachable = {root}
    changed = True
    while changed:
        changed = False
        for edge in edges:
            if edge["from"] in reachable or edge["to"] in reachable:
                additions = {edge["from"], edge["to"]} - reachable
                if additions:
                    reachable.update(additions)
                    changed = True
    require(terminals <= reachable,
            "No mapping-derived connected path to required RDF representations: "
            + repr(sorted(terminals - reachable)))

    # Level-order traversal of connected edge sets. Each state is a set of
    # mapping edges, not a single shortest path. The first valid level has
    # minimum cardinality; every solution at that level is examined to detect
    # genuinely ambiguous minimal plans.
    queue = deque([(frozenset(), frozenset({root}), frozenset())])
    seen = {frozenset()}
    solutions: list[frozenset[int]] = []
    best_size = None
    checked = 0
    rejected_shortcuts = []
    while queue:
        selected, reached, satisfied = queue.popleft()
        checked += 1
        size = len(selected)
        if best_size is not None and size > best_size:
            break
        missing = [i for i in range(len(obligations)) if i not in satisfied]
        if terminals <= reached:
            if not missing:
                best_size = size
                solutions.append(selected)
                continue
            if len(rejected_shortcuts) < 10:
                rejected_shortcuts.append({
                    "mapping_lines": sorted({
                        line for i in selected
                        for line in edges[i].get("mapping_lines",
                                                 [edges[i]["mapping_line"]])
                    }),
                    "missing_witnesses": [obligations[i] for i in missing],
                })

        if size >= max_edges or best_size is not None:
            continue
        for i, edge in enumerate(edges):
            if i in selected:
                continue
            if edge["from"] not in reached and edge["to"] not in reached:
                continue
            next_selected = selected | {i}
            if next_selected in seen:
                continue
            if len(seen) >= max_states:
                raise MatchingFailure(
                    "unsupported",
                    f"Constraint-aware path search reached {max_states} states; "
                    "increase the explicit search bound or narrow candidates")
            seen.add(next_selected)
            next_reached = reached | {edge["from"], edge["to"]}
            queue.append((next_selected, next_reached,
                          satisfied | witness_by_edge[i]))

    require(bool(solutions),
            f"No source-join-preserving connected RDF subgraph found "
            f"within {max_edges} edges; explored {checked} states")
    attachment_tie_break = None
    if len(solutions) != 1:
        chosen = prefer_record_attachment(solutions, edges, req, graph, roles, values,
                                          source_records or {})
        alternatives = [[{k: edges[i][k] for k in ("from", "to", "mapping_line", "conditions")}
                         for i in sorted(solution)] for solution in solutions[:20]]
        if chosen is None:
            exc = MatchingFailure("ambiguous", f"Ambiguous source-join-preserving RDF subgraphs: "
                                  f"{len(solutions)} equally minimal plans of {best_size} edges")
            exc.minimum_edges = best_size
            exc.alternative_plans = alternatives
            raise exc
        attachment_tie_break = {"policy": "verified-same-record-triangle-v1",
                                "alternatives": alternatives}
    else:
        chosen = solutions[0]
    selected_edges = sorted((edges[i] for i in chosen),
                            key=lambda edge: edge["mapping_line"])
    diagnostics = {
        "strategy": "bounded_minimum_connected_source_witness_subgraph",
        "root_node": root,
        "terminal_nodes": sorted(terminals),
        "required_witnesses": obligations,
        "selected_mapping_lines": sorted({
            line for edge in selected_edges
            for line in edge.get("mapping_lines", [edge["mapping_line"]])
        }),
        "selected_edge_count": best_size,
        "equally_minimal_valid_plans": len(solutions),
        "attachment_tie_break": attachment_tie_break,
        "examined_states": checked,
        "state_limit": max_states,
        "edge_limit": max_edges,
        "rejected_shortcuts": rejected_shortcuts,
    }
    return selected_edges, diagnostics


def plan_witnesses(req, graph, roles, values, prefixes, *, source_manifest,
                   allow_composed_join_witnesses, allow_shared_parent_witnesses,
                   allow_mixed_join_witnesses, fk_source_records, fk_source_root, fk_source_format,
                   observed_graph_file=None):
    graph = deepcopy(graph)
    evidence_req, composed_proofs = (
        expand_declared_composed_joins(req, graph, source_manifest)
        if allow_composed_join_witnesses else (req, [])
    )
    evidence_req, shared_parent_proofs = (expand_shared_parent_joins(evidence_req, graph)
                                          if allow_shared_parent_witnesses else (evidence_req, []))
    if allow_shared_parent_witnesses and fk_source_root is not None:
        evidence_req, verified_shared = expand_verified_shared_key_paths(
            evidence_req, graph, prefixes, fk_source_root, fk_source_format)
        shared_parent_proofs.extend(verified_shared)
    evidence_req, mixed_proofs = (expand_mixed_source_joins(evidence_req, graph, prefixes)
                                  if allow_mixed_join_witnesses else (evidence_req, []))
    # Construct literal equality bridges only from source-preserving mappings.
    inferred_bridges = literal_join_edges(evidence_req, graph, prefixes)
    graph["edges"].extend(inferred_bridges)
    coreferences = fk_template_edges(evidence_req, graph, roles, fk_source_records or {})
    graph["edges"].extend(coreferences)
    evidence_req, verified_fk_proofs, composed_coreferences = expand_verified_fk_paths(
        evidence_req, graph, roles, fk_source_records or {}, fk_source_root, fk_source_format,
        prefixes=prefixes, observed_graph_file=observed_graph_file)
    graph["edges"].extend(composed_coreferences)
    coreferences.extend(composed_coreferences)
    add_snapshot_equivalent_join_witnesses(evidence_req, graph, fk_source_records or {})
    try:
        used_edges, path_search = select_edges(evidence_req, graph, roles, values,
                                              source_records=fk_source_records)
    except MatchingFailure as exc:
        # Only extend a missing source witness, never resolve ambiguity by
        # adding a shortcut or replace a working established plan.
        if exc.kind != "unsupported" or "No mapping-edge witness" not in str(exc):
            raise
        extended, bridges = expand_cross_source_template_joins(evidence_req, graph, prefixes)
        if not bridges:
            raise
        evidence_req = extended
        graph["edges"].extend(bridges)
        used_edges, path_search = select_edges(evidence_req, graph, roles, values,
                                              source_records=fk_source_records)
    for edge in used_edges:
        if edge.get("kind") == "fk_template_coreference":
            require(any(other.get("kind") != "fk_template_coreference"
                        and other["from"] == edge["from"]
                        and other["mapping_line"] in edge["required_carrier_lines"]
                        for other in used_edges),
                    "FK-template witness must retain an actual child-row relationship")
    selected_lines = {line for edge in used_edges
                      for line in edge.get("mapping_lines", [edge["mapping_line"]])}
    for proof in shared_parent_proofs:
        require(set(proof["required_mapping_lines"]) <= selected_lines,
                "Selected path does not retain both shared parent witnesses")
    for proof in mixed_proofs:
        require(set(proof["required_mapping_lines"]) <= selected_lines,
                "Selected path does not retain both mixed source-join witnesses")
    return (graph, evidence_req, composed_proofs, shared_parent_proofs, mixed_proofs,
            inferred_bridges, coreferences, verified_fk_proofs, used_edges, path_search)


def equivalent_role_anchors(first, second, req, edges, template_proofs, graph):
    """Alternate anchors must share the same mandatory, same-key RDF path."""
    for role, left in first.items():
        right = second[role]
        if left == right:
            continue
        proof = template_proofs.get(role, {})
        if left not in proof or right not in proof:
            return False
        spec = req["roles"][role]
        file = req["tables"][spec["source"]]["file"]
        keys = set(spec["identity_columns"])
        if any(c["kind"] == "parameter" and c["alias"] == spec["source"]
               and c["column"] in keys for c in req["conditions"]):
            return False
        reached = {left}
        while True:
            before = len(reached)
            for edge in edges:
                if edge.get("kind") or not ({edge["from"], edge["to"]} & reached):
                    continue
                if any(graph["nodes"][n]["source"] != file
                       or graph["nodes"][n]["physical_sources"] != [file]
                       or set(graph["nodes"][n]["template_columns"]) != keys
                       for n in (edge["from"], edge["to"])):
                    continue
                if ({c["child"] for c in edge["conditions"]} != keys
                        or not all(c["child"] == c["parent"]
                                   and c["physical_child_source"] == c["physical_parent_source"] == file
                                   for c in edge["conditions"])):
                    continue
                reached.update((edge["from"], edge["to"]))
            if len(reached) == before:
                break
        if right not in reached:
            return False
    return True


def resolve(q: dict, mapping: list[dict], prefixes: dict, lineage: dict,
            parameters: dict, *, source_manifest: Path | None = None,
            allow_identity_verified_output_transforms: bool = False,
            infer_filter_bindings: bool = False,
            allow_composed_join_witnesses: bool = False,
            source_records: dict | None = None,
            allow_mixed_join_witnesses: bool = False,
            allow_shared_parent_witnesses: bool = False,
            fk_source_records: dict | None = None,
            fk_source_root: Path | None = None,
            fk_source_format: str = "csv",
            executed_ir: dict | None = None,
            observed_graph_file: Path | None = None) -> dict:
    req = requirements(q, parameters,
                       infer_filter_bindings=infer_filter_bindings)
    graph = catalog(mapping, prefixes, lineage, executed_ir=executed_ir)
    preparations = load_identity_preparations(source_manifest)
    options, template_proofs = role_candidates(req, graph, preparations, lineage, source_records)
    values = find_value_nodes(req, graph, prefixes, preparations)
    combinations = 1
    for choices in options.values():
        combinations *= len(choices)
    require(combinations <= 64, "Contextual role search exceeds 64 assignments")
    attempts, failures = [], []
    for choice in product(*options.values()):
        roles = dict(zip(options, choice))
        if len(set(roles.values())) != len(roles):
            failures.append(MatchingFailure("ambiguous", "Two CQ roles use one RDF representation"))
            continue
        try:
            witness = plan_witnesses(
                req, graph, roles, values, prefixes, source_manifest=source_manifest,
                allow_composed_join_witnesses=allow_composed_join_witnesses,
                allow_shared_parent_witnesses=allow_shared_parent_witnesses,
                allow_mixed_join_witnesses=allow_mixed_join_witnesses,
                fk_source_records=fk_source_records, fk_source_root=fk_source_root,
                fk_source_format=fk_source_format, observed_graph_file=observed_graph_file)
        except MatchingFailure as exc:
            if "states" in str(exc) and "reached" in str(exc):
                raise
            failures.append(exc)
            continue
        attempts.append((len(witness[-2]), roles, witness))
    if not attempts:
        if failures:
            raise next((x for x in failures if x.kind == "ambiguous"), failures[0])
        raise MatchingFailure("unsupported", "No role assignment")
    minimum = min(x[0] for x in attempts)
    for exc in failures:
        if exc.kind == "ambiguous" and getattr(exc, "minimum_edges", minimum) <= minimum:
            raise exc
    best = [x for x in attempts if x[0] == minimum]
    _, roles, witness = best[0]
    graph, evidence_req, composed_proofs, shared_parent_proofs, mixed_proofs, inferred_bridges, coreferences, verified_fk_proofs, used_edges, path_search = witness
    observed_role_equivalence = []
    for _, alternative_roles, alternative in best[1:]:
        if (alternative[-2] == used_edges
                and equivalent_role_anchors(roles, alternative_roles, req, used_edges,
                                            template_proofs, graph)):
            continue
        proof = observed_equivalent_identity_plans(
            req, graph, roles, used_edges, alternative[0], alternative_roles,
            alternative[-2], template_proofs, source_records, prefixes, observed_graph_file)
        require(proof is not None,
                "Ambiguous contextual RDF identity assignments with distinct witness plans", "ambiguous")
        observed_role_equivalence.append(proof)
    role_search = {"policy": "bounded_contextual_exact_key_roles_v1",
                   "candidates": options, "assignments": combinations,
                   "successful_assignments": len(attempts), "minimum_edges": minimum,
                   "equivalent_minimum_assignments": [x[1] for x in best],
                   "selected": roles,
                   "observed_equivalence": observed_role_equivalence,
                   "failure_reasons": [str(x) for x in failures][:10]}
    bound_roles = {}
    literal_conditions = []
    for c in req["conditions"]:
        binding = (c["file"], c["column"])
        if c["kind"] == "parameter" and c["operator"] == "eq":
            candidates = [
                role for role, spec in req["roles"].items()
                if spec["source"] == c["alias"] and c["column"] in spec["identity_columns"]
            ]
            require(len(candidates) == 1,
                    f"Parameter {binding}: identity role not unambiguous", "ambiguous")
            role = candidates[0]
            node = graph["nodes"][roles[role]]
            require(set(node["template_columns"]) == {c["column"]},
                    "Parameter IRI template requires additional unbound source keys")
            subject = shared.TEMPLATE.sub(lambda match: c["value"], node["template"])
            shared.iri(subject)
            bound_roles[role] = subject
        else:
            matches = [name for name, spec in req["values"].items()
                       if spec["source"] == c["alias"] and spec["column"] == c["column"]]
            require(len(matches) == 1,
                    f"Filter {binding}: needs exactly one mapped value", "ambiguous")
            binding_value = values[matches[0]]
            if c["operator"] != "eq":
                datatype = c["datatype"]
                require(not binding_value["function"] and not binding_value["related_class"]
                        and binding_value["datatype"]
                        and shared.rdf_iri(binding_value["datatype"], prefixes) == datatype,
                        f"Date filter {binding}: requires a direct "
                        f"xsd:{datatype.rsplit('#', 1)[-1]} mapping")
                literal_conditions.append({"value": matches[0], "kind": c["operator"],
                                           "object": c["value"], "datatype": datatype})
            elif binding_value["function"] == "kgc:enumIRI":
                require(c["operator"] == "eq", "enumIRI conditions require equality")
                try:
                    codes = shared.enum_codebook(
                        binding_value["function"], binding_value["function_output"],
                        datatype=binding_value["datatype"], language=binding_value["language"],
                        term_type=binding_value["object_term_type"])
                    target = codes[c["value"]]
                except (KeyError, shared.QueryPlanError) as exc:
                    raise MatchingFailure("unsupported", "Cannot apply enumIRI to source condition: " + str(exc)) from exc
                literal_conditions.append({"value": matches[0], "kind": "iri", "object": target})
            elif not binding_value["function"] and not binding_value["related_class"]:
                literal_conditions.append({"value": matches[0], "kind": "literal", "object": c["value"]})
            else:
                raise MatchingFailure("unsupported", "Unsupported mapping-side condition transformation")
    # An injective enumIRI has a mapping-only inverse. Other transforms
    # still require the explicitly opted-in source-identity verification
    # fragment; the generic evaluator does not reconstruct lossy transforms.
    for label, entry in values.items():
        if label not in req["select"]:
            continue
        function = entry["function"]
        if not function and not entry["related_class"]:
            continue
        if function == "kgc:enumIRI":
            try:
                codes = shared.enum_codebook(
                    function, entry["function_output"], datatype=entry["datatype"],
                    language=entry["language"], term_type=entry["object_term_type"])
            except shared.QueryPlanError as exc:
                raise MatchingFailure("unsupported", f"Output value {label}: {exc}") from exc
            if not allow_identity_verified_output_transforms:
                require(not any(o["by"] == label for o in req["order_by"]),
                        "Ordering by a decoded enum value is not supported")
                require(not any(c["value"] == label and c["kind"] == "iri"
                                for c in literal_conditions),
                        "Simultaneous enum equality filter and projection is not supported")
                entry["enum_inverse"] = {iri: code for code, iri in codes.items()}
        elif not allow_identity_verified_output_transforms:
            raise MatchingFailure(
                "unsupported", f"Output value {label} requires inverse object transformation"
            )
        elif function == "grel:toUpperCase" and not entry["related_class"]:
            require(bool(entry["function_output"]),
                    f"Output value {label}: no declared uppercase function input")
        else:
            raise MatchingFailure(
                "unsupported",
                f"Output value {label}: unhandled mapping transformation {function!r}"
            )
    if req["aggregate"]:
        require(req["aggregate"]["of"] not in bound_roles,
                "COUNT operand must be an unbound RDF identity role")
    used_nodes = sorted(set([*roles.values(), *(v["node"] for v in values.values()),
                             *(e["from"] for e in used_edges), *(e["to"] for e in used_edges)]))
    # A single template may be declared under mutually exclusive prepared
    # subsets (Stop/Station/Entrance). Only emit type constraints required by
    # the selected source role, value mapping, or relationship witness.
    required_types = {node: set() for node in used_nodes}
    for role, node_id in roles.items():
        role_file = req["tables"][req["roles"][role]["source"]]["file"]
        keys = set(req["roles"][role]["identity_columns"])
        for row in graph["nodes"][node_id]["direct_rows"]:
            ref = shared.data_reference(row)
            if ref and ref[0] == role_file and ref[1] in keys:
                required_types[node_id].add(shared.rdf_iri(row["Entity Class"], prefixes))
    for value in values.values():
        required_types[value["node"]].add(shared.rdf_iri(value["entity_class"], prefixes))
    for edge in used_edges:
        required_types[edge["from"]].add(edge["subject_class"])
        required_types[edge["to"]].add(edge["target_class"])
    selected_template_proofs = {role: template_proofs[role][node]
                                for role, node in roles.items()
                                if node in template_proofs.get(role, {})}
    for role in selected_template_proofs:
        node_id = roles[role]
        if not required_types[node_id] and role not in bound_roles:
            classes = graph["nodes"][node_id]["classes"]
            require(len(classes) == 1, "Isolated template role has ambiguous RDF classes", "ambiguous")
            required_types[node_id].add(classes[0])
    prepared_role_proofs = {}
    superkey_role_proofs = {}
    alternative_key_role_proofs = {}
    for label, node_id in roles.items():
        spec = req["roles"][label]
        file = req["tables"][spec["source"]]["file"]
        op = preparations.get(file)
        node = graph["nodes"][node_id]
        records = (source_records or {}).get(spec["source"], [])
        if (node["source"] == file and shared.verified_alternative_key(
                records, node["template_columns"], spec["identity_columns"])):
            strict_superkey = shared.verified_superkey(
                records, node["template_columns"], spec["identity_columns"])
            proof = {
                "source_file": file, "source_identity_columns": list(spec["identity_columns"]),
                "template_columns": sorted(node["template_columns"]),
                "policy": "equivalent_full_original_source_partitions",
            }
            if strict_superkey:
                superkey_role_proofs[label] = proof
            elif (node.get("physical_sources", [file]) == [file]
                    and any(shared.data_reference(row) in {(file, k) for k in spec["identity_columns"]}
                            and not any((row.get(field) or "").strip()
                                        for field in ("Function Name", "Function Output", "Join",
                                                      "Related Entity Class"))
                            for row in node["direct_rows"])):
                lookup, suppressed = shared.alternative_key_iri_lookup(
                    records, node["template"], spec["identity_columns"])
                alternative_key_role_proofs[label] = {
                    **proof, "aligned_iri_count": len(lookup),
                    "suppressed_blank_template_rows": suppressed,
                }
        if (op and op.get("iri_column")
                and op["column"] in spec["identity_columns"]
                and op["iri_column"] in graph["nodes"][node_id]["template_columns"]):
            prepared_role_proofs[label] = {
                "source_file": file,
                "output_file": Path(op["output"]).name,
                "source_identity_columns": list(spec["identity_columns"]),
                "prepared_iri_column": op["iri_column"],
                "integer_column": op["integer_column"],
                "manifest": str(source_manifest),
            }
    return {
        "status": "supported_provenance_graph_fragment",
        "cq_id": q["id"],
        "roles": roles,
        "role_search": role_search,
        "template_identity_roles": selected_template_proofs,
        "prepared_identity_roles": prepared_role_proofs,
        "superkey_identity_roles": superkey_role_proofs,
        "alternative_key_identity_roles": alternative_key_role_proofs, "values": {
            label: {**data, "property_iri": shared.rdf_iri(data["property"], prefixes)}
            for label, data in values.items()},
        "nodes": {node_id: {
            key: value for key, value in graph["nodes"][node_id].items()
            if key not in {"rows", "direct_rows"}
        } for node_id in used_nodes},
        "edges": used_edges,
        "candidate_literal_bridges": inferred_bridges,
        **({"fk_template_coreference_witnesses": coreferences} if coreferences else {}),
        "path_search": path_search,
        "required_types": {node: sorted(classes) for node, classes in required_types.items()},
        "bound_roles": bound_roles,
        "aggregate": req["aggregate"],
        "literal_conditions": literal_conditions,
        "source_joins": req["joins"],
        "candidate_witness_joins": evidence_req["joins"],
        "composed_join_proofs": composed_proofs,
        **({"verified_fk_path_proofs": verified_fk_proofs} if verified_fk_proofs else {}),
        "mixed_join_proofs": mixed_proofs,
        "cross_source_template_proofs": evidence_req.get("cross_source_template_proofs", []),
        **({"shared_parent_join_proofs": shared_parent_proofs} if allow_shared_parent_witnesses else {}),
        "source_lineage": lineage,
        "unresolved_mapping_edges": graph["unresolved_edges"],
        "limitations": ["Explicit object joins, source-preserving literal bridges, or verified FK-template co-reference",
                        "Minimum connected witness subgraphs do not prove arbitrary semantic equivalence",
                        "Prepared-file row filters are traced, not universally proven equivalent"],
    }


def build_query_ir(q: dict, plan: dict) -> shared.QueryIR:
    selected = q["answer"]["select"]
    # Unify only nodes linked by a selected, verified co-reference witness.
    representatives = {node: node for node in plan["nodes"]}

    def root(node):
        while representatives[node] != node:
            node = representatives[node]
        return node

    for edge in plan["edges"]:
        if edge.get("kind") in {"fk_template_coreference", "cross_source_template_coreference"}:
            representatives[root(edge["from"])] = root(edge["to"])
    role_roots = [root(node) for node in plan["roles"].values()]
    require(len(role_roots) == len(set(role_roots)),
            "Multiple distinct CQ roles for one RDF representation", "ambiguous")
    variable_names = {}
    for role, node in plan["roles"].items():
        if role in plan["bound_roles"]:
            continue
        variable_names[root(node)] = role
    for node in sorted({root(node) for node in plan["nodes"]}):
        if node not in variable_names:
            variable_names[node] = "intermediate_" + str(sum(
                name.startswith("intermediate_") for name in variable_names.values()))
    def term_node(node_id: str):
        node_id = root(node_id)
        for role, id_ in plan["roles"].items():
            if root(id_) == node_id and role in plan["bound_roles"]:
                return shared.iri(plan["bound_roles"][role])
        return shared.var(variable_names[node_id])
    ir = shared.QueryIR(
        select=list(selected), distinct=bool(q["answer"].get("distinct")),
        order_by=[(o["by"], o["direction"]) for o in q["answer"].get("order_by", [])],
    )
    emitted_types = set()
    for node_id, node in sorted(plan["nodes"].items()):
        bound = term_node(node_id)
        if bound.kind == "iri":
            continue
        for cls in plan["required_types"][node_id]:
            key = (bound, cls)
            if key not in emitted_types:
                emitted_types.add(key)
                ir.triples.append(shared.Triple(bound, shared.rdf_type(), shared.iri(cls)))
    for edge in plan["edges"]:
        if edge.get("kind") in {"fk_template_coreference", "cross_source_template_coreference"}:
            # Equality is realized by one variable, never a fabricated triple.
            continue
        if edge.get("kind") == "literal_equality":
            # SPARQL unifies the two RDF literal objects through one variable.
            # The same source-join witness was checked during path selection.
            literal = shared.var(edge["literal_variable"])
            ir.triples.append(shared.Triple(
                term_node(edge["from"]), shared.iri(edge["from_predicate"]),
                literal, mapping_line=edge["from_mapping_line"]))
            ir.triples.append(shared.Triple(
                term_node(edge["to"]), shared.iri(edge["to_predicate"]),
                literal, mapping_line=edge["to_mapping_line"]))
        else:
            ir.triples.append(shared.Triple(
                term_node(edge["from"]), shared.iri(edge["predicate"]),
                term_node(edge["to"]), mapping_line=edge["mapping_line"]))
    if plan.get("aggregate"):
        spec = plan["aggregate"]
        ir.aggregate = shared.Aggregate(spec["name"], "count", spec["of"], distinct=True)
    filters = {}
    for condition in plan["literal_conditions"]:
        filters.setdefault(condition["value"], []).append(condition)
    for label, binding in plan["values"].items():
        subject = term_node(binding["node"])
        predicate = shared.iri(binding["property_iri"])
        clauses = filters.get(label, [])
        iri_clauses = [c for c in clauses if c["kind"] == "iri"]
        if iri_clauses:
            require(len({c["object"] for c in iri_clauses}) == 1 and len(iri_clauses) == len(clauses),
                    "Conflicting filters for one mapped IRI variable")
            obj = shared.iri(iri_clauses[0]["object"])
        else:
            obj = shared.var(label if label in selected else "filter_" + label)
        ir.triples.append(shared.Triple(subject, predicate, obj,
                                        mapping_line=binding["mapping_line"]))
        if binding.get("guard_datatype") and obj.kind == "variable":
            ir.datatype_filters[obj.value] = binding["guard_datatype"]
        for clause in clauses:
            if clause["kind"] == "literal":
                ir.lexical_filters.append(shared.LexicalEquality(obj.value, clause["object"]))
            elif clause["kind"] in {"gte", "lt"}:
                ir.comparisons.append(shared.Comparison(
                    obj, ">=" if clause["kind"] == "gte" else "<",
                    shared.literal(clause["object"], datatype=clause.get("datatype", XSD_DATE))))
    require(bool(ir.triples), "No RDF statements for query construction")
    return ir


def read_source_records(tables: dict, source_root: Path, source_format: str) -> dict:
    records = {}
    for alias, table in tables.items():
        path = Path(source_root) / table["file"]
        with path.open(newline="", encoding="utf-8-sig") as f:
            records[alias] = list(csv.DictReader(f, delimiter=SOURCE_FORMATS[source_format]))
    return records


def source_oracle(q: dict, requirements_: dict, source_root: Path, parameters: dict,
                  *, source_format: str = "csv") -> tuple:
    """Independent source-side relational execution of the CQ fragment.

    The oracle uses delimited source tables and CQ annotations.
    """
    tables = requirements_["tables"]
    records = read_source_records(tables, source_root, source_format)
    first = next(iter(tables))
    rows = [{first: row} for row in records[first]]
    joined = {first}
    trace = [{"stage": "start", "alias": first, "count": len(rows)}]
    while len(joined) < len(tables):
        options = []
        for j in q["source"].get("joins", []):
            l_alias, l_col = j["left"].split(".", 1)
            r_alias, r_col = j["right"].split(".", 1)
            if l_alias in joined and r_alias not in joined:
                options.append((l_alias, l_col, r_alias, r_col, j))
            elif r_alias in joined and l_alias not in joined:
                options.append((r_alias, r_col, l_alias, l_col, j))
        require(bool(options), "Source join requirements are disconnected")
        current, current_col, next_alias, next_col, join = options[0]
        index = {}
        for row in records[next_alias]:
            index.setdefault(row[next_col], []).append(row)
        updated = []
        for partial in rows:
            for target in index.get(partial[current][current_col], []):
                updated.append({**partial, next_alias: target})
        rows = updated
        joined.add(next_alias)
        trace.append({"stage": "join", "from": current, "to": next_alias,
                      "count": len(rows), "source_condition": join})
    matched = []
    aggregate = requirements_["aggregate"]
    selected = [aggregate["of"]] if aggregate else requirements_["select"]
    for record in rows:
        if not all(_matches_condition(record[c["alias"]][c["column"]], c)
                   for c in requirements_["conditions"]):
            continue
        output = []
        for label in selected:
            if label in requirements_["roles"]:
                role = requirements_["roles"][label]
                output.append(tuple(record[role["source"]][key] for key in role["identity_columns"]))
            else:
                value = requirements_["values"][label]
                output.append(shared.normalized_literal(record[value["source"]][value["column"]]))
        matched.append(tuple(output))
    if aggregate:
        matched = [(len(set(matched)),)]
    elif requirements_["distinct"]:
        # Diagnostic order only: normalized source literals can mix Decimal
        # and str (e.g. numeric-looking and alphanumeric identifiers).
        # Do not coerce values or change DISTINCT equality to sort them.
        matched = sorted(set(matched), key=repr)
    trace.append({"stage": "filtered", "count": len(matched), "distinct": requirements_["distinct"],
                  "parameters": parameters})
    return matched, records, trace


def evaluate(q: dict, req: dict, plan: dict, query: str,
             source_root: Path, graph_file: Path, parameters: dict,
             *, query_ir: shared.QueryIR | None = None,
             execution_backend: str = "indexed", source_format: str = "csv") -> tuple:
    gold, records, trace = source_oracle(q, req, source_root, parameters,
                                        source_format=source_format)
    role_lookups = {}
    for role in req["select"]:
        if role not in req["roles"]:
            continue
        spec = req["roles"][role]
        node = plan["nodes"][plan["roles"][role]]
        if role in plan.get("template_identity_roles", {}):
            role_lookups[role], _ = shared.verified_template_identity_lookup(
                records[spec["source"]], node["template"], spec["identity_columns"])
        elif role in plan.get("superkey_identity_roles", {}):
            role_lookups[role], _ = shared.superkey_iri_lookup(
                records[spec["source"]], node["template"], spec["identity_columns"])
        elif role in plan.get("alternative_key_identity_roles", {}):
            role_lookups[role], _ = shared.alternative_key_iri_lookup(
                records[spec["source"]], node["template"], spec["identity_columns"])
        else:
            role_lookups[role] = shared.role_iri_lookup(
                records[spec["source"]], node["template"], spec["identity_columns"])
    # Use only candidate-declared codebooks to decode observed RDF terms.
    # No source answer value is used to reconstruct a candidate answer.
    enum_inverses = {label: entry["enum_inverse"]
                     for label, entry in plan["values"].items()
                     if "enum_inverse" in entry}
    if execution_backend == "indexed":
        require(query_ir is not None, "Indexed execution requires typed QueryIR")
        candidate, details = shared.execute_indexed_ir(
            graph_file, query_ir, role_lookups, value_lookups=enum_inverses)
    elif execution_backend == "sparql":
        candidate, details = shared.execute_rows(
            graph_file, query, req["select"], role_lookups, value_lookups=enum_inverses)
    else:
        raise ValueError(f"Unknown execution backend: {execution_backend}")
    indices = [(req["select"].index(o["by"]), o["direction"]) for o in req["order_by"]]
    result = shared.compare_rows(gold, candidate,
                                 distinct=req["distinct"], order_by=indices)
    return result, gold, candidate, details, trace


def represent_answer(q: dict, record: tuple) -> dict:
    roles = q["source"]["entity_roles"]
    out = {}
    for key, value in zip(q["answer"]["select"], record):
        out[key] = (dict(zip(roles[key]["identity_columns"], value))
                    if key in roles else str(value))
    return out


def run(annotations: Path, cq_id: str, mapping: Path, source_root: Path,
        graph_file: Path, prefix_file: Path, out_dir: Path,
        *, parameters: dict | None = None, manifest: Path | None = None,
        execution_backend: str = "indexed", source_format: str = "csv",
        executed_ir: Path | None = None) -> dict:
    data = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))
    questions = [q for q in data["questions"] if q["id"] == cq_id]
    require(len(questions) == 1, f"CQ {cq_id} missing or duplicated")
    q = questions[0]
    params = parameters or {}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mapping_rows = shared.mapping_rows(mapping)
    evidence = match_cq_source_to_blinkg(q, mapping_rows)
    (out_dir / "01_mapping_evidence.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    try:
        req = requirements(q, params)
        answer = q["answer"]
        require(len(req["joins"]) == len(req["tables"]) - 1,
                "The provenance planner requires a tree of single-column source joins")
        require(not any(answer.get(key) for key in ("optional", "group_by", "include_zero_groups"))
                and (not answer.get("aggregate") or req["aggregate"] is not None),
                "The provenance planner supports mandatory rows and scalar count_distinct")
        records = read_source_records(req["tables"], source_root, source_format)
        plan = resolve(q, mapping_rows, shared.rdf_prefixes(prefix_file),
                       load_lineage(manifest), params, source_manifest=manifest,
                       source_records=records, fk_source_records=records if req["joins"] else None,
                       fk_source_root=source_root, fk_source_format=source_format,
                       executed_ir=json.loads(executed_ir.read_text(encoding="utf-8"))
                       if executed_ir is not None else None,
                       observed_graph_file=graph_file)
        (out_dir / "02_provenance_graph.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        ir = build_query_ir(q, plan)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n", encoding="utf-8")
        query = shared.render_query(ir, comment="Candidate BLINKG provenance -> CQ QueryIR")
        (out_dir / "03_generated_query.rq").write_text(query, encoding="utf-8")
        result, gold, candidate, details, trace = evaluate(
            q, req, plan, query, source_root, graph_file, params,
            query_ir=ir, execution_backend=execution_backend, source_format=source_format)
        (out_dir / "04_candidate_answers.json").write_text(
            json.dumps(details, indent=2, default=str) + "\n", encoding="utf-8")
        (out_dir / "05_source_answers.json").write_text(
            json.dumps([represent_answer(q, x) for x in gold], indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "07_source_join_diagnostics.json").write_text(
            json.dumps(trace, indent=2) + "\n", encoding="utf-8")
        summary = {k: v for k, v in result.items() if k not in ("missing", "extra")}
        summary.update({
            "cq_id": cq_id, "parameters": params,
            "execution_backend": execution_backend,
            "missing_count": len(result["missing"]), "extra_count": len(result["extra"]),
            "missing_examples": [represent_answer(q, x) for x in result["missing"][:10]],
            "extra_examples": [represent_answer(q, x) for x in result["extra"][:10]],
            "source_answer_count": result["source_count"],
            "candidate_answer_count": result["candidate_count"],
        })
    except MatchingFailure as exc:
        summary = {"status": exc.kind, "cq_id": cq_id, "parameters": params,
                   "reason": str(exc), "note": "Query-planning failure is not proof of information loss",
                   **({"alternative_plans": exc.alternative_plans} if hasattr(exc, "alternative_plans") else {})}
    except shared.QueryPlanError as exc:
        summary = {"status": "unsupported", "cq_id": cq_id, "parameters": params,
                   "reason": str(exc), "note": "Query-plan failure is not proof of information loss"}
    (out_dir / "06_comparison.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cq-id", required=True)
    parser.add_argument("--annotations", type=Path,
                        default=Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"))
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--source-format", choices=SOURCE_FORMATS, default="csv")
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--prefixes", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--executed-ir", type=Path)
    parser.add_argument("--execution-backend", choices=["indexed", "sparql"],
                        default="indexed", help="Use indexed QueryIR joins or RDFLib SPARQL")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    args = parser.parse_args()
    parameters = {}
    for assignment in args.param:
        if "=" not in assignment:
            parser.error("--param requires NAME=VALUE")
        key, value = assignment.split("=", 1)
        if not key or not value or key in parameters:
            parser.error("--param must define a unique nonempty value")
        parameters[key] = value
    result = run(args.annotations, args.cq_id, args.mapping, args.source_root,
                 args.graph, args.prefixes, args.out_dir, parameters=parameters,
                 manifest=args.manifest,
                 execution_backend=args.execution_backend, source_format=args.source_format,
                 executed_ir=args.executed_ir)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
