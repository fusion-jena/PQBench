"""Conservative cross-table supporting correspondence for semantic scoring.

Reuse the GTFS instance-level witness graph, original-row lineage and
source identity inventory. A bridge is a supporting node on a two-edge
path for a declared, bijective source relationship. It is not a primary
entity, and does not change the independent population policy.
"""
from collections import defaultdict
from pathlib import Path

from kgc_eval.evaluation.assertion_trace import trace, audit
from kgc_eval.evaluation.information_units import original_lineage
from kgc_eval.evaluation.relationship_paths import WitnessGraph
from kgc_eval.evaluation.source_identity import (
    records, require, key_for, unique_nonempty_index,
)


def isolated_index(edges):
    by_iri, by_key = defaultdict(set), defaultdict(set)
    for iri, key in edges:
        by_iri[iri].add(key)
        by_key[key].add(iri)
    return {iri: key for iri, keys in by_iri.items() if len(keys) == 1
            for key in keys if len(by_key[key]) == 1}


def bridge_obligations(spec, policy, raw):
    """Only total, bijective FK relationships over the original snapshot.

    This rejects split/grouped relationship roles and accidental equality
    of keys across tables. It does not infer a foreign key from values.
    """
    require((spec.dataset_id, spec.dataset_version) ==
            (policy.dataset_id, policy.dataset_version), "Relationship policy dataset mismatch")
    roles = {r.id: r for r in spec.roles}
    obligations = {}
    for rel in policy.relationships:
        if rel.kind != "entity" or rel.owner == rel.target:
            continue
        owner, target = roles[rel.owner], roles[rel.target]
        if (owner.cardinality != "record" or target.cardinality != "record"
                or owner.tables != [rel.source] or len(target.tables) != 1
                or len(target.key) != 1 or target.tables[0] == rel.source):
            continue
        child = raw[rel.source][1]
        parent = raw[target.tables[0]][1]
        fk = unique_nonempty_index(child, rel.column)
        pk = unique_nonempty_index(parent, target.key[0])
        if fk is None or pk is None or set(fk) != set(pk):
            continue
        for row in child:
            left = key_for(owner, row)
            right = (target.id, (row[rel.column],))
            signature = (rel.source, rel.column, left, right)
            obligations.setdefault((left, right), set()).add(signature)
    return obligations


def bridge_catalog(spec, policy, source_root, ir, graph, primary, supporting,
                   catalogue, *, prepared=None):
    """Return observed, source-constrained two-anchor bridge signatures.

    Require an admitted supporting component, no distinguishing source
    attributes of its own, exactly two observed join neighbors, and
    isolated primary endpoints. Both join events must satisfy the same
    declared relationship: one identity-preserving leg and one FK leg.
    No predicate/class names are compared. A fused multi-component path
    or a non-bijective source relationship is deliberately not resolved.
    """
    prepared = prepared or {}
    raw = {p.name: records(p) for p in Path(source_root).glob("*.csv")}
    obligations = bridge_obligations(spec, policy, raw)
    roles = {r.id: r for r in spec.roles}
    events = trace(ir)
    require(audit(events, graph)["support_sets_equal"], "Bridge replay differs from graph")
    lineage = original_lineage(ir, raw, prepared)
    primary = set(primary)
    supporting = set(supporting)
    anchors = isolated_index(primary)
    # Many supporting resources can share one source identity. Only
    # require each supporting IRI to have an unambiguous owner.
    support_by_iri = defaultdict(set)
    for iri, key in supporting:
        support_by_iri[iri].add(key)
    blocked = set(catalogue["unresolved"])
    attributed = set()
    for pattern in catalogue["patterns"]:
        if any(col not in pattern["key"] for _, col in pattern["attributes"]):
            attributed.update(pattern["instances"])
    wg = WitnessGraph(events, lineage, roles, primary, prepared, context_edges=supporting)
    result = defaultdict(set)
    # Index direct graph adjacency, including non-parent-map assertions.
    # An additional unverified neighbor makes this simple bridge ambiguous.
    from rdflib import URIRef, RDF
    neighbors = defaultdict(set)
    for s, p, o in graph:
        if p != RDF.type and isinstance(s, URIRef) and isinstance(o, URIRef) and s != o:
            neighbors[str(s)].add(str(o))
            neighbors[str(o)].add(str(s))
    for iri, keys in support_by_iri.items():
        if len(keys) != 1 or iri in blocked or iri in attributed or iri in anchors:
            continue
        adjacent = neighbors[iri]
        if len(adjacent) != 2 or not adjacent <= anchors.keys():
            continue
        a, b = sorted(adjacent)
        for left_iri, right_iri in ((a,b),(b,a)):
            left, right = anchors[left_iri], anchors[right_iri]
            if next(iter(keys)) not in (left,right):
                continue
            for signature in obligations.get((left,right), ()):
                table, column, _, _ = signature
                left_edges, right_edges = [], []
                for edge, other in wg.incident.get(iri, ()):
                    here = edge.left if edge.left.iri == iri else edge.right
                    if other.iri == left_iri:
                        left_edges.append((other, here))
                    elif other.iri == right_iri:
                        right_edges.append((here, other))
                if next(iter(keys)) == left:
                    valid = (any(wg.same_context(x,y,left,table) for x,y in left_edges)
                             and any(wg.crosses(x,y,table,column,left,right) for x,y in right_edges))
                else:
                    valid = (any(wg.crosses(x,y,table,column,left,right) for x,y in left_edges)
                             and any(wg.same_context(x,y,right) for x,y in right_edges))
                if valid:
                    result[iri].add(signature)
    return dict(result)


