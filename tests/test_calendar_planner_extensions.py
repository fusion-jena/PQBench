import copy

import pytest
from kgc_eval import cq_provenance as prov


def synthetic():
    def edge(child, target, line):
        return {
            "from": child,
            "to": target,
            "mapping_line": line,
            "target_class": "urn:Parent",
            "conditions": [
                {
                    "child_source": child + ".csv",
                    "child": "key",
                    "parent_source": "p.csv",
                    "parent": "key",
                    "physical_child_source": child + ".csv",
                    "physical_parent_source": "p.csv",
                }
            ],
        }

    graph = {
        "nodes": {
            "a": {"source": "a.csv"},
            "b": {"source": "b.csv"},
            "p": {"source": "p.csv", "template_columns": ["key"]},
            "q": {"source": "p.csv", "template_columns": ["key"]},
        },
        "edges": [edge("a", "p", 2), edge("b", "p", 3)],
    }
    req = {
        "joins": [
            {"left": ("a.csv", "key"), "right": ("b.csv", "key"), "aliases": ("a", "b")}
        ]
    }
    return req, graph


@pytest.mark.parametrize(
    "mutation",
    [
        "different_parent",
        "different_class",
        "wrong_key",
        "missing_edge",
        "derived_source",
    ],
)
def test_shared_parent_rejects_unproven_equality(mutation):
    req, graph = synthetic()
    edge = graph["edges"][1]
    if mutation == "different_parent":
        edge["to"] = "q"
    elif mutation == "different_class":
        edge["target_class"] = "urn:Other"
    elif mutation == "wrong_key":
        edge["conditions"][0]["parent"] = "other"
    elif mutation == "missing_edge":
        graph["edges"].pop()
    else:
        edge["conditions"][0]["physical_parent_source"] = "derived.csv"
    rewritten, proofs = prov.expand_shared_parent_joins(req, graph)
    assert rewritten == req and not proofs


def test_shared_parent_rejects_ambiguity():
    req, graph = synthetic()
    extra = copy.deepcopy(graph["edges"][0])
    extra["mapping_line"] = 4
    graph["edges"].append(extra)
    with pytest.raises(prov.MatchingFailure, match="Ambiguous shared parent"):
        prov.expand_shared_parent_joins(req, graph)


def test_shared_parent_accepts_matching_source_keys():
    req, graph = synthetic()
    rewritten, proofs = prov.expand_shared_parent_joins(req, graph)
    assert len(proofs) == 1
    assert len(rewritten["joins"]) == 2
    assert set(proofs[0]["required_mapping_lines"]) == {2, 3}
