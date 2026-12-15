"""Generic FK-template co-reference with no reference ontology assumptions."""
import csv
import json

import pytest
import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_provenance as prov
from kgc_eval import cq_shared as shared

NS = "https://example.org/fk/"


def fixture(tmp_path, *, child_template=None, parents=None, children=None,
            child_class="Parent"):
    parents = [("P1", "one"), ("P2", "two")] if parents is None else parents
    children = [("C1", "P1", "alpha"), ("C2", "P1", "beta"),
                ("C3", "P2", "gamma")] if children is None else children
    for file, header, rows in [
        ("parents.csv", ["pk", "name"], parents),
        ("children.csv", ["ck", "fk", "label"], children),
    ]:
        with (tmp_path / file).open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([header, *rows])
    q = {
        "id": "T01",
        "source": {
            "tables": {
                "p": {"file": "parents.csv", "columns": ["pk", "name"]},
                "c": {"file": "children.csv", "columns": ["fk", "label"]},
            },
            "joins": [{"left": "c.fk", "right": "p.pk", "kind": "inner"}],
            "entity_roles": {"parent": {"source": "p", "identity_columns": ["pk"]}},
            "value_bindings": {
                "name": {"source": "p", "column": "name"},
                "label": {"source": "c", "column": "label"},
            },
        },
        "parameters": {}, "conditions": [],
        "answer": {"kind": "rows", "select": ["name", "label"], "distinct": True},
    }
    prefix = tmp_path / "prefixes.ttl"
    prefix.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    annotations = tmp_path / "annotations.yaml"
    annotations.write_text(yaml.safe_dump({"questions": [q]}), encoding="utf-8")
    mapping = tmp_path / "mapping.csv"
    fields = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
              "Subject Generation", "Join", "Datatype", "Language Annotations",
              "Function Name", "Function Output", "Object Term Type"]
    rows = [
        {"Data Reference": "parents.csv pk", "Ontology Property": NS + "key",
         "Entity Class": NS + "Parent", "Subject Generation": NS + "parent/{pk}", "Datatype": str(XSD.string)},
        {"Data Reference": "parents.csv name", "Ontology Property": NS + "name",
         "Entity Class": NS + "Parent", "Subject Generation": NS + "parent/{pk}", "Datatype": str(XSD.string)},
        {"Data Reference": "children.csv label", "Ontology Property": NS + "label",
         "Entity Class": NS + "Child", "Subject Generation": NS + "child/{ck}", "Datatype": str(XSD.string)},
        {"Data Reference": "children.csv ck", "Ontology Property": NS + "hasChild",
         "Entity Class": NS + child_class, "Related Entity Class": NS + "Child",
         "Subject Generation": child_template or NS + "parent/{fk}",
         "Join": "children.csv ck = children.csv ck"},
    ]
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    g = Graph()
    for pk, name in parents:
        parent = URIRef(NS + "parent/" + pk)
        g.add((parent, RDF.type, URIRef(NS + "Parent")))
        g.add((parent, URIRef(NS + "key"), Literal(pk, datatype=XSD.string)))
        g.add((parent, URIRef(NS + "name"), Literal(name, datatype=XSD.string)))
    for ck, fk, label in children:
        child = URIRef(NS + "child/" + ck)
        parent = URIRef(NS + "parent/" + fk)
        g.add((child, RDF.type, URIRef(NS + "Child")))
        g.add((child, URIRef(NS + "label"), Literal(label, datatype=XSD.string)))
        g.add((parent, URIRef(NS + "hasChild"), child))
    graph = tmp_path / "graph.ttl"
    g.serialize(destination=graph, format="turtle")
    return q, annotations, mapping, prefix, graph


def resolve(tmp_path, q, mapping, prefix):
    return prov.resolve(q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefix), {}, {},
                        fk_source_records=prov.read_source_records(q["source"]["tables"], tmp_path, "csv"))


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
def test_fk_coreference_preserves_parent_child_pairs(tmp_path, backend):
    q, annotations, mapping, prefix, graph = fixture(tmp_path)
    out = tmp_path / "out"
    result = prov.run(annotations, "T01", mapping, tmp_path, graph, prefix,
                      out, execution_backend=backend)
    assert result["status"] == "exact_match", result
    assert result["candidate_answer_count"] == 3
    plan = json.loads((out / "02_provenance_graph.json").read_text())
    witnesses = [e for e in plan["edges"] if e.get("kind") == "fk_template_coreference"]
    assert len(witnesses) == 1
    assert witnesses[0]["child_row_count"] == 3
    query = (out / "03_generated_query.rq").read_text()
    assert "?parent <" + NS + "hasChild>" in query
    assert "?parent <" + NS + "name>" in query
    assert "sameAs" not in query


@pytest.mark.parametrize("options", [
    {"child_template": NS + "different/{fk}"},
    {"child_template": NS + "parent/{fk}/{ck}"},
    {"child_class": "Other"},
    {"parents": [("P1", "one"), ("P1", "duplicate"), ("P2", "two")]},
    {"children": [("C1", "P1", "alpha"), ("C1", "P2", "beta")]},
    {"children": [("C1", "absent", "alpha")]},
    {"children": [("C1", "", "alpha")]},
])
def test_unproven_fk_coreference_rejected(tmp_path, options):
    q, _, mapping, prefix, _ = fixture(tmp_path, **options)
    with pytest.raises(prov.MatchingFailure, match="No mapping-edge witness"):
        resolve(tmp_path, q, mapping, prefix)


def test_no_source_records_no_fk_proof(tmp_path):
    q, _, mapping, prefix, _ = fixture(tmp_path)
    with pytest.raises(prov.MatchingFailure, match="No mapping-edge witness"):
        prov.resolve(q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefix), {}, {})


@pytest.mark.integration
def test_missing_actual_relation_is_not_reconstructed(tmp_path):
    q, annotations, mapping, prefix, graph_path = fixture(tmp_path)
    g = Graph().parse(graph_path)
    g.remove((URIRef(NS + "parent/P1"), URIRef(NS + "hasChild"), URIRef(NS + "child/C1")))
    g.serialize(destination=graph_path, format="turtle")
    result = prov.run(annotations, "T01", mapping, tmp_path, graph_path, prefix,
                      tmp_path / "out", execution_backend="sparql")
    assert result["status"] == "mismatch", result
    assert result["missing_count"] == 1


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
def test_mixed_numeric_and_alphanumeric_source_values(tmp_path, backend):
    # The source oracle's deterministic diagnostic order must not require
    # comparing Decimal and str. Retain the original distinct answer set.
    q, annotations, mapping, prefix, graph = fixture(
        tmp_path, parents=[("P1", "123"), ("P2", "A-123")],
        children=[("C1", "P1", "alpha"), ("C2", "P1", "alpha"),
                  ("C3", "P2", "beta")])
    result = prov.run(annotations, "T01", mapping, tmp_path, graph, prefix,
                      tmp_path / "out", execution_backend=backend)
    assert result["status"] == "exact_match", result
    assert result["source_answer_count"] == result["candidate_answer_count"] == 2
    answers = json.loads((tmp_path / "out" / "05_source_answers.json").read_text())
    assert {(row["name"], row["label"]) for row in answers} == {
        ("123", "alpha"), ("A-123", "beta")}
