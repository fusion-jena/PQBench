"""CQ planning and normalization share the graph evaluator's superkey proof."""
import pytest

from kgc_eval import cq_shared as shared
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_multihop_rows as multihop


ROWS = [
    {"trip_id": "T", "seq": "1", "stop_id": "A"},
    {"trip_id": "T", "seq": "2", "stop_id": "B"},
    {"trip_id": "T", "seq": "", "stop_id": "C"},
]
KEY = ["trip_id", "seq"]
TEMPLATE = "https://example.org/event/{trip_id}/{seq}/{stop_id}"


def test_superkey_lookup_preserves_original_keys_and_suppresses_blank_rows():
    result, suppressed = shared.superkey_iri_lookup(ROWS, TEMPLATE, KEY)
    assert result == {
        "https://example.org/event/T/1/A": ("T", "1"),
        "https://example.org/event/T/2/B": ("T", "2"),
    }
    assert suppressed == 1


def test_superkey_rejects_split_even_if_conflicting_row_not_emitted():
    rows = ROWS + [{"trip_id": "T", "seq": "1", "stop_id": "D"}]
    with pytest.raises(shared.QueryPlanError, match="superkey"):
        shared.superkey_iri_lookup(rows, TEMPLATE, KEY)


def test_superkey_rejects_rendered_iri_collision():
    rows = [{"a": "x", "b": "yz"}, {"a": "xy", "b": "z"}]
    with pytest.raises(shared.QueryPlanError, match="collision"):
        shared.superkey_iri_lookup(rows, "https://example.org/{a}{b}", ["a"])


def test_role_selection_requires_complete_source_evidence():
    spec = {"source": "s", "identity_columns": KEY}
    req = {"roles": {"event": spec}, "tables": {"s": {"file": "events.csv"}}}
    graph = {"nodes": {"candidate": {
        "source": "events.csv", "template": TEMPLATE,
        "template_columns": ["trip_id", "seq", "stop_id"],
        "direct_rows": [{"Data Reference": "events.csv seq"}],
    }}, "edges": []}
    with pytest.raises(provenance.MatchingFailure):
        provenance.find_role_nodes(req, graph)
    assert provenance.find_role_nodes(req, graph, source_records={"s": ROWS}) == {
        "event": "candidate"}


def test_projected_superkey_does_not_restore_suppressed_records():
    q = {"answer": {"select": ["event"]}, "source": {
        "tables": {"s": {"file": "events.csv"}},
        "entity_roles": {"event": {"source": "s", "identity_columns": KEY}}}}
    plan = {"nodes": {"n": {"template": TEMPLATE}}, "roles": {"event": "n"},
            "prepared_identity_roles": {}, "superkey_identity_roles": {
                "event": {"source_file": "events.csv"}}}
    lookups, evidence = multihop.role_lookups(q, plan, {"s": ROWS}, None, None, None)
    assert len(lookups["event"]) == 2
    assert evidence["event"]["suppressed_blank_template_rows"] == 1


# A different key can preserve the original partition without containing it.
ALTERNATIVE = "https://example.org/event/{trip_id}/{stop_id}"


def test_alternative_key_preserves_raw_identity_and_blank_original_key():
    assert not shared.verified_superkey(ROWS, ["trip_id", "stop_id"], KEY)
    assert shared.verified_alternative_key(ROWS, ["trip_id", "stop_id"], KEY)
    result, suppressed = shared.alternative_key_iri_lookup(ROWS, ALTERNATIVE, KEY)
    assert result == {
        "https://example.org/event/T/A": ("T", "1"),
        "https://example.org/event/T/B": ("T", "2"),
        "https://example.org/event/T/C": ("T", ""),
    }
    assert suppressed == 0


@pytest.mark.parametrize("extra", [
    {"trip_id": "T", "seq": "1", "stop_id": "D"},  # split
    {"trip_id": "T", "seq": "3", "stop_id": "A"},  # merge
])
def test_alternative_key_rejects_non_equivalent_partitions(extra):
    with pytest.raises(shared.QueryPlanError, match="alternative source identity"):
        shared.alternative_key_iri_lookup(ROWS + [extra], ALTERNATIVE, KEY)


def test_alternative_key_requires_full_source_columns_and_rendering_without_collisions():
    assert not shared.verified_alternative_key([], ["stop_id"], KEY)
    assert not shared.verified_alternative_key([{"stop_id": "A"}], ["stop_id"], KEY)
    rows = [{"id": "1", "a": "x", "b": "yz"}, {"id": "2", "a": "xy", "b": "z"}]
    with pytest.raises(shared.QueryPlanError, match="collision"):
        shared.alternative_key_iri_lookup(rows, "https://example.org/{a}{b}", ["id"])


def test_alternative_role_needs_original_key_mapping_and_full_source_snapshot():
    req = {"roles": {"event": {"source": "s", "identity_columns": KEY}},
           "tables": {"s": {"file": "events.csv"}}}
    node = {"source": "events.csv", "physical_sources": ["events.csv"],
            "template": ALTERNATIVE, "template_columns": ["trip_id", "stop_id"],
            "direct_rows": [{"Data Reference": "events.csv seq"}]}
    graph = {"nodes": {"candidate": node}, "edges": []}
    assert provenance.find_role_nodes(req, graph, source_records={"s": ROWS}) == {
        "event": "candidate"}
    with pytest.raises(provenance.MatchingFailure):
        provenance.find_role_nodes(req, graph)
    node["direct_rows"] = [{"Data Reference": "events.csv seq", "Function Name": "custom:transform"}]
    with pytest.raises(provenance.MatchingFailure):
        provenance.find_role_nodes(req, graph, source_records={"s": ROWS})
    node["direct_rows"] = [{"Data Reference": "events.csv stop_id"}]
    with pytest.raises(provenance.MatchingFailure):
        provenance.find_role_nodes(req, graph, source_records={"s": ROWS})


def test_projected_alternative_key_is_identity_alignment_not_answer_reconstruction():
    q = {"answer": {"select": ["event"]}, "source": {
        "tables": {"s": {"file": "events.csv"}},
        "entity_roles": {"event": {"source": "s", "identity_columns": KEY}}}}
    plan = {"nodes": {"n": {"template": ALTERNATIVE}}, "roles": {"event": "n"},
            "prepared_identity_roles": {}, "alternative_key_identity_roles": {
                "event": {"source_file": "events.csv"}}}
    lookups, evidence = multihop.role_lookups(q, plan, {"s": ROWS}, None, None, None)
    assert evidence["event"]["status"] == "verified_candidate_alternative_key"
    assert lookups["event"]["https://example.org/event/T/C"] == ("T", "")
    # Actual RDF bindings, not the lookup, determine which rows are returned.
    from rdflib import Graph, URIRef
    from rdflib.namespace import RDF
    graph = Graph()
    cls = URIRef("https://example.org/Event")
    graph.add((URIRef("https://example.org/event/T/A"), RDF.type, cls))
    graph.add((URIRef("https://example.org/event/T/B"), RDF.type, cls))
    result = list(graph.query("SELECT ?event WHERE { ?event a <https://example.org/Event> }"))
    assert {lookups["event"][str(row[0])] for row in result} == {("T", "1"), ("T", "2")}
