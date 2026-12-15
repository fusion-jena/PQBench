"""Descriptive, source-side CQ metadata. No difficulty model or weighting.

Extract only explicitly annotated structures. Do not infer logical reasoning
requirements, mapping difficulty, or quality from a missing annotation.
No reference mapping, candidate graph, or generated SPARQL is consulted.
"""
from collections import Counter


def describe_question(question, field_semantics, *, raw_gold_rows,
                      canonical_gold_rows, gold_sha256):
    source = question.get("source", {})
    tables = source.get("tables", {})
    roles = source.get("entity_roles", {})
    joins = source.get("joins", [])
    bindings = source.get("value_bindings", {})
    answer = question["answer"]
    conditions = question.get("conditions", [])
    derivations = question.get("derivations", [])
    aggregates = answer.get("aggregate", [])
    files = sorted({t["file"] for t in tables.values()})
    references = sorted({(t["file"], col) for t in tables.values()
                         for col in t.get("columns", [])})
    self_joins = 0
    for join in joins:
        left, right = (join[k].split(".", 1)[0] for k in ("left", "right"))
        if left != right and left in tables and right in tables:
            self_joins += int(tables[left]["file"] == tables[right]["file"])
    return {
        "id": question["id"],
        "annotation_status": question.get("status"),
        "source_characteristics": {
            "files": files, "file_count": len(files), "table_alias_count": len(tables),
            "declared_source_references": [{"file": f, "column": c} for f,c in references],
            "declared_source_reference_count": len(references),
            "join_count": len(joins), "join_kinds": dict(sorted(Counter(
                j.get("kind", "unspecified") for j in joins).items())),
            "self_join_count": self_joins,
            "entity_roles": sorted(roles), "entity_role_count": len(roles),
            "identity_key_widths": {r: len(spec.get("identity_columns", []))
                                    for r,spec in sorted(roles.items())},
            "value_binding_count": len(bindings),
            "parameter_count": len(question.get("parameters", {})),
        },
        "annotated_operations": {
            "condition_count": len(conditions),
            "condition_operators": dict(sorted(Counter(c.get("operator", "unspecified")
                                                        for c in conditions).items())),
            "derivation_count": len(derivations),
            "derivation_names": [d.get("name") for d in derivations],
            "aggregate_count": len(aggregates),
            "aggregate_functions": [a.get("function") for a in aggregates],
            "group_by": answer.get("group_by", []),
            "order_by": answer.get("order_by", []),
            "distinct": answer.get("distinct"),
        },
        "gold_characteristics": {
            "answer_kind": answer.get("kind"), "projection": list(answer["select"]),
            "projection_width": len(answer["select"]),
            "field_semantics": dict(field_semantics),
            "projected_entity_roles": [r for r in answer["select"] if r in roles],
            "raw_row_count": raw_gold_rows,
            "canonical_answer_set_cardinality": canonical_gold_rows,
            "gold_sha256": gold_sha256,
        },
    }


def describe_set(release, descriptions, excluded):
    return {
        "policy": "source-annotation-descriptors-v1",
        "release": release,
        "eligible_count": len(descriptions),
        "excluded_ids": list(excluded),
        "answer_kind_counts": dict(sorted(Counter(
            d["gold_characteristics"]["answer_kind"] or "unspecified"
            for d in descriptions).items())),
        "total_canonical_answer_tuples": sum(
            d["gold_characteristics"]["canonical_answer_set_cardinality"] for d in descriptions),
        "questions": descriptions,
        "limitations": [
            "Counts describe declared annotations, not intrinsic CQ or query difficulty.",
            "A zero count means no such operation is annotated, not proof it is unnecessary.",
            "No reasoning-requirement inference, difficulty classes, weights, or CQ quality scores.",
            "Answer cardinality is specific to this source snapshot and fixed question instance.",
            "Per-CQ results and execution failures are retained separately in the PQ report.",
        ],
    }
