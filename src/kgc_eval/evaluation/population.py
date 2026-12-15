"""Reference-independent source population and identifier conciseness.

CN2/CN3 retain the many-to-many relation; CM3 uses the entire independent
source inventory. E1 is mapping-implied subject generation; E2 is observed
RDF. No reference graph or reference role selector is consulted.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from rdflib import Graph, URIRef, RDF, OWL, SKOS, BNode

from kgc_eval.benchmark_contracts import ContractError, checked_file
from kgc_eval.evaluation.source_identity import (
    VARIABLE, records, inventory, key_for, require, subject_iri,
)


def choose_role(spec, tables, key_columns, attributes, group_only=False):
    """Select a role using original source structure, not the predicted class.

    A sole table role can be represented even using an incorrect IRI key.
    On shared tables, distinguishing source fields take precedence over an
    exact key match (e.g. a shape point minted using only shape_id).
    """
    roles = [r for r in spec.roles if set(tables) <= set(r.tables)
             and (not group_only or r.cardinality == "group")]
    if len(roles) == 1:
        return roles[0], "unique_source_role"
    context = [r for r in roles if set(r.context_columns) & attributes]
    if len(context) == 1:
        return context[0], "distinguishing_source_attributes"
    if context:
        return None, "ambiguous_source_context"
    exact = [r for r in roles if set(r.key) == key_columns]
    if len(exact) == 1:
        return exact[0], "exact_source_key"
    return None, "ambiguous_or_unknown_source_role"


def render(sm, row):
    if sm.get("term_type") == "iri" and sm.get("reference"):
        value = row[sm["reference"]]
        require(value.startswith(("http://", "https://", "urn:")) and
                not any(c.isspace() or c in '<>"{}|\\^' for c in value), "Invalid subject reference")
        return value
    return subject_iri(sm, row)


def group_role_join_evidence(spec, source_root, ir, *, graph=None, prepared=None):
    """Recognize an otherwise ambiguous cross-table group by positive joins.

    A single-key record and a group may use identical keys in one table.
    Require the same direct IRI constructor to connect independently
    identified record roles in every constituent group table. A constructor
    can occur in multiple physical maps. A join must carry the complete
    group key unchanged; additional original-column conjuncts are retained.
    E2 requires real RDF relationship and type emissions, not just syntax.
    Never select a role by ontology class, gold, or score improvement.
    """
    from kgc_eval.evaluation.assertion_trace import trace
    prepared = prepared or {}
    group_roles = [r for r in spec.roles if r.cardinality == "group" and len(r.tables) > 1]
    if not group_roles:
        return {}
    maps = {tm["id"]: tm for tm in ir["triples_maps"]}
    enum = defaultdict(dict)
    for op in ir.get("source_transformations", []):
        if op.get("operation") != "enum_iri_column":
            return {}
        enum[op["source"]][op["derived_column"]] = op["input_column"]
    descriptions, families = {}, defaultdict(set)
    headers = {}
    try:
        # Only direct original-source constructors qualify for this rule.
        for mid, tm in maps.items():
            source = tm["logical_source"]
            if source in prepared:
                continue
            sm = tm["subject_map"]
            template = sm.get("template")
            if sm.get("term_type") != "iri" or not template:
                continue
            cols = VARIABLE.findall(template)
            if not cols or len(cols) != len(set(cols)):
                continue
            if source not in headers:
                header, original = records(checked_file(Path(source_root), source))
                access = next(s["access"] for s in ir["sources"] if s["id"] == source)
                actual_header, actual = records(Path(access))
                require(set(header) <= set(actual_header), "Group witness lost original columns")
                project = lambda rows: Counter(tuple(r[k] for k in header) for r in rows)
                require(project(original) == project(actual), "Group witness changed original rows")
                headers[source] = set(header)
            if not set(cols) <= headers[source]:
                continue
            attrs = set()
            for pom in tm["predicate_object_maps"]:
                if pom["predicate_constant"] == str(RDF.type):
                    continue
                obj = pom["object_map"]
                refs = ([obj["reference"]] if "reference" in obj else [])
                refs += [x["reference"] for x in obj.get("function_execution", {}).get("inputs", [])
                         if "reference" in x]
                attrs.update(enum[source].get(c, c) for c in refs)
            role, reason = choose_role(spec, {source}, set(cols), attrs)
            descriptions[mid] = (source, role, reason, set(cols))
            for group in group_roles:
                if (source in group.tables and set(cols) == set(group.key)
                        and (role == group or (role is None and
                             reason == "ambiguous_or_unknown_source_role"))):
                    families[(group.id, template)].add(mid)
        # No new inference unless at least one map was genuinely ambiguous.
        families = {k: v for k, v in families.items()
                    if any(descriptions[m][1] is None for m in v)}
        if not families:
            return {}
        events = trace(ir)
    except (ValueError, KeyError, OSError, StopIteration):
        # Optional evidence unavailable; keep the existing conservative result.
        return {}
    typed = defaultdict(set)
    joined = defaultdict(list)
    for event in events:
        s, pred, o = event.triple
        if graph is not None and event.triple not in graph:
            continue
        if pred == RDF.type:
            typed[event.triples_map].add(s)
        elif event.parent_source is not None and isinstance(o, URIRef):
            joined[(event.triples_map, event.pom)].append((s, o))
    proposals = defaultdict(list)
    for (gid, template), members in families.items():
        group = next(r for r in group_roles if r.id == gid)
        witnesses = []
        for mid, tm in maps.items():
            if mid not in descriptions:
                continue
            for index, pom in enumerate(tm["predicate_object_maps"], 1):
                obj = pom["object_map"]
                parent = obj.get("parent_triples_map")
                if parent not in descriptions or pom["predicate_constant"] == str(RDF.type):
                    continue
                if mid in members and parent not in members:
                    record_map = parent
                elif parent in members and mid not in members:
                    record_map = mid
                else:
                    continue
                table, role, reason, _ = descriptions[record_map]
                if (role is None or role.cardinality != "record"
                        or reason != "distinguishing_source_attributes"
                        or table not in group.tables or not set(group.key) <= set(role.key)):
                    continue
                child_table = descriptions[mid][0]
                parent_table = descriptions[parent][0]
                conditions = obj.get("join_conditions", [])
                if not ({(k, k) for k in group.key} <=
                        {(c["child"], c["parent"]) for c in conditions}):
                    continue
                if not all(c["child"] in headers[child_table] and
                           c["parent"] in headers[parent_table] for c in conditions):
                    continue
                actual = {(s, o) for s, o in joined[(mid, index)]
                          if s != o and s in typed[mid] and o in typed[parent]}
                if actual:
                    witnesses.append({"record_table": table, "record_role": role.id,
                                      "child_map": mid, "parent_map": parent,
                                      "pom": index, "join_conditions": conditions,
                                      "distinct_relationships": len(actual)})
        if {w["record_table"] for w in witnesses} != set(group.tables):
            continue
        proof = {"policy": "cross_table_group_full_key_join_context_v1",
                 "role": gid, "tables": sorted(group.tables), "key": sorted(group.key),
                 "template": template, "maps": sorted(members), "witnesses": witnesses,
                 "stage": "E1" if graph is None else "E2"}
        for mid in members:
            proposals[mid].append(proof)
    # Competing group interpretations are not resolved by counts.
    return {mid: proofs[0] for mid, proofs in proposals.items() if len(proofs) == 1}


def extract_population(spec, source_root, ir, *, graph=None, prepared=None, ontology=None):
    """Return source identities and a stage-specific many-to-many relation."""
    source_root = Path(source_root)
    prepared = prepared or {}
    keys = inventory(spec, source_root)
    maps = ir["triples_maps"]
    paths = {s["id"]: Path(s["access"]) for s in ir["sources"]}
    observed = ({str(s) for s in graph.subjects() if isinstance(s, URIRef)}
                if graph is not None else set())
    known_external = ({str(s) for cls in (OWL.NamedIndividual, SKOS.Concept)
                       for s in ontology.subjects(RDF.type, cls) if isinstance(s, URIRef)}
                      if ontology is not None else set())
    enum = defaultdict(dict)
    issues = []
    for op in ir.get("source_transformations", []):
        if op.get("operation") == "enum_iri_column":
            enum[op["source"]][op["derived_column"]] = op["input_column"]
        else:
            issues.append("Unsupported compiler operation: " + str(op.get("operation")))
    cache, edges, uncertain, external, object_iris = {}, set(), set(), set(), set()
    diagnostics = []
    from kgc_eval.evaluation.subject_aliases import subject_aliases
    aliases = subject_aliases(spec, source_root, ir, graph=graph, prepared=prepared)
    group_proofs = group_role_join_evidence(spec, source_root, ir, graph=graph, prepared=prepared)
    if not issues:
        for tm in maps:
            entry = {"map": tm["id"], "linked_rows": 0, "suppressed_blank_keys": 0}
            diagnostics.append(entry)
            try:
                source = tm["logical_source"]
                sm = tm["subject_map"]
                lineage = prepared.get(source)
                tables = set(lineage.tables) if lineage else {source}
                if source not in cache:
                    header, original = ((lineage.fields, lineage.rows) if lineage else
                                        records(checked_file(source_root, source)))
                    actual_header, actual = records(paths[source])
                    require(set(header) <= set(actual_header), "Compiler dropped original columns")
                    def project(rows):
                        return Counter(tuple(r[c] for c in header) for r in rows)
                    require(project(original) == project(actual), "Compiler changed original rows")
                    cache[source] = (header, actual)
                header, rows = cache[source]
                def original_column(col):
                    col = enum[source].get(col, col)
                    return lineage.aliases.get(col, col) if lineage else col
                cols = VARIABLE.findall(sm.get("template", "")) or (
                    [sm["reference"]] if sm.get("reference") else [])
                if "constant" in sm:
                    render(sm, {})  # Known emission; role/record identity evaluated below.
                require((bool(cols) or "constant" in sm) and (not rows or all(c in rows[0] for c in cols)),
                        "Unsupported subject key")
                key_columns = {original_column(c) for c in cols}
                attrs = set()
                types, direct_objects = set(), []
                for pom in tm["predicate_object_maps"]:
                    pred, obj = pom["predicate_constant"], pom["object_map"]
                    if pred == str(RDF.type):
                        if obj.get("term_type") == "iri" and "constant" in obj:
                            types.add(URIRef(obj["constant"]))
                        continue
                    refs = ([obj["reference"]] if "reference" in obj else [])
                    refs += [x["reference"] for x in obj.get("function_execution", {}).get("inputs", [])
                             if "reference" in x]
                    attrs.update(original_column(c) for c in refs)
                    if obj.get("term_type") == "iri" and ("reference" in obj or "constant" in obj):
                        direct_objects.append((pred, obj))
                role, reason = choose_role(spec, tables, key_columns, attrs,
                                           bool(lineage and lineage.group_only))
                proof = group_proofs.get(tm["id"])
                if proof and role is None and reason == "ambiguous_or_unknown_source_role":
                    role = next(r for r in spec.roles if r.id == proof["role"])
                    reason = "verified_cross_table_group_join_context"
                alias = aliases.get(tm["id"])
                if alias:
                    role = next(r for r in spec.roles if r.id == alias["target_role"])
                    reason = "verified_foreign_key_subject_alias"
                    entry["subject_alias_proof"] = alias
                if proof:
                    entry["group_role_proof"] = proof
                entry.update(role=role.id if role else None, role_reason=reason,
                             original_tables=sorted(tables), template_fields=sorted(key_columns),
                             attributes=sorted(attrs))
                for row in rows:
                    if any(row.get(c) == "" for c in cols):
                        entry["suppressed_blank_keys"] += 1
                        continue
                    iri = render(sm, row)
                    if graph is None:
                        observed.add(iri)
                    elif iri not in observed:
                        continue
                    # Actual class emissions prove the map emitted the resource,
                    # not that the classification is semantically correct.
                    if not types or (graph is not None and not any(
                            (URIRef(iri), RDF.type, cls) in graph for cls in types)):
                        uncertain.add(iri)
                        continue
                    if alias:
                        key = (alias["target_role"], (row[alias["foreign_key"]],))
                        require(key in keys and alias["values"].get(key[1][0]) == iri,
                                "Alias identity outside verified proof")
                        edges.add((iri, key))
                        entry["linked_rows"] += 1
                    elif role is None or not set(role.key) <= set(header):
                        uncertain.add(iri)
                    else:
                        key = key_for(role, row)
                        require(key in keys, "Source identity outside inventory")
                        edges.add((iri, key))
                        entry["linked_rows"] += 1
                    for pred, obj in direct_objects:
                        col = obj.get("reference")
                        value = obj.get("constant") or row.get(col, "")
                        if not value or (graph is not None and
                            (URIRef(iri), URIRef(pred), URIRef(value)) not in graph):
                            continue
                        object_iris.add(value)
                        # Explicit enumeration or pre-existing URI values are
                        # external resources under this scoped population policy.
                        if value in known_external or col in enum[source] or (
                                col in header and value.startswith(("http://", "https://", "urn:"))):
                            external.add(value)
            except (ValueError, KeyError, OSError) as exc:
                issues.append(f"{tm['id']}: {exc}")
    if graph is not None:
        object_iris = {str(o) for _, p, o in graph if p != RDF.type and isinstance(o, URIRef)}
        blanks = len({x for s, _, o in graph for x in (s, o) if isinstance(x, BNode)})
    else:
        blanks = 0
    object_only = object_iris - observed
    external = object_only & (external | known_external)
    unknown_objects = object_only - external
    uncertain.update(observed - {i for i, _ in edges})
    if issues:
        uncertain.update(observed)
    # Keep positive evidence for inspection but do not score links whose
    # provenance is ambiguous or affected by unsupported maps.
    accepted = {(iri, key) for iri, key in edges if iri not in uncertain}
    return keys, accepted, {
        "stage": "E1" if graph is None else "E2",
        "scope": "source-backed IRI subjects; explicit external object-only resources excluded",
        "mapping_implied": graph is None,
        "observed_subjects": sorted(observed),
        "unresolved_subjects": sorted(uncertain),
        "external_object_only_iris": sorted(external),
        "unresolved_object_only_iris": sorted(unknown_objects),
        "blank_nodes": blanks, "issues": issues, "map_diagnostics": diagnostics,
        "group_role_proofs": group_proofs,
        "withheld_correspondence_pairs": len(edges - accepted),
        "coverage_complete_under_policy": not (uncertain or unknown_objects or blanks or issues),
    }


def score_population(keys, edges, evidence):
    """Exact CN2/CN3/CM3 formulas on the established relation."""
    by_source, by_iri = defaultdict(set), defaultdict(set)
    for iri, key in edges:
        require(key in keys, "Unknown source identity")
        by_source[key].add(iri)
        by_iri[iri].add(key)
    duplicates = [{"source_id": key, "iris": sorted(ids)}
                  for key, ids in sorted(by_source.items()) if len(ids) > 1]
    collisions = [{"iri": iri, "source_ids": sorted(ids)}
                  for iri, ids in sorted(by_iri.items()) if len(ids) > 1]
    n, pairs, ids = len(by_source), len(edges), len(by_iri)
    complete = evidence["coverage_complete_under_policy"]
    # Unknown emissions must not yield a false perfect or false zero score.
    def metric(num, den):
        value = num / den if den else None
        return {"numerator": num, "denominator": den,
                "score": value if complete else None, "evidence_score": value,
                "status": ("computed" if complete else "partial") if value is not None
                          else "undefined"}
    result = {
        "CN2": {**metric(n, pairs), "excess_identifiers": pairs - n,
                "duplicated_source_entities": len(duplicates), "duplicates": duplicates},
        "CN3": {**metric(ids - len(collisions), ids), "colliding_identifiers": len(collisions),
                "excess_source_entities_merged": pairs - ids, "collisions": collisions},
    }
    if evidence["stage"] == "E2":
        result["CM3"] = {**metric(n, len(keys)), "source_entities": len(keys),
                         "represented_source_entities": n,
                         "unconfirmed_source_entities": sorted(keys - by_source.keys()),
                         "missing_entities": len(keys) - n if complete else None,
                         "note": "Unconfirmed is not necessarily absent when correspondence is unresolved."}
    return result