def bridge_proposals(candidate, reference):
    """All compatible proposals, including competing bridges; never pick a tie."""
    reverse = defaultdict(set)
    for iri, signatures in reference.items():
        for signature in signatures:
            reverse[signature].add(iri)
    return {(iri, other) for iri, signatures in candidate.items()
            for signature in signatures for other in reverse[signature]}


def extend_alignment(result, candidate_bridges, reference_bridges,
                     candidate_catalogue, reference_catalogue):
    """Conservative supplement to the existing isolated GTFS projection.

    Existing proposed correspondences are not replaced. Bridge conflicts
    remain unresolved. Record the full competing bridge evidence.
    """
    proposed = bridge_proposals(candidate_bridges, reference_bridges)
    by_c, by_r = defaultdict(set), defaultdict(set)
    for c,r in proposed:
        by_c[c].add(r)
        by_r[r].add(c)
    existing = {tuple(p) for p in result["proposed_pairs"]}
    occupied_c = {c for c,_ in existing}
    occupied_r = {r for _,r in existing}
    accepted = {(c,r) for c,r in proposed
                if len(by_c[c]) == len(by_r[r]) == 1
                and len(candidate_bridges[c]) == len(reference_bridges[r]) == 1
                and c not in occupied_c and r not in occupied_r
                and c not in candidate_catalogue["unresolved"]
                and r not in reference_catalogue["unresolved"]}
    result["pairs"].update(dict(accepted))
    result["proposed_pairs"] = sorted(existing | accepted)
    result["unresolved_candidate_subjects"] = sorted(
        set(result["unresolved_candidate_subjects"]) - {c for c,_ in accepted})
    result["unmatched_candidate_subjects"] = sorted(
        candidate_catalogue["observed"] - result["pairs"].keys())
    result["unmatched_reference_subjects"] = sorted(
        reference_catalogue["observed"] - set(result["pairs"].values()))
    result["supporting_alignment"] = {
        "policy": "bijective-source-fk-two-anchor-bridge-v1",
        "candidate_bridges": {k: sorted(v) for k,v in sorted(candidate_bridges.items())},
        "reference_bridges": {k: sorted(v) for k,v in sorted(reference_bridges.items())},
        "proposed_pairs": sorted(proposed),
        "accepted_pairs": sorted(accepted),
        "unaccepted_pairs": sorted(proposed - accepted),
    }
    return result


