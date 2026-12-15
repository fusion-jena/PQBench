"""Operational CM2: disjoint required cell and source-relation occurrences.

Reuse cell recovery, GTFS instance path verification, and the M2 full-source
FK composition proof. No reference graph or reference mapping is consulted.
Unconfirmed information is not adjudicated missing.
"""
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from rdflib import URIRef

from kgc_eval.benchmark_contracts import ContractModel, Versioned, RelativePath, Identifier
from kgc_eval.evaluation.source_identity import (
    records, require, key_for, inventory, unique_nonempty_index, verified_fk_agreement,
)
from kgc_eval.evaluation.assertion_trace import trace, audit
from kgc_eval.evaluation.information_units import original_lineage
from kgc_eval.evaluation.relationship_paths import WitnessGraph
from kgc_eval.evaluation.cell_coverage import evaluate_cells


class Relationship(ContractModel):
    source: RelativePath
    column: str
    owner: Identifier | None = None
    target: Identifier
    kind: Literal["entity", "attachment"] = "entity"

    @model_validator(mode="after")
    def owner_kind(self):
        require((self.owner is not None) == (self.kind == "entity"),
                "Entity relationships require a source role; attachments do not")
        return self


class RelationshipPolicy(Versioned):
    dataset_id: Identifier
    dataset_version: Identifier
    relationships: list[Relationship] = Field(min_length=1)
    # Optional independently declared ownership for distinct-unit CM2.
    value_owner_by_table: dict[RelativePath, Identifier] = Field(default_factory=dict)
    value_owner_overrides: dict[str, Identifier] = Field(default_factory=dict)
    numeric_value_fields: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_fields(self):
        fields = [(r.source, r.column) for r in self.relationships]
        require(len(fields) == len(set(fields)), "Repeated relationship field")
        return self


def validate_policy(spec, requirements, policy, raw):
    require((spec.dataset_id, spec.dataset_version) ==
            (policy.dataset_id, policy.dataset_version) ==
            (requirements.dataset_id, requirements.dataset_version),
            "Relationship policy dataset mismatch")
    roles = {r.id: r for r in spec.roles}
    required = {(r.source, r.column) for r in requirements.references}
    for rel in policy.relationships:
        require((rel.source, rel.column) in required and
                rel.source in raw and rel.column in raw[rel.source][0],
                "Relationship is not a required original field")
        require(rel.target in roles and len(roles[rel.target].key) == 1,
                "Relationship needs a declared single-column target identity")
        if rel.owner is not None:
            require(rel.owner in roles and rel.source in roles[rel.owner].tables
                    and roles[rel.owner].cardinality == "record",
                    "Relationship source needs a declared record identity")
    return roles, required


def composed_options(rel, policy, roles, raw):
    """Enumerate source-schema two-leg proofs using the same M2 FK guard."""
    target = roles[rel.target]
    if rel.kind != "entity" or len(target.tables) != 1:
        return []
    parent_table, = target.tables
    parent_index = unique_nonempty_index(raw[parent_table][1], target.key[0])
    options = []
    for first in policy.relationships:
        if (first.kind != "entity" or first.source != rel.source
                or first.owner != rel.owner or first.column == rel.column):
            continue
        middle = roles[first.target]
        if (middle.id in {rel.owner, rel.target} or len(middle.tables) != 1
                or len(middle.key) != 1 or middle.cardinality != "record"):
            continue
        via, = middle.tables
        if via in {rel.source, parent_table}:
            continue
        via_index = unique_nonempty_index(raw[via][1], middle.key[0])
        for second in policy.relationships:
            if (second.kind != "entity" or second.source != via
                    or second.owner != middle.id or second.target != rel.target):
                continue
            if verified_fk_agreement(raw[rel.source][1], rel.column, first.column,
                                     via_index, second.column, parent_index):
                options.append((first, second, {
                    "source": rel.source, "column": rel.column,
                    "intermediate_source": via, "intermediate_key": middle.key[0],
                    "first_fk": first.column, "second_fk": second.column,
                    "target_source": parent_table, "target_key": target.key[0],
                    "checked_child_rows": len(raw[rel.source][1]),
                    "checked_intermediate_rows": len(via_index),
                }))
    return options


