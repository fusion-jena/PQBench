"""Source-role population evidence using the shared mapping provenance catalog.

The independent role inventory and positive source-component rules define a
bounded operational policy. Supporting nodes are not duplicate entities;
unclassified nodes are not silently excluded. No reference KG is consulted.
"""
from collections import defaultdict, deque
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator
from rdflib import Graph, RDF, URIRef, OWL, SKOS

from kgc_eval.benchmark_contracts import ContractModel, Versioned, RelativePath, Identifier, checked_file
from kgc_eval.evaluation.source_identity import inventory, records, require
from kgc_eval.evaluation.source_equivalence import functional_key_projection
from kgc_eval.evaluation.mapping_provenance import catalog
from kgc_eval.evaluation.assertion_trace import trace, audit

def array_to_tuple(value):
    """JSON/YAML arrays encode tuples; keep strict element validation."""
    return tuple(value) if isinstance(value, list) else value


SourceField = Annotated[tuple[str, str], BeforeValidator(array_to_tuple)]
Join = Annotated[tuple[Literal["in", "out"], SourceField, SourceField],
                 BeforeValidator(array_to_tuple)]


class EvidenceRule(ContractModel):
    id: Identifier
    source: RelativePath
    kind: Literal["primary", "supporting"]
    role: Identifier
    fields: list[str] = Field(min_length=1)
    exact_key: list[str] | None = None
    any_attributes: list[str] = Field(default_factory=list)
    no_attributes: bool = False
    any_joins: list[Join] = Field(default_factory=list)
    all_joins: list[Join] = Field(default_factory=list)

    @model_validator(mode="after")
    def positive_evidence(self):
        require(bool(self.any_attributes or self.any_joins or self.all_joins
                     or (self.kind == "primary" and self.exact_key)),
                "Component rule requires positive source evidence")
        require(not (self.no_attributes and self.any_attributes),
                "Conflicting attribute requirements")
        require(len(self.fields) == len(set(self.fields)), "Duplicate projection fields")
        return self


class ComponentPolicy(Versioned):
    dataset_id: Identifier
    dataset_version: Identifier
    rules: list[EvidenceRule] = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)


def validate_policy(spec, policy, source_root):
    require((spec.dataset_id, spec.dataset_version) == (policy.dataset_id, policy.dataset_version),
            "Population component policy differs from identity inventory")
    roles = {r.id: r for r in spec.roles}
    require(len({r.id for r in policy.rules}) == len(policy.rules), "Duplicate component rule")
    raw = {}
    def header(table):
        if table not in raw:
            raw[table] = records(checked_file(Path(source_root), table))
        return set(raw[table][0])
    for rule in policy.rules:
        require(rule.role in roles and len(rule.fields) == len(roles[rule.role].key),
                "Invalid component anchor role or field projection")
        require(set(rule.fields + (rule.exact_key or []) + rule.any_attributes) <= header(rule.source),
                "Unknown component source field")
        for _, left, right in rule.any_joins + rule.all_joins:
            require(left[0] == rule.source and left[1] in header(left[0])
                    and right[1] in header(right[0]), "Invalid component join signature")
    require({r.role for r in policy.rules if r.kind == "primary"} == set(roles),
            "Every independent population role needs primary evidence rules")
    return raw


def attachment_rule(spec, policy, rule):
    """An existing positive supporting rule for a non-entity attachment table.

    The registered projection is the full owner key, with an explicit
    incoming join from its original table. Do not relax primary rules,
    record-local supporting rules, or arbitrary exact-key requirements.
    """
    if (rule.kind != "supporting" or not rule.exact_key
            or set(rule.exact_key) != set(rule.fields)
            or not rule.any_attributes or not rule.all_joins
            or any(rule.source in r.tables for r in spec.roles)
            or any(r.source == rule.source and r.kind == "primary" for r in policy.rules)):
        return False
    owner = next(r for r in spec.roles if r.id == rule.role)
    if len(owner.tables) != 1 or len(owner.key) != len(rule.fields):
        return False
    expected = {("in", (rule.source, field), (owner.tables[0], key))
                for field, key in zip(rule.fields, owner.key)}
    return expected <= set(rule.all_joins)