def same_owner_components(spec, source_root, ir, graph, primary, supporting,
                          catalogue, *, prepared=None):
    """Eligible attribute-free record components and verified directed joins.

    Owner equality alone is insufficient. Retain actual full-key,
    same-original-record joins to admitted components.
    """
    prepared = prepared or {}
    raw = {p.name: records(p) for p in Path(source_root).glob("*.csv")}
    events = trace(ir)
    require(audit(events, graph)["support_sets_equal"], "Component replay differs from graph")
    lineage = original_lineage(ir, raw, prepared)
    roles = {r.id: r for r in spec.roles}
    primary, supporting = set(primary), set(supporting)
    wg = WitnessGraph(events, lineage, roles, primary, prepared, context_edges=supporting)
    blocked = set(catalogue["unresolved"])
    by_pattern = defaultdict(list)
    for pattern in catalogue["patterns"]:
        for iri in pattern["instances"]:
            by_pattern[iri].append(pattern)
    eligible = {}
    for iri, owner in supporting:
        if iri in blocked or wg.by_iri[iri] != {owner} or len(by_pattern[iri]) != 1:
            continue
        role, pattern = roles[owner[0]], by_pattern[iri][0]
        if (role.cardinality != "record" or len(role.tables) != 1
                or pattern["tables"] != tuple(role.tables)
                or set(pattern["key"]) != set(role.key)
                or any(col not in role.key for _, col in pattern["attributes"])
                or pattern["instances"][iri] != {(role.tables[0], tuple(owner[1][role.key.index(k)]
                                                for k in pattern["key"]))}):
            continue
        links = set()
        for edge, other in wg.incident.get(iri, ()):
            if other.iri in blocked or wg.by_iri.get(other.iri) != {owner}:
                continue
            here = edge.left if edge.left.iri == iri else edge.right
            if wg.same_context(here, other, owner, role.tables[0]):
                links.add(("out" if here == edge.left else "in", other.iri))
        if links:
            eligible[iri] = (owner, links)
    return eligible


def extend_same_owner_alignment(result, candidate, reference,
                                candidate_catalogue, reference_catalogue):
    """Extend from established pairs, never use identical IRI strings.

    At each round compare a nonempty exact directed context to already
    aligned same-owner neighbors. Require uniqueness across all eligible
    components, including previously matched ones, and never replace a
    proposal. Actual provenance errors and collisions cannot be cleared.
    """
    occupied = {tuple(p) for p in result["proposed_pairs"]}
    rounds = []
    while True:
        pairs = result["pairs"]
        cindex, rindex = defaultdict(set), defaultdict(set)
        matched_reference = set(pairs.values())
        for iri, (owner, links) in candidate.items():
            context = frozenset((direction, pairs[neighbor])
                                for direction, neighbor in links if neighbor in pairs)
            if context:
                cindex[(owner, context)].add(iri)
        for iri, (owner, links) in reference.items():
            context = frozenset((direction, neighbor)
                                for direction, neighbor in links if neighbor in matched_reference)
            if context:
                rindex[(owner, context)].add(iri)
        proposed = {(c, r) for key in cindex.keys() & rindex.keys()
                    for c in cindex[key] for r in rindex[key]}
        c_used = {c for c, _ in occupied}
        r_used = {r for _, r in occupied}
        accepted = {(c,r) for key in cindex.keys() & rindex.keys()
                    if len(cindex[key]) == len(rindex[key]) == 1
                    for c in cindex[key] for r in rindex[key]
                    if c not in c_used and r not in r_used
                    and c not in candidate_catalogue["unresolved"]
                    and r not in reference_catalogue["unresolved"]}
        if not accepted:
            break
        rounds.append({"proposed_pairs": sorted(proposed), "accepted_pairs": sorted(accepted)})
        result["pairs"].update(dict(accepted))
        occupied.update(accepted)
    accepted = {tuple(pair) for step in rounds for pair in step["accepted_pairs"]}
    result["proposed_pairs"] = sorted(occupied)
    result["unresolved_candidate_subjects"] = sorted(
        set(result["unresolved_candidate_subjects"]) - {c for c,_ in accepted})
    result["unresolved_reference_subjects"] = sorted(
        set(result["unresolved_reference_subjects"]) - {r for _,r in accepted})
    result["unmatched_candidate_subjects"] = sorted(
        candidate_catalogue["observed"] - result["pairs"].keys())
    result["unmatched_reference_subjects"] = sorted(
        reference_catalogue["observed"] - set(result["pairs"].values()))
    result["same_owner_alignment"] = {
        "policy": "isolated-directed-same-record-component-context-v1",
        "candidate_eligible": len(candidate), "reference_eligible": len(reference),
        "rounds": rounds, "accepted_pairs": sorted(accepted),
    }
    return result