def attachment_path(wg, table, number, column, target, *, supporting_iri=None):
    """Prove attachment of a source row without inventing a primary entity.

    The row must be represented by an admitted supporting resource and
    participate in the actual FK join to the primary target. A copied
    literal FK or an unrelated edge cannot earn relationship credit.
    """
    for iri in sorted(wg.anchors.get(target, ())):
        for edge, other in wg.incident.get(iri, ()):
            if (supporting_iri is not None and other.iri != supporting_iri):
                continue
            if (wg.by_iri.get(iri) != {target} or wg.by_iri.get(other.iri) != {target}
                    or other.iri in wg.anchors[target]):
                continue
            here = edge.left if edge.left.iri == iri else edge.right
            rows, aliases = wg.lineage[other.physical_source]
            fields = tuple(aliases.get(f, f) for f in other.fields)
            target_key = wg.roles[target[0]].key[0]
            for t, n, row in rows[other.row_number]:
                if (t, n) != (table, number) or row[column] != target[1][0]:
                    continue
                for _, _, parent, parent_fields in wg.context(here, target):
                    if any(a == column and b == target_key and
                           row[a] == parent[b] == target[1][0]
                           for a, b in zip(fields, parent_fields)):
                        return [{"event": edge.index, "from": other.iri, "to": iri,
                                 "source_constraint": "required_attachment",
                                 "direction": "forward" if other == edge.left else "reverse"}]
    return None


def entity_path(wg, rel, row, roles, options):
    owner = key_for(roles[rel.owner], row)
    target = (rel.target, (row[rel.column],))
    unit = (rel.source, rel.column, owner, "relation", target)
    path, reason = wg.find(unit)
    if path is not None:
        method = ("snapshot_equivalent_fk" if any(
            step.get("source_constraint") == "snapshot_equivalent_foreign_key" for step in path)
            else "direct_or_identity_path")
        return path, method, None
    if reason == "search_limit":
        return None, reason, None
    # Each leg must be witnessed on the actual graph, and both must use
    # the very same isolated intermediate RDF identity.
    limited = False
    for first, second, proof in options:
        middle = (first.target, (row[first.column],))
        a = (first.source, first.column, owner, "relation", middle)
        b = (second.source, second.column, middle, "relation", target)
        for iri in sorted(wg.anchors.get(middle, ())):
            p1, r1 = wg.find(a, end_iris={iri})
            limited |= r1 == "search_limit"
            if p1 is None:
                continue
            p2, r2 = wg.find(b, start_iris={iri})
            limited |= r2 == "search_limit"
            if p2 is not None:
                return p1 + p2, "verified_composed_fk", proof
    return None, "search_limit" if limited else reason, None


def occurrence_coverage(required, witnessed):
    """Coverage of a declared occurrence inventory under the witness policy.

    No witness is not proof of absence under arbitrary representations.
    The uncertainty interval is for this inventory and its accepted witness
    definition, not for the manuscript's distinct entity-anchored units.
    """
    require(0 <= witnessed <= required, "Invalid occurrence coverage counts")
    return {
        "required": required, "witnessed": witnessed,
        "unconfirmed": required-witnessed,
        "witness_fraction": witnessed/required if required else None,
        "unconfirmed_fraction": (required-witnessed)/required if required else None,
    }


