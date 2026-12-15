"""Mapping-to-mapping correspondence through original source provenance.

Like the CQ representation catalog, group construction patterns and trace
source references and resolved joins. Here semantic terms are deliberately
not used as matching features. Operate on the actual compiler IR so joined
object targets and lowered enum columns are known, not guessed.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from rdflib import Graph, RDF, URIRef, BNode
from kgc_eval.benchmark_contracts import ContractError, checked_file
from kgc_eval.evaluation.source_identity import VARIABLE, records, require, subject_iri, key_partition_bijection


def catalog(source_root: Path, ir: dict, graph: Graph, *, prepared=None, identity_spec=None):
    """Catalog patterns and their observed instances; no independent role inventory."""
    prepared = prepared or {}
    maps = {tm["id"]: tm for tm in ir["triples_maps"]}
    paths = {s["id"]: Path(s["access"]) for s in ir["sources"]}
    observed = {str(s) for s in graph.subjects() if isinstance(s, URIRef)}
    enum = defaultdict(dict)
    errors = []
    for op in ir.get("source_transformations", []):
        if op.get("operation") != "enum_iri_column":
            errors.append("Unsupported compiler operation: " + str(op.get("operation")))
        else:
            enum[op["source"]][op["derived_column"]] = op["input_column"]
    cache, patterns, member = {}, {}, {}
    uncertain, external = set(), defaultdict(set)
    original_cache = {}
    from kgc_eval.evaluation.subject_aliases import subject_aliases
    aliases = subject_aliases(identity_spec, source_root, ir, graph=graph, prepared=prepared)

    def original_rows(table):
        if table not in original_cache:
            original_cache[table] = records(checked_file(source_root, table))
        return original_cache[table]

    def origin(source):
        lineage = prepared.get(source)
        return sorted(lineage.tables) if lineage else [source]

    def column(source, name):
        name = enum[source].get(name, name)
        lineage = prepared.get(source)
        return lineage.aliases.get(name, name) if lineage else name

    def fields(source, name):
        name = column(source, name)
        return {(t, name) for t in origin(source) if name in original_rows(t)[0]}

    def actual_rows(source):
        if source not in cache:
            lineage = prepared.get(source)
            header, raw = (lineage.fields, lineage.rows) if lineage else original_rows(source)
            actual_header, rows = records(paths[source])
            require(set(header) <= set(actual_header), "Compiler dropped source columns")
            def project(items):
                return Counter(tuple(r[k] for k in header) for r in items)
            require(project(raw) == project(rows), "Compiler changed prepared/original rows")
            cache[source] = rows
        return cache[source]

    def key_fields(tm):
        sm = tm["subject_map"]
        return VARIABLE.findall(sm.get("template", "")) or (
            [sm["reference"]] if sm.get("reference") else [])

    def render(sm, row):
        if sm.get("term_type") == "iri" and sm.get("reference"):
            value = row[sm["reference"]]
            require(value.startswith(("http://", "https://", "urn:")) and
                    not any(c.isspace() for c in value), "Invalid reference subject IRI")
            return value
        return subject_iri(sm, row)

    for tm_id, tm in maps.items():
        if tm_id in aliases:
            continue
        try:
            source, sm = tm["logical_source"], tm["subject_map"]
            cols = key_fields(tm)
            normalized = tuple(sorted({column(source, c) for c in cols}))
            constant = "constant" in sm
            if constant:
                render(sm, {})  # Validate the exact, bounded emission before accepting it.
            require((bool(cols) or constant) and len(normalized) == len(set(cols)),
                    "Unsupported or noninjective identity-field lineage")
            tables = tuple(origin(source))
            require(all(set(normalized) <= set(original_rows(t)[0]) for t in tables),
                    "Identity fields not present in original sources")
            pattern_key = (tables, normalized, sm.get("template", ""), sm.get("reference", ""),
                           sm.get("constant", ""))
            pattern = patterns.setdefault(pattern_key, {
                "id": f"pattern_{len(patterns)+1}", "tables": tables, "key": normalized,
                "subject_map": sm, "maps": [], "attributes": set(), "joins": set(),
                "instances": defaultdict(set), "classes": set(), "predicates": set(),
                "physical_sources": set(),
            })
            pattern["maps"].append(tm_id)
            pattern["physical_sources"].add(source)
            member[tm_id] = pattern
            rows = actual_rows(source)
            # A union/group row may correspond to either original table.
            # Only emit a qualified key if it actually occurs in that table.
            valid = {t: {tuple(r[c] for c in normalized) for r in original_rows(t)[1]}
                     for t in tables}
            for row in rows:
                try:
                    iri = render(sm, row)
                except (ContractError, KeyError) as exc:
                    # RML suppresses null-key subjects. Other unsupported
                    # templates may have emitted unknown subjects.
                    if any(row.get(c) == "" for c in cols):
                        continue
                    raise ContractError(str(exc)) from exc
                if iri not in observed:
                    continue
                emitted_types = {URIRef(pom["object_map"]["constant"])
                                 for pom in tm["predicate_object_maps"]
                                 if pom["predicate_constant"] == str(RDF.type)
                                 and pom["object_map"].get("term_type") == "iri"
                                 and "constant" in pom["object_map"]}
                if not emitted_types or not any((URIRef(iri), RDF.type, cls) in graph
                                                 for cls in emitted_types):
                    uncertain.add(iri)
                    continue
                if constant:
                    # A known IRI does not establish a source identity key.
                    # Keep its emission local; never match empty keys.
                    uncertain.add(iri)
                    pattern["instances"][iri]
                    continue
                values = tuple(row[c] for c in normalized)
                atoms = {(t, values) for t in tables if values in valid[t]}
                require(bool(atoms), "Generated subject lacks original key provenance")
                pattern["instances"][iri].update(atoms)
            for pom in tm["predicate_object_maps"]:
                pred, obj = pom["predicate_constant"], pom["object_map"]
                if pred == str(RDF.type):
                    if "constant" in obj:
                        pattern["classes"].add(obj["constant"])
                    continue
                pattern["predicates"].add(pred)
                if "parent_triples_map" in obj:
                    continue
                refs = [obj["reference"]] if "reference" in obj else []
                refs += [v["reference"] for v in obj.get("function_execution", {}).get("inputs", [])
                         if "reference" in v]
                for col in refs:
                    pattern["attributes"].update(fields(source, col))
                # Actual IRI-valued mapping emissions (not joined/generated
                # subjects). Keep exact IRI agreement, never align distinct
                # enum outputs merely because their original code agrees.
                if obj.get("term_type") == "iri" and ("reference" in obj or "constant" in obj):
                    for row in rows:
                        if any(row.get(c) == "" for c in cols):
                            continue
                        iri = render(sm, row)
                        value = obj.get("constant") or row.get(obj.get("reference"), "")
                        if value and (URIRef(iri), URIRef(pred), URIRef(value)) in graph:
                            external[value].add(tm_id)
        except (ValueError, KeyError, OSError) as exc:
            errors.append(f"{tm_id}: {exc}")
    # Fold only witnessed type/identifier aliases into their existing anchor pattern.
    # Do not reinterpret a join pointing at the alias as a join to the anchor.
    for tm_id, proof in aliases.items():
        targets = {member[a]["id"]: member[a] for a in proof["anchor_maps"] if a in member}
        if len(targets) != 1 or not set(proof["values"].values()) <= set(next(iter(targets.values()))["instances"]):
            uncertain.update(proof["values"].values())
            continue
        anchor = next(iter(targets.values()))
        anchor["maps"].append(tm_id)
        anchor["classes"].update(p["object_map"]["constant"]
                                 for p in maps[tm_id]["predicate_object_maps"]
                                 if p["predicate_constant"] == str(RDF.type))
        # The admitted identifier predicate and its target-key attribute
        # already belong to the anchor. Never add child FK attribute context.
        anchor.setdefault("subject_alias_proofs", []).append(proof)
    # Resolved compiler joins give directed source-level relation signatures.
    # Predicate/class names are retained for inspection but not in signatures.
    for tm_id, tm in maps.items():
        if tm_id not in member:
            continue
        for pom in tm["predicate_object_maps"]:
            obj = pom["object_map"]
            parent = obj.get("parent_triples_map")
            if not parent:
                continue
            if parent in aliases:
                continue  # Identity evidence is not an executed relationship witness.
            if parent not in member:
                errors.append(f"Unresolved parent pattern: {parent}")
                continue
            source, target = tm["logical_source"], maps[parent]["logical_source"]
            try:
                for j in obj["join_conditions"]:
                    for a in fields(source, j["child"]):
                        for b in fields(target, j["parent"]):
                            member[tm_id]["joins"].add(("out", a, b))
                            member[parent]["joins"].add(("in", b, a))
            except (ValueError, KeyError, OSError) as exc:
                errors.append(f"Join provenance: {exc}")
    # Population evaluation must retain proven collisions, whereas isolated
    # semantic alignment must continue to exclude them.
    collisions = set()
    for pattern in patterns.values():
        for iri, keys in pattern["instances"].items():
            by_table = defaultdict(set)
            for table, values in keys:
                by_table[table].add(values)
            if any(len(v) > 1 for v in by_table.values()):
                collisions.add(iri)
    covered = set().union(*(set(p["instances"]) for p in patterns.values()))
    uncertain.update(observed - covered)
    # Cannot attribute all emissions if any map was unsupported.
    if errors:
        uncertain.update(observed)
    return {"patterns": list(patterns.values()), "unresolved": uncertain | collisions,
            "unverified": uncertain, "key_collisions": collisions,
            "errors": errors, "observed": observed,
            "blank_subjects": sum(isinstance(s, BNode) for s in set(graph.subjects())),
            "external": {i: sorted(v) for i, v in external.items() if i not in observed}
            if not errors else {},
            "original_rows": {t: rows for t, (_, rows) in original_cache.items()}}


def distinguishing_context(candidate_pattern, reference_pattern):
    """Match source evidence without rewarding generic same-key self-joins.

    A record key may generate many RDF components. An equality from that
    key to itself is not evidence that two of those components denote the
    same entity. Keep all other shared join evidence, in its original
    direction. Do not compare ontology classes, properties or values.
    """
    attrs = {a for a in candidate_pattern["attributes"] & reference_pattern["attributes"]
             if a[1] not in candidate_pattern["key"]}
    joins = {(direction, left, right)
             for direction, left, right in candidate_pattern["joins"] & reference_pattern["joins"]
             if left != right or left[1] not in candidate_pattern["key"]}
    return attrs, joins


def select_distinguishing_pattern(candidate_pattern, supported):
    """Conservative fallback for ambiguous equal-key context.

    Require shared non-key attributes and strict evidence dominance over
    every competitor. Never resolve a tie or trade attributes for joins.
    A join-only match can be a reified relationship rather than the
    corresponding entity. Keep those cases unresolved in this fallback.
    """
    contexts = {r["id"]: distinguishing_context(candidate_pattern, r)
                for r in supported}
    winners = []
    for r in supported:
        attrs, joins = contexts[r["id"]]
        if not attrs:
            continue
        if all(attrs >= other_attrs and joins >= other_joins
               and (attrs > other_attrs or joins > other_joins)
               for rid, (other_attrs, other_joins) in contexts.items()
               if rid != r["id"]):
            winners.append(r)
    return (winners[0] if len(winners) == 1 else None), contexts


def primary_proposals(candidate_edges, reference_edges):
    """Join independently established primary source identities without choosing
    representatives among duplicates or colliding source identities."""
    refs = defaultdict(set)
    for iri, key in reference_edges:
        refs[key].add(iri)
    return {(iri, other) for iri, key in candidate_edges for other in refs[key]}


def confirmed_duplicate_groups(primary_edges, proposed, pairs, uncertain, r_uncertain):
    """Classify only independently supported isolated duplicate groups.

    As in the population scorer, a duplicate is multiple IRIs for one
    source identity. A collision, unresolved provenance, or competing
    reference identity is NOT a confirmed duplicate-only exclusion.
    No representative is selected and no triple is removed.
    """
    if primary_edges is None:
        return []
    candidate_edges, reference_edges = primary_edges
    ci, ri, ck, rk = (defaultdict(set) for _ in range(4))
    for iri, key in candidate_edges:
        ci[iri].add(key)
        ck[key].add(iri)
    for iri, key in reference_edges:
        ri[iri].add(key)
        rk[key].add(iri)
    by_c, by_r = defaultdict(set), defaultdict(set)
    for c, r in proposed:
        by_c[c].add(r)
        by_r[r].add(c)
    groups = []
    for key, ids in sorted(ck.items()):
        targets = rk[key]
        if len(ids) <= 1 or len(targets) != 1:
            continue
        r = next(iter(targets))
        if (r in r_uncertain or ri[r] != {key} or r in pairs.values()
                or by_r[r] != ids):
            continue
        if any(c in uncertain or ci[c] != {key} or c in pairs
               or by_c[c] != {r} for c in ids):
            continue
        groups.append({"source_id": key, "candidate_iris": sorted(ids),
                       "reference_iri": r, "excess_identifiers": len(ids)-1})
    return groups


def match(candidate, reference, *, primary_edges=None, group_role_proofs=None):
    """Unique key-compatible pattern, or uniquely supported source context.

    Do not optimize semantic similarity. In a tie, leave the pattern
    unresolved. Missing attributes or incorrect joins do not veto otherwise
    unique key-based correspondence. No global one-to-one optimization that
    could conceal genuine duplicate resources.
    """
    proposed = set()
    uncertain = set(candidate["unresolved"])
    r_uncertain = set(reference["unresolved"])
    choices = []
    for c in candidate["patterns"]:
        possible = [r for r in reference["patterns"]
                    if c["key"] and c["key"] == r["key"] and set(c["tables"]) & set(r["tables"])]
        key_mode = "exact"
        # Preserve exact and strict-superkey decisions. A substituted key
        # requires a complete identical original snapshot, a bidirectional
        # partition proof and independent shared source context. The
        # candidate must originate directly in the same original table;
        # the reference may use previously verified preparation lineage.
        translations = {}
        if not possible and len(c["tables"]) == 1 and c["key"]:
            table = c["tables"][0]
            rows = candidate.get("original_rows", {}).get(table, [])
            ref_rows = reference.get("original_rows", {}).get(table, [])
            if rows and rows == ref_rows:
                compatible = [r for r in reference["patterns"]
                              if r["tables"] == c["tables"] and r["key"]]
                for r in compatible:
                    if set(r["key"]) < set(c["key"]):
                        bridge = key_partition_bijection(rows, c["key"], r["key"])
                        if bridge is not None:
                            translations[r["id"]] = bridge
                            possible.append(r)
                key_mode = "verified_candidate_superkey"
                if not possible and set(c.get("physical_sources", ())) == {table}:
                    for r in compatible:
                        # Two arbitrary unique columns can coincide on a
                        # finite table. Require shared non-key attributes
                        # or a common resolved source-join signature too.
                        key_fields = set(c["key"]) | set(r["key"])
                        context = {v for v in c["attributes"] & r["attributes"]
                                   if v[1] not in key_fields}
                        if not (context or c["joins"] & r["joins"]):
                            continue
                        bridge = key_partition_bijection(rows, c["key"], r["key"])
                        if bridge is not None:
                            translations[r["id"]] = bridge
                            possible.append(r)
                    key_mode = "verified_candidate_alternative_key"
        evidence = {}
        for r in possible:
            attrs = {v for v in c["attributes"] & r["attributes"] if v[1] not in c["key"]}
            joins = c["joins"] & r["joins"]
            evidence[r["id"]] = {"attributes": sorted(attrs), "joins": sorted(joins)}
        supported = [r for r in possible if any(evidence[r["id"]].values())]
        selected = possible[0] if len(possible) == 1 else (
            supported[0] if len(supported) == 1 else None)
        selection = ("unique_key" if len(possible) == 1 else
                     "unique_shared_context" if selected is not None else None)
        distinguishing = {}
        group_proof = None
        # Independently established group membership distinguishes a
        # multi-table group pattern from its same-key constituent records.
        # All maps in this candidate pattern must have the same proof.
        proofs = [(group_role_proofs or {}).get(mid) for mid in c.get("maps", [])]
        if proofs and proofs[0] is not None and all(p == proofs[0] for p in proofs):
            proof = proofs[0]
            options = [r for r in possible if set(r["tables"]) == set(proof["tables"])
                       and set(r["key"]) == set(proof["key"])]
            if len(options) == 1 and set(c["tables"]) <= set(proof["tables"]):
                selected = options[0]
                selection = "verified_cross_table_group_join_context"
                group_proof = proof
        if selected is None and len(supported) > 1:
            selected, distinguishing = select_distinguishing_pattern(c, supported)
            if selected is not None:
                selection = "strict_distinguishing_context_dominance"
        choices.append({"candidate": c["id"], "compatible_reference_patterns": [r["id"] for r in possible],
                        "selection_policy": selection,
                        "distinguishing_context": {rid: {"attributes": sorted(attrs), "joins": sorted(joins)}
                                                   for rid, (attrs, joins) in distinguishing.items()},
                        "context_evidence": evidence,
                        "key_match_mode": key_mode if possible else None,
                        "group_role_proof": group_proof,
                        "partition_proof": ({
                            "policy": "bijective_full_original_lexical_partitions_v1",
                            "source": c["tables"][0],
                            "candidate_key": list(c["key"]),
                            "reference_key": list(selected["key"]),
                            "source_rows": len(rows),
                            "distinct_keys": len(translations[selected["id"]]),
                        } if selected is not None and selected["id"] in translations else None),
                        "selected": selected["id"] if selected else None,
                        "status": "matched_pattern" if selected else (
                            "ambiguous_pattern" if possible else "no_compatible_pattern")})
        if selected is None:
            uncertain.update(c["instances"])
            continue
        lookup = defaultdict(set)
        for iri, keys in selected["instances"].items():
            for key in keys:
                lookup[key].add(iri)
        for iri, keys in c["instances"].items():
            for key in keys:
                if key_mode in {"verified_candidate_superkey", "verified_candidate_alternative_key"}:
                    table, values = key
                    bridge = translations[selected["id"]]
                    if values not in bridge:
                        uncertain.add(iri)
                        continue
                    key = (table, bridge[values])
                proposed.update((iri, r) for r in lookup[key])
    primary_alignment = None
    if primary_edges is not None:
        candidate_edges, reference_edges = primary_edges
        c_primary = {iri for iri, _ in candidate_edges}
        r_primary = {iri for iri, _ in reference_edges}
        require(c_primary <= candidate["observed"] and r_primary <= reference["observed"],
                "Primary correspondence contains unobserved subjects")
        primary = primary_proposals(candidate_edges, reference_edges)
        # Established primary roles take precedence over a raw key match
        # to a supporting representation, including an inline attribute.
        replaced = {(c, r) for c, r in proposed if c in c_primary or r in r_primary}
        proposed.difference_update(replaced)
        proposed.update(primary)
        matched_primary = {c for c, _ in primary}
        # Only source-role evidence can resolve the earlier pattern-level
        # ambiguity. Never clear actual unverified provenance or collisions.
        uncertain.difference_update(matched_primary - set(candidate["unresolved"]))
        uncertain.update(c_primary - matched_primary)
        remaining = {c for c, _ in proposed}
        uncertain.update({c for c, _ in replaced if c not in c_primary and c not in remaining})
        for edges, blocked in ((candidate_edges, uncertain), (reference_edges, r_uncertain)):
            by_iri = defaultdict(set)
            for iri, key in edges:
                by_iri[iri].add(key)
            blocked.update(iri for iri, keys in by_iri.items() if len(keys) != 1)
        primary_alignment = {
            "policy": "independent-primary-source-role-v1",
            "candidate_primary_subjects": len(c_primary),
            "reference_primary_subjects": len(r_primary),
            "proposed_pairs": sorted(primary),
            "replaced_pattern_pairs": sorted(replaced),
            "unmatched_primary_candidate_subjects": sorted(c_primary - matched_primary),
        }
    by_c, by_r = defaultdict(set), defaultdict(set)
    for c, r in proposed:
        by_c[c].add(r)
        by_r[r].add(c)
    pairs = {c: r for c, r in sorted(proposed) if len(by_c[c]) == len(by_r[r]) == 1
             and c not in uncertain and r not in r_uncertain}
    external = sorted(set(candidate["external"]) & set(reference["external"]))
    duplicate_groups = confirmed_duplicate_groups(primary_edges, proposed, pairs,
                                                 uncertain, r_uncertain)
    return {"pairs": pairs, "pattern_decisions": choices,
            "primary_alignment": primary_alignment,
            "confirmed_duplicate_groups": duplicate_groups,
            "proposed_pairs": sorted(proposed),
            "excluded_pairs": sorted(proposed - set(pairs.items())),
            "unresolved_candidate_subjects": sorted(uncertain),
            "unresolved_reference_subjects": sorted(r_uncertain),
            "unmatched_candidate_subjects": sorted(candidate["observed"] - pairs.keys()),
            "unmatched_reference_subjects": sorted(reference["observed"] - set(pairs.values())),
            "shared_mapping_object_iris": external,
            "candidate_mapping_object_iris": sorted(candidate["external"]),
            "reference_mapping_object_iris": sorted(reference["external"]),
            "candidate_errors": candidate["errors"], "reference_errors": reference["errors"],
            "candidate_blank_subjects": candidate["blank_subjects"],
            "reference_blank_subjects": reference["blank_subjects"]}


def serializable(catalogue):
    return {"errors": catalogue["errors"], "unresolved": sorted(catalogue["unresolved"]),
            "unverified": sorted(catalogue.get("unverified", catalogue["unresolved"])),
            "key_collisions": sorted(catalogue.get("key_collisions", ())),
            "patterns": [{**{k: sorted(v) if isinstance(v, set) else v
                             for k, v in p.items() if k != "instances"},
                          "instances": {iri: sorted(keys) for iri, keys in sorted(p["instances"].items())}}
                         for p in catalogue["patterns"]],
            "external": catalogue["external"]}