def attachment_footprints(spec, policy, catalogue, supporting):
    """Describe admitted attachment components by their original record set.

    A row-specific component and an owner-grouped component are comparable
    only if their full source footprints coincide. For a split/merge, retain
    competing structural evidence without constructing a synthetic RDF node.
    """
    from kgc_eval.evaluation.population_components import matching_rules, attachment_key_proof
    raw = {table: (list(rows[0]), rows)
           for table, rows in catalogue["original_rows"].items() if rows}
    by_iri = defaultdict(set)
    for iri, owner in supporting:
        by_iri[iri].add(owner)
    by_pattern = defaultdict(list)
    for pattern in catalogue["patterns"]:
        for iri in pattern["instances"]:
            by_pattern[iri].append(pattern)
    result = defaultdict(set)
    for pattern in catalogue["patterns"]:
        if len(pattern["tables"]) != 1 or pattern["tables"][0] not in raw:
            continue
        table = pattern["tables"][0]
        # All positive rule conditions still apply. Only explicitly
        # registered attachment projections may supply these signatures.
        matches = matching_rules(pattern, policy, spec=spec, raw=raw)
        for rule in matches:
            if not attachment_key_proof(pattern, spec, policy, rule, raw):
                continue
            rows = raw[table][1]
            row_sets = defaultdict(set)
            for i, row in enumerate(rows):
                row_sets[tuple(row[c] for c in pattern["key"])].add(i)
            for iri, atoms in pattern["instances"].items():
                if (iri in catalogue["unresolved"] or len(by_pattern[iri]) != 1
                        or len(by_iri[iri]) != 1):
                    continue
                owner = next(iter(by_iri[iri]))
                if owner[0] != rule.role or not atoms or any(t != table or k not in row_sets for t,k in atoms):
                    continue
                footprint = frozenset().union(*(row_sets[k] for _,k in atoms))
                if not footprint or any(tuple(rows[i][c] for c in rule.fields) != owner[1]
                                        for i in footprint):
                    continue
                result[iri].add((rule.id, table, owner, tuple(sorted(footprint))))
    return {i: signatures for i, signatures in result.items() if len(signatures) == 1}


def extend_attachment_alignment(result, candidate, reference,
                                candidate_catalogue, reference_catalogue):
    """Admit isolated equal-footprint pairs; report unequal granularity."""
    # Ordinals have meaning only under identical verified original snapshots.
    tables = {signature[1] for side in (candidate, reference)
              for signatures in side.values() for signature in signatures}
    verified = {t for t in tables
                if candidate_catalogue["original_rows"].get(t)
                and candidate_catalogue["original_rows"][t] == reference_catalogue["original_rows"].get(t)}
    candidate = {i: v for i,v in candidate.items() if next(iter(v))[1] in verified}
    reference = {i: v for i,v in reference.items() if next(iter(v))[1] in verified}
    proposed = bridge_proposals(candidate, reference)
    by_c, by_r = defaultdict(set), defaultdict(set)
    for c,r in proposed:
        by_c[c].add(r)
        by_r[r].add(c)
    occupied = {tuple(p) for p in result["proposed_pairs"]}
    c_used, r_used = {c for c,_ in occupied}, {r for _,r in occupied}
    accepted = {(c,r) for c,r in proposed if len(by_c[c]) == len(by_r[r]) == 1
                and c not in c_used and r not in r_used
                and c not in candidate_catalogue["unresolved"]
                and r not in reference_catalogue["unresolved"]}
    result["pairs"].update(dict(accepted))
    result["proposed_pairs"] = sorted(occupied | accepted)
    result["unresolved_candidate_subjects"] = sorted(
        set(result["unresolved_candidate_subjects"]) - {c for c,_ in accepted})
    result["unresolved_reference_subjects"] = sorted(
        set(result["unresolved_reference_subjects"]) - {r for _,r in accepted})
    result["unmatched_candidate_subjects"] = sorted(
        candidate_catalogue["observed"] - result["pairs"].keys())
    result["unmatched_reference_subjects"] = sorted(
        reference_catalogue["observed"] - set(result["pairs"].values()))
    # Report structurally different footprints with the same owner.
    # Do not mark them duplicates or align one candidate arbitrarily.
    def groups(side):
        index = defaultdict(dict)
        for iri, signatures in side.items():
            rule, table, owner, footprint = next(iter(signatures))
            index[(rule,table,owner)][iri] = list(footprint)
        return index
    cg, rg = groups(candidate), groups(reference)
    different = [{"rule": k[0], "source": k[1], "owner": k[2],
                  "candidate_footprints": cg[k], "reference_footprints": rg[k]}
                 for k in sorted(cg.keys() & rg.keys())
                 if sorted(cg[k].values()) != sorted(rg[k].values())]
    result["attachment_alignment"] = {
        "policy": "isolated_equal_original_record_footprint_v1",
        "verified_sources": sorted(verified),
        "candidate_eligible": len(candidate), "reference_eligible": len(reference),
        "proposed_pairs": sorted(proposed), "accepted_pairs": sorted(accepted),
        "different_granularity": different,
    }
    return result
