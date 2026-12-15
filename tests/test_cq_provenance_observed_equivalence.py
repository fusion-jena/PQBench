"""Graph-evidenced role equivalence without ontology or CQ-specific heuristics."""
import csv
import json

import pytest
import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_provenance as prov

NS = "https://example.org/role-witness/"


def fixture(tmp_path, second_pairs):
    for file, header, rows in [
        ("left.csv", ["key", "fk"], [("A", "X"), ("B", "Y")]),
        ("right.csv", ["key"], [("X",), ("Y",)]),
    ]:
        with (tmp_path / file).open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([header, *rows])
    q = {"id": "T01", "source": {
        "tables": {"a": {"file": "left.csv", "columns": ["key", "fk"]},
                   "b": {"file": "right.csv", "columns": ["key"]}},
        "joins": [{"left": "a.fk", "right": "b.key", "kind": "inner"}],
        "entity_roles": {"left": {"source": "a", "identity_columns": ["key"]},
                         "right": {"source": "b", "identity_columns": ["key"]}},
        "value_bindings": {}}, "parameters": {}, "conditions": [],
        "answer": {"kind": "rows", "select": ["left", "right"], "distinct": True}}
    annotation = tmp_path / "annotations.yaml"
    annotation.write_text(yaml.safe_dump({"questions": [q]}), encoding="utf-8")
    fields = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
              "Subject Generation", "Join", "Datatype", "Language Annotations",
              "Function Name", "Function Output", "Object Term Type"]
    rows = [
        ["left.csv fk", NS+"links", NS+"First", NS+"Right", NS+"first/{key}",
         "left.csv fk = right.csv key", "", "", "", "", ""],
        ["left.csv fk", NS+"links", NS+"Second", NS+"Right", NS+"second/{key}",
         "left.csv fk = right.csv key", "", "", "", "", ""],
        ["right.csv key", NS+"key", NS+"Right", "", NS+"right/{key}",
         "", str(XSD.string), "", "", "", ""],
    ]
    mapping = tmp_path / "mapping.csv"
    with mapping.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([fields, *rows])
    prefixes = tmp_path / "prefixes.ttl"
    prefixes.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    g = Graph()
    for key in ("X", "Y"):
        right = URIRef(NS+"right/"+key)
        g.add((right, RDF.type, URIRef(NS+"Right")))
        g.add((right, URIRef(NS+"key"), Literal(key, datatype=XSD.string)))
    for kind, pairs in [("First", [("A", "X"), ("B", "Y")]), ("Second", second_pairs)]:
        for a, b in pairs:
            left = URIRef(NS+kind.lower()+"/"+a)
            g.add((left, RDF.type, URIRef(NS+kind)))
            g.add((left, URIRef(NS+"links"), URIRef(NS+"right/"+b)))
    graph = tmp_path / "graph.ttl"
    g.serialize(destination=graph, format="turtle")
    return annotation, mapping, prefixes, graph


@pytest.mark.parametrize("backend", ["sparql", "indexed"])
@pytest.mark.parametrize("second_pairs,expected", [
    ([("A", "X"), ("B", "Y")], "exact_match"),
    ([("A", "X")], "ambiguous"),
    ([("A", "Y"), ("B", "X")], "ambiguous"),
    ([], "ambiguous"),
])
def test_distinct_source_identity_roles_require_equal_observed_pairs(
        tmp_path, backend, second_pairs, expected):
    annotation, mapping, prefixes, graph = fixture(tmp_path, second_pairs)
    result = prov.run(annotation, "T01", mapping, tmp_path, graph, prefixes,
                      tmp_path / "out", execution_backend=backend)
    assert result["status"] == expected, result
    if expected == "exact_match":
        plan = json.loads((tmp_path / "out" / "02_provenance_graph.json").read_text())
        proof, = plan["role_search"]["observed_equivalence"]
        assert proof["observed_binding_count"] == 2
        assert plan["role_search"]["minimum_edges"] == 1


@pytest.mark.integration
def test_equal_incomplete_relations_are_not_repaired(tmp_path):
    annotation, mapping, prefixes, graph = fixture(tmp_path, [("A", "X")])
    g = Graph().parse(graph)
    g.remove((URIRef(NS+"first/B"), URIRef(NS+"links"), URIRef(NS+"right/Y")))
    g.serialize(destination=graph, format="turtle")
    result = prov.run(annotation, "T01", mapping, tmp_path, graph, prefixes,
                      tmp_path / "out", execution_backend="sparql")
    assert result["status"] == "mismatch", result
    assert result["missing_count"] == 1


@pytest.mark.parametrize("defect", [None, "missing", "crossed", "wrong_key", "no_edge"])
def test_distinct_path_anchors_require_complete_observed_same_record_attachment(defect):
    snapshots = {"records.csv": [{"key": "A", "other": "1"}, {"key": "B", "other": "2"}]}
    nodes = {n: {"source": "records.csv", "physical_sources": ["records.csv"],
                 "template_columns": ["key"], "template": NS+n+"/{key}",
                 "classes": [NS+n]} for n in ("a", "bridge", "b")}
    edges = []
    rdf = Graph()
    for n in nodes:
        for key in ("A", "B"):
            rdf.add((URIRef(NS+n+"/"+key), RDF.type, URIRef(NS+n)))
    for i, (a, b) in enumerate([("a", "bridge"), ("bridge", "b")]):
        pred = NS+"link"+str(i)
        c = {"child_source": "records.csv", "parent_source": "records.csv",
             "physical_child_source": "records.csv", "physical_parent_source": "records.csv",
             "child": "key", "parent": "key"}
        if i == 1 and defect == "wrong_key":
            c["parent"] = "other"
        if not (i == 1 and defect == "no_edge"):
            edges.append({"from": a, "to": b, "mapping_line": i+1, "predicate": pred,
                          "subject_class": NS+a, "target_class": NS+b, "conditions": [c]})
        for key in ("A", "B"):
            if i == 1 and defect == "missing" and key == "B":
                continue
            target = "B" if i == 1 and defect == "crossed" and key == "A" else key
            rdf.add((URIRef(NS+a+"/"+key), URIRef(pred), URIRef(NS+b+"/"+target)))
    assert prov.verified_observed_record_attachment(
        rdf, {"nodes": nodes, "edges": edges}, "a", "b", snapshots, {}) == (defect is None)
