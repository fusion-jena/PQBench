from pathlib import Path

from kgc_eval.evaluation.mapping_provenance import match

ROOT = Path(__file__).resolve().parents[1]


def pattern(name, table, key, iri, attrs=(), joins=()):
    return {"id": name, "tables": (table,), "key": (key,),
            "attributes": set(attrs), "joins": set(joins),
            "instances": {iri: {(table, ("001",))}}}


def catalogue(*patterns):
    return {"patterns": patterns, "unresolved": set(), "errors": [],
            "observed": {i for p in patterns for i in p["instances"]},
            "blank_subjects": 0, "external": {}}


def test_context_resolves_same_key_without_semantic_terms():
    service = pattern("service", "calendar.csv", "service_id", "urn:r1")
    rule = pattern("rule", "calendar.csv", "service_id", "urn:r2",
                   [("calendar.csv", "monday"), ("calendar.csv", "start_date")])
    candidate = pattern("unknown", "calendar.csv", "service_id", "urn:c",
                        [("calendar.csv", "monday")])
    assert match(catalogue(candidate), catalogue(service, rule))["pairs"] == {"urn:c": "urn:r2"}
    candidate["attributes"].clear()
    assert not match(catalogue(candidate), catalogue(service, rule))["pairs"]


def test_duplicate_patterns_not_forced_into_bijection():
    r = pattern("r", "trips.csv", "trip_id", "urn:r")
    a = pattern("a", "trips.csv", "trip_id", "urn:a")
    b = pattern("b", "trips.csv", "trip_id", "urn:b")
    result = match(catalogue(a, b), catalogue(r))
    assert not result["pairs"]
    assert len(result["proposed_pairs"]) == 2




def test_generic_same_key_joins_do_not_obscure_distinguishing_attributes():
    join = ("out", ("records.csv", "id"), ("records.csv", "id"))
    value = ("records.csv", "amount")
    a = pattern("a", "records.csv", "id", "urn:a", [value], [join])
    b = pattern("b", "records.csv", "id", "urn:b", [], [join])
    c = pattern("c", "records.csv", "id", "urn:c", [value], [join])
    result = match(catalogue(c), catalogue(a,b))
    assert result["pairs"] == {"urn:c": "urn:a"}
    assert result["pattern_decisions"][0]["selection_policy"] == "strict_distinguishing_context_dominance"


def test_competing_distinguishing_fields_are_not_resolved_by_count():
    join = ("out", ("records.csv", "id"), ("records.csv", "id"))
    a = pattern("a", "records.csv", "id", "urn:a",
                [("records.csv", "a"), ("records.csv", "b")], [join])
    b = pattern("b", "records.csv", "id", "urn:b", [("records.csv", "c")], [join])
    c = pattern("c", "records.csv", "id", "urn:c",
                [("records.csv", x) for x in ("a","b","c")], [join])
    assert not match(catalogue(c), catalogue(a,b))["pairs"]


def test_distinct_cross_source_join_competes_with_attribute_evidence():
    generic = ("out", ("records.csv", "id"), ("records.csv", "id"))
    specific = ("out", ("records.csv", "fk"), ("target.csv", "pk"))
    attr = ("records.csv", "amount")
    a = pattern("a", "records.csv", "id", "urn:a", [attr], [generic])
    b = pattern("b", "records.csv", "id", "urn:b", [], [generic,specific])
    c = pattern("c", "records.csv", "id", "urn:c", [attr], [generic,specific])
    assert not match(catalogue(c), catalogue(a,b))["pairs"]


def test_join_only_context_dominance_does_not_force_component_alignment():
    generic = ("out", ("records.csv", "id"), ("records.csv", "id"))
    specific = ("out", ("records.csv", "fk"), ("target.csv", "pk"))
    a = pattern("a", "records.csv", "id", "urn:a", [], [generic,specific])
    b = pattern("b", "records.csv", "id", "urn:b", [], [generic])
    c = pattern("c", "records.csv", "id", "urn:c", [], [generic,specific])
    assert not match(catalogue(c), catalogue(a,b))["pairs"]


