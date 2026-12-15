"""Verified two-edge source-key paths: direction, coverage, identity, ambiguity."""
import csv

import pytest

from kgc_eval import cq_provenance as prov


def fixture(tmp_path, *, middle=("A", "B"), wrong_identity=False, duplicate=False):
    for name, header, data in [
        ("events.csv", ["event", "service"], [("E1", "A"), ("E2", "B")]),
        ("changes.csv", ["service", "day"], [("A", "1"), ("A", "2"), ("B", "1")]),
        ("keys.csv", ["key"], [(v,) for v in middle]),
    ]:
        with (tmp_path / name).open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([header, *data])
    def node(file, cols, suffix):
        return {"source": file, "physical_sources": [file], "template_columns": cols,
                "template": "https://example.org/" + suffix}
    nodes = {
        "event": node("events.csv", ["event"], "e/{event}"),
        "key": node("keys.csv", ["key"], "k/{key}"),
        "change": node("changes.csv", ["day"] if wrong_identity else ["day", "service"],
                       "c/{day}" if wrong_identity else "c/{service}/{day}"),
    }
    def edge(origin, target, child, cc, parent, pc, line):
        return {"from": origin, "to": target, "mapping_line": line,
                "conditions": [{"child_source": child, "child": cc,
                                "parent_source": parent, "parent": pc,
                                "physical_child_source": child,
                                "physical_parent_source": parent}]}
    edges = [edge("event", "key", "events.csv", "service", "keys.csv", "key", 2),
             edge("key", "change", "keys.csv", "key", "changes.csv", "service", 3)]
    if duplicate:
        edges.append(dict(edges[-1], mapping_line=4))
    req = {"joins": [{"left": ("events.csv", "service"),
                      "right": ("changes.csv", "service"), "aliases": ("e", "c")}]}
    return req, {"nodes": nodes, "edges": edges}


def test_mixed_direction_full_source_key_path(tmp_path):
    req, graph = fixture(tmp_path)
    rewritten, proofs = prov.expand_verified_shared_key_paths(req, graph, {}, tmp_path, "csv")
    assert len(req["joins"]) == 1
    assert len(rewritten["joins"]) == 2
    proof, = proofs
    assert proof["required_mapping_lines"] == [2, 3]
    assert proof["covered_join_keys"] == 2
    assert proof["checked_endpoint_rows"] == [2, 3]


@pytest.mark.parametrize("opts", [
    {"middle": ("A",)}, {"middle": ("A", "A", "B")}, {"wrong_identity": True},
])
def test_unverified_path_is_not_added(tmp_path, opts):
    req, graph = fixture(tmp_path, **opts)
    rewritten, proofs = prov.expand_verified_shared_key_paths(req, graph, {}, tmp_path, "csv")
    assert rewritten == req
    assert proofs == []


def test_absent_mapping_edge_is_not_reconstructed(tmp_path):
    req, graph = fixture(tmp_path)
    graph["edges"].pop()
    assert prov.expand_verified_shared_key_paths(req, graph, {}, tmp_path, "csv") == (req, [])


def test_distinct_paths_remain_ambiguous(tmp_path):
    req, graph = fixture(tmp_path, duplicate=True)
    with pytest.raises(prov.MatchingFailure, match="Ambiguous verified shared-key path"):
        prov.expand_verified_shared_key_paths(req, graph, {}, tmp_path, "csv")
