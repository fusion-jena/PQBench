"""Bounded missing-parent resolution. No prediction cells or RDF types are added.

Only original CSV identity evidence and supplied ontology axioms are used.
The repair is an IR pointer substitution, not class substitution.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

from rdflib import Graph, URIRef, OWL, RDF, RDFS

from kgc_eval.blinkg_adapter.prefixes import expand_curie, expand_iri_template
from kgc_eval.blinkg_adapter.validation import (
    clean_cell, parse_source_join_conditions, MappingValidationError,
)

POLICY = "unique-existing-parent-v1"


def ancestors(graph, cls):
    result, pending = {cls}, [cls]
    while pending:
        for parent in graph.objects(pending.pop(), RDFS.subClassOf):
            if isinstance(parent, URIRef) and parent not in result:
                result.add(parent)
                pending.append(parent)
    return result


def read_keys(path: Path, column: str):
    if path.suffix.lower() != ".csv":
        raise ValueError("Only original CSV sources are supported")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or reader.fieldnames.count(column) != 1:
            raise ValueError("Missing or ambiguous source key column")
        values = []
        for record in reader:
            if None in record or record[column] is None:
                raise ValueError("Malformed source record")
            values.append(record[column])
        return values


def resolve_one(row, row_source, parent_source, conditions, groups, registry,
                prefixes, ontology: Graph):
    """Return one existing GroupKey and the evidence; otherwise fail closed."""
    if len(conditions) != 1:
        raise ValueError("Only a single explicit equality is supported")
    condition = conditions[0]
    if condition["child_source"] != row_source:
        raise ValueError("Join child source differs from row source")
    if any(clean_cell(row.get(c)) for c in
           ("Function Name", "Function Output", "Datatype", "Language Annotations")):
        raise ValueError("Conflicting transformation or literal declarations")
    if clean_cell(row.get("Object Term Type")) not in (None, "rr:IRI"):
        raise ValueError("Object term type is not IRI")
    candidates = [key for key in groups if key[0] == parent_source]
    if len(candidates) != 1:
        raise ValueError("Target source must have exactly one existing subject group")
    key = candidates[0]
    if not key[2]:
        raise ValueError("Existing parent has no declared class")
    requested = URIRef(expand_curie(clean_cell(row["Related Entity Class"]), prefixes,
                                    field_name="Related Entity Class"))
    actual = URIRef(expand_curie(key[2], prefixes, field_name="Entity Class"))
    predicate = URIRef(expand_curie(clean_cell(row["Ontology Property"]), prefixes,
                                    field_name="Ontology Property"))
    if (predicate, RDF.type, OWL.ObjectProperty) not in ontology:
        raise ValueError("Predicate is not an explicitly declared object property")
    if set(ontology.objects(predicate, RDFS.range)) != {requested}:
        raise ValueError("Predicate does not have exactly the declared named range")
    if not all(any((cls, RDF.type, t) in ontology for t in (OWL.Class, RDFS.Class))
               for cls in (requested, actual)):
        raise ValueError("Both classes must be declared in supplied ontology")
    requested_ancestors, actual_ancestors = ancestors(ontology, requested), ancestors(ontology, actual)
    common = (requested_ancestors & actual_ancestors) - {OWL.Thing, RDFS.Resource}
    if not common:
        raise ValueError("No shared named class in supplied ontology")
    # Explicit named disjointness is a reason to abstain, not to change types.
    if any((a, OWL.disjointWith, b) in ontology or (b, OWL.disjointWith, a) in ontology
           for a in actual_ancestors for b in requested_ancestors):
        raise ValueError("Declared named disjointness")
    template = expand_iri_template(key[1], prefixes)
    # Restrict to a simple injective template on precisely the joined key.
    # No constant, composite, reference-only or potentially colliding encodings.
    match = re.fullmatch(r"(https?://[^{}\s]+)\{([^{}\s]+)\}([^{}\s]*)", template)
    if not match or match[2] != condition["parent"]:
        raise ValueError("Parent template must use exactly the joined parent key")
    parent_values = read_keys(registry[parent_source], condition["parent"])
    child_values = read_keys(registry[row_source], condition["child"])
    if not parent_values or any(not re.fullmatch(r"[A-Za-z0-9._~-]+", v) for v in parent_values):
        raise ValueError("Parent key contains blanks or non-simple IRI component values")
    counts = Counter(parent_values)
    if any(n != 1 for n in counts.values()):
        raise ValueError("Parent key is not unique in the full source")
    nonblank = [v for v in child_values if v != ""]
    if not nonblank or any(v not in counts for v in nonblank):
        raise ValueError("No complete nonblank child-to-parent key witness")
    return key, {
        "requested_class": str(requested), "existing_class": str(actual),
        "predicate": str(predicate), "shared_named_classes": sorted(map(str, common)),
        "parent_source": parent_source, "parent_template": template,
        "join": conditions, "parent_rows": len(parent_values),
        "matched_child_rows": len(nonblank), "blank_child_rows": len(child_values)-len(nonblank),
        "distinct_matched_keys": len(set(nonblank)),
        "new_type_assertions": False, "mapping_cells_changed": False,
    }


def diagnose_parents(grouped, registry, prefixes, ontology, audit, *, repair):
    """Collect all missing/ambiguous explicit join targets before compiling.

    Only absent exact parent groups can be repaired. Ambiguous exact groups
    and rejected evidence remain errors. No iteration or new group creation.
    """
    overrides = {}
    for group, rows in grouped.items():
        for row in rows:
            raw = clean_cell(row.get("Join"))
            related = clean_cell(row.get("Related Entity Class"))
            if not raw or not related or not clean_cell(row.get("Ontology Property")):
                continue
            conditions = parse_source_join_conditions(raw, default_source=group[0])
            parents = {c["parent_source"] for c in conditions}
            if len(parents) != 1:
                continue  # Other compiler constructs are outside this policy.
            parent = next(iter(parents))
            exact = [key for key in grouped if key[0] == parent and key[2] == related]
            if len(exact) == 1:
                continue
            entry = {"row": int(row.name) + 2, "data_reference": clean_cell(row.get("Data Reference")),
                     "predicate": clean_cell(row.get("Ontology Property")), "requested_class": related,
                     "parent_source": parent, "join": raw, "policy": POLICY,
                     "status": "unresolved", "reason": "ambiguous exact parent" if exact else "missing exact parent"}
            # This is diagnostic evidence, not a permission to reverse a join.
            # Class groups come exclusively from the submitted mapping.
            def describe(key):
                return {"source": key[0], "subject_template": key[1], "entity_class": key[2]}
            child_groups = [key for key in grouped if key[0] == group[0]]
            parent_groups = [key for key in grouped if key[0] == parent]
            entry.update(row_source=group[0], subject_class=group[2],
                         subject_template=group[1], join_conditions=conditions,
                         row_source_groups=[describe(key) for key in child_groups],
                         parent_source_groups=[describe(key) for key in parent_groups],
                         diagnostic_code="ambiguous_parent_group" if exact else "missing_parent_group")
            if (not exact and parent != group[0] and len(conditions) == 1
                    and conditions[0]["child_source"] == group[0]
                    and any(key[2] == related for key in child_groups)
                    and any(key[2] == group[2] for key in parent_groups)):
                entry.update(diagnostic_code="possible_reversed_join",
                             diagnostic_hint="The requested object class has a subject group on the row source, while the declared subject class has a group on the joined source. Review logical source, Data Reference, subject template and join orientation together; do not merely swap equality operands.")
            if repair and not exact:
                try:
                    key, evidence = resolve_one(row, group[0], parent, conditions,
                                                grouped, registry, prefixes, ontology)
                except (ValueError, KeyError, OSError) as exc:
                    entry["reason"] = str(exc)
                else:
                    overrides[row.name] = key
                    entry.update(status="resolved", evidence=evidence,
                                 reason="reuse existing subject map for explicit source join")
            audit.append(entry)
    return overrides