def attachment_key_proof(pattern, spec, policy, rule, raw):
    """Prove that a different component key never crosses source owners.

    Refinement need not be bijective: several component resources may
    represent distinct attachment records of a single owner. Use the full
    original snapshot, not only observed resources or reference matches.
    """
    if not attachment_rule(spec, policy, rule):
        return None
    if (pattern["tables"] != (rule.source,)
            or set(pattern.get("physical_sources", ())) != {rule.source}
            or not pattern["key"]):
        return None
    _, rows = raw[rule.source]
    owners = functional_key_projection(rows, pattern["key"], rule.fields, nonblank=True)
    if owners is None:
        return None
    return {"policy": "attachment_key_functionally_determines_owner_v1",
            "source": rule.source, "component_key": list(pattern["key"]),
            "owner_fields": list(rule.fields), "source_rows": len(rows),
            "distinct_component_keys": len(owners),
            "distinct_owner_keys": len(set(owners.values()))}


def matching_rules(pattern, policy, *, spec=None, raw=None):
    choices = []
    for rule in policy.rules:
        if pattern["tables"] != (rule.source,):
            continue
        if rule.exact_key is not None and set(pattern["key"]) != set(rule.exact_key):
            if spec is None or raw is None or not attachment_key_proof(pattern, spec, policy, rule, raw):
                continue
        if rule.no_attributes and pattern["attributes"]:
            continue
        if rule.any_attributes and not ({(rule.source, a) for a in rule.any_attributes}
                                        & pattern["attributes"]):
            continue
        if rule.any_joins and not (set(rule.any_joins) & pattern["joins"]):
            continue
        if not set(rule.all_joins) <= pattern["joins"]:
            continue
        choices.append(rule)
    return choices


def project(pattern, rule, raw, keys):
    """Project every original record represented by an emitted pattern key.

    Preserve overspecified and underspecified keys as many-to-many edges.
    """
    lookup = defaultdict(set)
    for row in raw[rule.source][1]:
        key = (rule.role, tuple(row[c] for c in rule.fields))
        lookup[tuple(row[c] for c in pattern["key"])].add(key)
    result = set()
    for iri, atoms in pattern["instances"].items():
        for table, values in atoms:
            require(table == rule.source and values in lookup, "Unverified component origin")
            result.update((iri, k) for k in lookup[values])
    require(all(key in keys for _, key in result), "Component projection outside source inventory")
    return result