def test_primary_evidence_resolves_inline_attribute_ambiguity():
    a = pattern("a", "records.csv", "id", "urn:a", [("records.csv", "main")])
    b = pattern("b", "records.csv", "id", "urn:b", [("records.csv", "detail")])
    c = pattern("c", "records.csv", "id", "urn:c",
                [("records.csv", "main"), ("records.csv", "detail")])
    key = ("record", ("001",))
    assert not match(catalogue(c), catalogue(a,b))["pairs"]
    result = match(catalogue(c), catalogue(a,b),
                   primary_edges=({("urn:c",key)}, {("urn:a",key)}))
    assert result["pairs"] == {"urn:c":"urn:a"}
    assert not result["unresolved_candidate_subjects"]


def test_primary_projection_preserves_duplicate_exclusions():
    a = pattern("a", "records.csv", "id", "urn:a")
    b = pattern("b", "records.csv", "id", "urn:b")
    c = pattern("c", "records.csv", "id", "urn:c")
    key = ("record", ("001",))
    result = match(catalogue(a,b), catalogue(c),
                   primary_edges=({("urn:a",key),("urn:b",key)}, {("urn:c",key)}))
    assert not result["pairs"]
    assert len(result["excluded_pairs"]) == 2


def test_primary_evidence_cannot_override_unverified_provenance():
    a = pattern("a", "records.csv", "id", "urn:a")
    b = pattern("b", "records.csv", "id", "urn:b")
    key = ("record", ("001",))
    c = catalogue(a)
    c["unresolved"].add("urn:a")
    result = match(c, catalogue(b),
                   primary_edges=({("urn:a",key)}, {("urn:b",key)}))
    assert not result["pairs"]


def test_primary_evidence_never_pairs_a_supporting_node_with_primary():
    a = pattern("a", "records.csv", "id", "urn:a", [("records.csv", "detail")])
    b = pattern("b", "records.csv", "id", "urn:b", [("records.csv", "detail")])
    key = ("record", ("001",))
    result = match(catalogue(a), catalogue(b),
                   primary_edges=(set(), {("urn:b",key)}))
    assert not result["pairs"]
    assert result["unresolved_candidate_subjects"] == ["urn:a"]


def test_confirmed_duplicate_group_requires_independent_unambiguous_identity():
    a = pattern("a", "records.csv", "id", "urn:a")
    b = pattern("b", "records.csv", "id", "urn:b")
    r = pattern("r", "records.csv", "id", "urn:r")
    key = ("record", ("001",))
    edges = ({("urn:a",key),("urn:b",key)}, {("urn:r",key)})
    result = match(catalogue(a,b), catalogue(r), primary_edges=edges)
    assert result["pairs"] == {}
    assert result["confirmed_duplicate_groups"] == [{
        "source_id": key, "candidate_iris": ["urn:a","urn:b"],
        "reference_iri": "urn:r", "excess_identifiers": 1}]
    c = catalogue(a,b)
    c["unresolved"].add("urn:b")
    assert not match(c, catalogue(r), primary_edges=edges)["confirmed_duplicate_groups"]
    assert not match(catalogue(a,b), catalogue(r))["confirmed_duplicate_groups"]


def test_independent_group_proof_distinguishes_same_key_record_pattern():
    candidate = pattern("c", "regular.csv", "key", "urn:c")
    candidate["maps"] = ["m"]
    record = pattern("r", "regular.csv", "key", "urn:r")
    group = pattern("g", "regular.csv", "key", "urn:g")
    group["tables"] = ("exception.csv", "regular.csv")
    proof = {"role": "group", "tables": ["exception.csv", "regular.csv"], "key": ["key"]}
    assert not match(catalogue(candidate), catalogue(record, group))["pairs"]
    result = match(catalogue(candidate), catalogue(record, group), group_role_proofs={"m": proof})
    assert result["pairs"] == {"urn:c": "urn:g"}
    assert result["pattern_decisions"][0]["selection_policy"] == "verified_cross_table_group_join_context"
    # Same-role ambiguity still blocks alignment.
    other = {**group, "id": "g2", "instances": {"urn:g2": {("regular.csv", ("001",))}}}
    assert not match(catalogue(candidate), catalogue(record, group, other),
                     group_role_proofs={"m": proof})["pairs"]