def evaluate_combined(spec, requirements, policy, sources, ir, graph,
                      correspondence, *, supporting=(), prepared=None, cells=None):
    """Count each nonempty required original cell exactly once.

    A declared relationship replaces (rather than adds to) the ordinary
    value obligation. Counts are row-occurrence weighted, including repeats.
    """
    prepared = prepared or {}
    sources = [Path(p) for p in sources]
    raw = {p.name: records(p) for p in sources}
    require(len(raw) == len(sources) and all(p.parent == sources[0].parent for p in sources),
            "Combined CM2 requires distinct CSV sources in one directory")
    roles, required = validate_policy(spec, requirements, policy, raw)
    require(all(t in raw and c in raw[t][0] for t,c in required), "Required field missing")
    if cells is None:
        cells = evaluate_cells(sources, ir, graph, required_fields=required, prepared=prepared)
    events = trace(ir)
    check = audit(events, graph)
    require(check["support_sets_equal"], "Assertion replay differs from materialized graph")
    lineage = original_lineage(ir, raw, prepared)
    keys = inventory(spec, sources[0].parent)
    wg = WitnessGraph(events, lineage, roles, correspondence, prepared, context_edges=supporting,
                      original_sources=raw)
    relation_map = {(r.source, r.column): r for r in policy.relationships}
    options = {k: composed_options(rel, policy, roles, raw) for k,rel in relation_map.items()}
    value_witnesses = {(w["source"], w["record"], w["column"]): w for w in cells["witnesses"]}
    groups = defaultdict(lambda: {"required": 0, "witnessed": 0})
    totals = {k: {"required": 0, "witnessed": 0} for k in ("value", "relationship")}
    witnessed, unconfirmed = [], []
    for table, column in sorted(required):
        rel = relation_map.get((table, column))
        kind = "relationship" if rel else "value"
        for n, row in enumerate(raw[table][1], 1):
            value = row[column]
            if not value:
                continue
            entry = {"source": table, "record": n, "column": column, "kind": kind}
            totals[kind]["required"] += 1
            groups[(table,column)]["required"] += 1
            if rel is None:
                hit = value_witnesses.get((table,n,column))
                evidence = {"witness": hit} if hit is not None else None
                reason = "no_recoverable_value"
            else:
                target = (rel.target, (value,))
                if target not in keys:
                    evidence, reason = None, "dangling_source_link"
                elif rel.kind == "attachment":
                    path = attachment_path(wg, table, n, column, target)
                    evidence = {"path": path, "method": "attachment"} if path else None
                    reason = "no_supported_attachment"
                else:
                    path, reason, proof = entity_path(wg, rel, row, roles, options[(table,column)])
                    evidence = {"path": path, "method": reason, "composition": proof} if path else None
            if evidence is not None:
                groups[(table,column)]["witnessed"] += 1
                totals[kind]["witnessed"] += 1
                witnessed.append({**entry, **evidence})
            else:
                unconfirmed.append({**entry, "reason": reason})
    per = [{"source": t, "column": c, **v, "score": v["witnessed"]/v["required"]}
           for (t,c),v in sorted(groups.items())]
    n = sum(v["required"] for v in totals.values())
    require(n == cells["required_fields"]["required_cells"], "Combined denominator differs from required cell inventory")
    for v in totals.values():
        v["micro"] = v["witnessed"]/v["required"] if v["required"] else None
    reasons = defaultdict(int)
    for entry in unconfirmed:
        reasons[entry["reason"]] += 1
    return {"policy": "required-occurrence-values-and-relationships-v2",
            "occurrence_coverage": occurrence_coverage(n, len(witnessed)),
            "unconfirmed_reasons": dict(sorted(reasons.items())),
            "distinct_entity_anchored_units": "not_established",
            "absence_adjudication": "not_performed",
            "required_units": n, "witnessed_units": len(witnessed),
            "unconfirmed_units": len(unconfirmed),
            "micro": len(witnessed)/n if n else None,
            "macro": sum(x["score"] for x in per)/len(per) if per else None,
            "by_kind": totals, "per_reference": per,
            "witnesses": witnessed, "unconfirmed": unconfirmed, "audit": check,
            "limitations": [
                "Operational required nonempty cell occurrence inventory; declared FK fields replace literal obligations.",
                "Value evidence is mapping-assisted recovery, not semantic predicate correctness or full structural reconstruction.",
                "Relationship evidence requires source-constrained explicit RDF paths; at most two declared FK legs (including verified snapshot-equivalent owner columns and inverse FK subject projections) plus identity-preserving steps.",
                "Attachments currently require a direct join from an admitted supporting component to an isolated primary identity.",
                "Unconfirmed units are not adjudicated absent; dangling source links remain in the denominator.",
                "Witness fractions are operational occurrence scores, not bounds on the distinct entity-anchored manuscript metric.",
                "A complete occurrence inventory does not by itself establish correct attachment of every literal value to its source entity.",
            ]}