def extract_components(spec, policy, source_root, ir, *, graph=None, prepared=None, ontology=None):
    raw = validate_policy(spec, policy, source_root)
    keys = inventory(spec, source_root)
    stage = "E1" if graph is None else "E2"
    events = trace(ir)
    if graph is None:
        graph = Graph()
        for event in events:
            graph.add(event.triple)
    check = audit(events, graph)
    require(check["support_sets_equal"], "Component extraction requires assertion replay parity")
    cat = catalog(source_root, ir, graph, prepared=prepared)
    uncertain = set(cat["unverified"])
    primary, supporting = set(), set()
    decisions = []
    for pattern in cat["patterns"]:
        matches = matching_rules(pattern, policy, spec=spec, raw=raw)
        refinements = {r.id: attachment_key_proof(pattern, spec, policy, r, raw)
                       for r in matches if r.exact_key is not None
                       and set(r.exact_key) != set(pattern["key"])}
        projections = {r.id: project(pattern, r, raw, keys) for r in matches}
        primary_rules = [r for r in matches if r.kind == "primary"]
        support_rules = [r for r in matches if r.kind == "supporting"]
        selected = primary_rules or support_rules
        options = {frozenset(projections[r.id]) for r in selected}
        # A primary rule can subsume an inline supporting attribute only
        # when both rules project exactly the same source correspondence.
        conflict = bool(primary_rules and any(
            frozenset(projections[r.id]) not in options for r in support_rules))
        accepted = len(options) == 1 and not conflict
        edges = set(next(iter(options))) if accepted else set()
        if accepted:
            (primary if primary_rules else supporting).update(edges)
        else:
            uncertain.update(pattern["instances"])
        decisions.append({"pattern": pattern["id"], "source": list(pattern["tables"]),
                          "key": list(pattern["key"]), "attributes": sorted(pattern["attributes"]),
                          "joins": sorted(pattern["joins"]), "rules": [r.id for r in matches],
                          "status": ("primary" if primary_rules else "supporting_candidate")
                          if accepted else "unresolved", "subjects": len(pattern["instances"]),
                          "projected_pairs": len(edges),
                          "attachment_key_proofs": refinements})
    by_primary, by_support = defaultdict(set), defaultdict(set)
    for iri, key in primary:
        by_primary[iri].add(key)
    for iri, key in supporting:
        by_support[iri].add(key)
    uncertain.update(set(by_primary) & set(by_support))
    incident = defaultdict(set)
    for event in events:
        s, p, o = event.triple
        if event.parent_source is not None and p != RDF.type and isinstance(o, URIRef):
            incident[str(s)].add(str(o))
            incident[str(o)].add(str(s))
    anchors = defaultdict(set)
    for iri, identities in by_primary.items():
        if len(identities) == 1 and iri not in uncertain:
            anchors[next(iter(identities))].add(iri)
    admitted = set()
    for key, seeds in anchors.items():
        pending = deque(sorted(seeds))
        seen = set(seeds)
        while pending:
            iri = pending.popleft()
            for other in incident[iri]:
                if (other not in seen and other not in uncertain
                        and by_support.get(other) == {key}):
                    seen.add(other)
                    admitted.add((other, key))
                    pending.append(other)
    admitted_subjects = {iri for iri, _ in admitted}
    observed = set(cat["observed"])
    uncertain.update(observed - set(by_primary) - admitted_subjects)
    uncertain.update(set(by_support) - admitted_subjects)
    if cat["errors"]:
        uncertain.update(observed)
    accepted = {(iri, key) for iri, key in primary if iri not in uncertain}
    known_external = ({str(s) for cls in (OWL.NamedIndividual, SKOS.Concept)
                       for s in ontology.subjects(RDF.type, cls) if isinstance(s, URIRef)}
                      if ontology is not None else set())
    object_only = {str(o) for _, p, o in graph if p != RDF.type
                   and isinstance(o, URIRef)} - observed
    external = object_only & (set(cat["external"]) | known_external)
    unknown_objects = object_only - external
    blanks = cat["blank_subjects"]
    return keys, accepted, {
        "stage": stage, "mapping_implied": stage == "E1",
        "scope": "Registered source-role evidence; primary population only, connected supporting components separately reported",
        "observed_subjects": sorted(observed), "unresolved_subjects": sorted(uncertain),
        "primary_subjects": sorted({i for i, _ in accepted}),
        "supporting_subjects": sorted(admitted_subjects - uncertain),
        "supporting_correspondence": [{"iri": i, "source_id": k} for i, k in sorted(admitted)
                                      if i not in uncertain],
        "external_object_only_iris": sorted(external),
        "unresolved_object_only_iris": sorted(unknown_objects),
        "blank_nodes": blanks, "issues": cat["errors"],
        "map_diagnostics": decisions, "audit": check,
        "withheld_correspondence_pairs": len(primary - accepted),
        "coverage_complete_under_policy": not (uncertain or unknown_objects or blanks or cat["errors"]),
        "limitations": [
            "Evidence rules specify operational source roles, not semantic identity proofs.",
            "Only positive source attributes, key projections and compiled source joins are used.",
            "Unrecognized representations remain unresolved rather than presumed missing or supporting.",
            "Supporting components require an observed parent-join path to an isolated primary identity.",
            "No reference mapping, reference graph, ontology class matching or gold answers are consulted."
        ],
    }
