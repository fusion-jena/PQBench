"""Project audited executed parent pointers into a planner-only BLINKG view.

The original prediction remains the E1 input. No RDF is generated or changed
here. The related-class cell in this internal view describes the *asserted
class of the executed parent map*, not the candidate's declared range.
"""
from __future__ import annotations

import csv
from pathlib import Path

from rdflib import RDF

from kgc_eval.benchmark_contracts import sha256_file
from kgc_eval.blinkg_adapter.parent_resolution import POLICY as REPAIR_POLICY
from kgc_eval.blinkg_adapter.prefixes import expand_curie, expand_iri_template
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import parse_source_join_conditions

POLICY = "executed-parent-planner-view-v1"


def require(condition, message):
    if not condition:
        raise ValueError("M2 parent provenance: " + message)


def asserted_class(tm, cls):
    return any(p.get("predicate_constant") == str(RDF.type)
               and p.get("object_map") == {"term_type": "iri", "constant": cls}
               for p in tm["predicate_object_maps"])


def planner_view(mapping: Path, destination: Path, ir: dict, prefixes: dict,
                 parent_audit: list[dict]) -> dict:
    """Verify audit records against original rows and executed IR, then export.

    Only plain source references and the compiler's existing single-equality
    parent resolution are supported. Refuse unsupported lowering or stale
    evidence rather than guess a relationship. Retain all original record
    positions and every other cell, including the original join.
    """
    require(mapping.suffix.lower() in {".csv", ".tsv"}, "delimited table required")
    require(destination.resolve() != mapping.resolve(), "cannot overwrite prediction")
    require(not destination.exists(), "planner view must be a fresh artifact")
    require(all(op.get("operation") == "enum_iri_column"
                for op in ir.get("source_transformations", [])),
            "unsupported source lowering")
    require(bool(parent_audit) and all(e.get("status") == "resolved"
                and e.get("policy") == REPAIR_POLICY for e in parent_audit),
            "all supplied parent-resolution records must be resolved")
    with mapping.open(newline="", encoding="utf-8-sig") as handle:
        header = handle.readline()
        handle.seek(0)
        delimiter = csv.Sniffer().sniff(header, delimiters=",;\t").delimiter
        reader = csv.DictReader(handle, delimiter=delimiter, strict=True)
        fields = reader.fieldnames or []
        require(len(fields) == len(set(fields)), "duplicate mapping headers")
        require({"Data Reference", "Entity Class", "Related Entity Class",
                 "Subject Generation", "Ontology Property", "Join"} <= set(fields),
                "missing mapping headers")
        rows = list(reader)
    require(all(set(row) == set(fields) and all(isinstance(v, str) for v in row.values())
                for row in rows), "malformed mapping record")

    maps = ir["triples_maps"]
    require(len({tm["id"] for tm in maps}) == len(maps), "duplicate IR map IDs")
    original_hash = sha256_file(mapping)
    changes, seen = [], set()

    def iri(value):
        return expand_curie(value.strip(), prefixes, field_name="M2 mapping term")

    def find_map(source, template, cls):
        matches = [tm for tm in maps if tm["logical_source"] == source
                   and tm["subject_map"] == {"term_type": "iri", "template": template}
                   and asserted_class(tm, cls)]
        require(len(matches) == 1, "expected unique asserted-class subject map")
        return matches[0]

    for entry in parent_audit:
        line = entry["row"]
        require(type(line) is int and 2 <= line < len(rows) + 2 and line not in seen,
                "invalid or duplicate audit row")
        seen.add(line)
        row = rows[line - 2]
        for field, key in (("Data Reference", "data_reference"),
                           ("Ontology Property", "predicate"),
                           ("Related Entity Class", "requested_class"),
                           ("Join", "join")):
            require(row[field].strip() == entry[key], f"row {line}: stale {field}")
        evidence = entry["evidence"]
        require(evidence.get("new_type_assertions") is False
                and evidence.get("mapping_cells_changed") is False,
                "unsupported repair intervention")
        ref = parse_data_reference(row["Data Reference"])
        require(ref.kind == "reference", "direct source reference required")
        conditions = parse_source_join_conditions(row["Join"], default_source=ref.source)
        require(len(conditions) == 1 and conditions == evidence["join"],
                f"row {line}: join evidence differs")
        condition = conditions[0]
        require(condition["child_source"] == ref.source
                and condition["parent_source"] == entry["parent_source"] == evidence["parent_source"],
                f"row {line}: source evidence differs")
        requested, predicate = iri(row["Related Entity Class"]), iri(row["Ontology Property"])
        require(requested == evidence["requested_class"] and predicate == evidence["predicate"],
                f"row {line}: ontology evidence differs")
        existing = evidence["existing_class"]
        child = find_map(ref.source, expand_iri_template(row["Subject Generation"], prefixes),
                         iri(row["Entity Class"]))
        parent = find_map(evidence["parent_source"], evidence["parent_template"], existing)
        expected_object = {"term_type": "iri", "parent_triples_map": parent["id"],
                           "join_conditions": [{"child": condition["child"], "parent": condition["parent"]}]}
        matching = [p for p in child["predicate_object_maps"]
                    if p.get("predicate_constant") == predicate
                    and p.get("object_map") == expected_object]
        require(len(matching) == 1, f"row {line}: executed parent pointer not uniquely witnessed")
        # Require the actual parent representation to occur in the original
        # table as well: M2 discovers its nodes from those unchanged rows.
        witnesses = []
        for i, other in enumerate(rows, 2):
            try:
                other_ref = parse_data_reference(other["Data Reference"])
            except ValueError:
                continue
            if (other_ref.source == evidence["parent_source"]
                    and other["Subject Generation"].strip()
                    and expand_iri_template(other["Subject Generation"], prefixes) == evidence["parent_template"]
                    and other["Entity Class"].strip() and iri(other["Entity Class"]) == existing):
                witnesses.append(i)
        require(bool(witnesses), f"row {line}: original parent representation absent")
        old = row["Related Entity Class"]
        row["Related Entity Class"] = existing
        changes.append({"mapping_row": line, "predicate": predicate, "join": row["Join"],
                        "declared_related_class": old, "declared_related_class_iri": requested,
                        "planner_related_class": existing, "child_map": child["id"],
                        "parent_map": parent["id"], "parent_template": evidence["parent_template"],
                        "original_parent_mapping_rows": witnesses,
                        "operation": "project_executed_parent_asserted_class"})
    require(sha256_file(mapping) == original_hash, "original mapping changed")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)
    return {"policy": POLICY, "original_mapping_sha256": original_hash,
            "planner_mapping_sha256": sha256_file(destination),
            "mapping_rows": len(rows), "projected_rows": len(changes),
            "changes": changes,
            "note": "Internal M2 view only; original mapping and materialized RDF unchanged. "
                    "The related class is the executed parent map's asserted class, not an ontology range correction."}
