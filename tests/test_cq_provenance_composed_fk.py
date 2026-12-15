"""Source-verified intermediate FK paths, independent of domain vocabularies."""
import csv
import json

import pytest
import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_provenance as prov

NS = "https://example.org/composed/"


def fixture(tmp_path, *, parent_role=False, links=None, intermediates=None,
            carrier_template=None, duplicate_path=False, explicit_path=None,
            omit_parent_key=False):
    parents = [("P1", "alpha"), ("P2", "beta")]
    links = [("R1", "L1", "P1"), ("R2", "L2", "P2")] if links is None else links
    intermediates = [("L1", "P1"), ("L2", "P2")] if intermediates is None else intermediates
    for name, header, rows in [
        ("parents.csv", ["pk", "name"], parents),
        ("results.csv", ["rid", "link", "parent_fk"], links),
        ("middle.csv", ["mid", "owner"], intermediates),
    ]:
        with (tmp_path / name).open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([header, *rows])
    q = {
        "id": "T01", "source": {
            "tables": {"r": {"file": "results.csv", "columns": ["rid", "parent_fk"]},
                       "p": {"file": "parents.csv", "columns": ["pk", "name"]}},
            "joins": [{"left": "r.parent_fk", "right": "p.pk", "kind": "inner"}],
            "entity_roles": ({"parent": {"source": "p", "identity_columns": ["pk"]}}
                             if parent_role else {"result": {"source": "r", "identity_columns": ["rid"]}}),
            "value_bindings": {"name": {"source": "p", "column": "name"},
                               "rid": {"source": "r", "column": "rid"}},
        },
        "parameters": {}, "conditions": [],
        "answer": {"kind": "rows", "select": ["name", "rid"], "distinct": True},
    }
    prefix = tmp_path / "prefixes.ttl"
    prefix.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    annotation = tmp_path / "annotations.yaml"
    annotation.write_text(yaml.safe_dump({"questions": [q]}), encoding="utf-8")
    mapping = tmp_path / "mapping.csv"
    fields = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
              "Subject Generation", "Join", "Datatype", "Language Annotations",
              "Function Name", "Function Output", "Object Term Type"]

    def row(ref, prop, cls, template, target="", join=""):
        return {"Data Reference": ref, "Ontology Property": NS + prop,
                "Entity Class": NS + cls, "Subject Generation": NS + template,
                "Related Entity Class": NS + target if target else "", "Join": join,
                "Datatype": "" if target else str(XSD.string)}

    rows = [
        row("parents.csv pk", "key", "Parent", "parent/{pk}"),
        row("parents.csv name", "name", "Parent", "parent/{pk}"),
        row("results.csv rid", "key", "Result", "result/{rid}"),
        row("middle.csv mid", "key", "Middle", "middle/{mid}"),
        row("results.csv link", "references", "Result", "result/{rid}",
            "Middle", "results.csv link = middle.csv mid"),
        row("middle.csv mid", "contains", "Parent", carrier_template or "parent/{owner}",
            "Middle", "middle.csv mid = middle.csv mid"),
    ]
    if explicit_path == "forward":
        rows[-1] = row("middle.csv owner", "belongsTo", "Middle", "middle/{mid}",
                       "Parent", "middle.csv owner = parents.csv pk")
    elif explicit_path == "reverse":
        rows[-1] = row("parents.csv pk", "contains", "Parent", "parent/{pk}",
                       "Middle", "parents.csv pk = middle.csv owner")
    if omit_parent_key:
        rows = [r for r in rows if not (r["Data Reference"] == "parents.csv pk"
                                        and r["Ontology Property"] == NS + "key")]
    if duplicate_path:
        rows.append(row("results.csv link", "anotherReference", "Result", "result/{rid}",
                        "Middle", "results.csv link = middle.csv mid"))
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    g = Graph()
    for pk, name in parents:
        node = URIRef(NS + "parent/" + pk)
        g.add((node, RDF.type, URIRef(NS + "Parent")))
        if not omit_parent_key:
            g.add((node, URIRef(NS + "key"), Literal(pk, datatype=XSD.string)))
        g.add((node, URIRef(NS + "name"), Literal(name, datatype=XSD.string)))
    for mid, owner in intermediates:
        node = URIRef(NS + "middle/" + mid)
        g.add((node, RDF.type, URIRef(NS + "Middle")))
        g.add((node, URIRef(NS + "key"), Literal(mid, datatype=XSD.string)))
        if explicit_path == "forward":
            g.add((node, URIRef(NS + "belongsTo"), URIRef(NS + "parent/" + owner)))
        else:
            g.add((URIRef(NS + "parent/" + owner), URIRef(NS + "contains"), node))
    for rid, link, _ in links:
        node = URIRef(NS + "result/" + rid)
        g.add((node, RDF.type, URIRef(NS + "Result")))
        g.add((node, URIRef(NS + "key"), Literal(rid, datatype=XSD.string)))
        g.add((node, URIRef(NS + "references"), URIRef(NS + "middle/" + link)))
    graph = tmp_path / "graph.ttl"
    g.serialize(destination=graph, format="turtle")
    return q, annotation, mapping, prefix, graph


def execute(tmp_path, options, backend="sparql"):
    _, annotation, mapping, prefix, graph = fixture(tmp_path, **options)
    return prov.run(annotation, "T01", mapping, tmp_path, graph, prefix,
                    tmp_path / "out", execution_backend=backend)


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
@pytest.mark.parametrize("parent_role", [False, True])
def test_composed_join_exact(tmp_path, backend, parent_role):
    result = execute(tmp_path, {"parent_role": parent_role}, backend)
    assert result["status"] == "exact_match", result
    assert result["candidate_answer_count"] == 2
    plan = json.loads((tmp_path / "out" / "02_provenance_graph.json").read_text())
    proof, = plan["verified_fk_path_proofs"]
    assert proof["intermediate_source"] == "middle.csv"
    assert proof["checked_child_rows"] == 2
    assert len(proof["required_edges"]) == 3
    assert len(plan["edges"]) == 3
    query = (tmp_path / "out" / "03_generated_query.rq").read_text()
    assert NS + "references" in query and NS + "contains" in query
    assert "sameAs" not in query


@pytest.mark.parametrize("options", [
    {"links": [("R1", "L1", "P2")]},
    {"links": [("R1", "missing", "P1")]},
    {"links": [("R1", "L1", "P1"), ("R1", "L2", "P2")]},
    {"intermediates": [("L1", "P1"), ("L1", "P2"), ("L2", "P2")]},
    {"carrier_template": "different/{owner}"},
    {"carrier_template": "parent/{owner}/{mid}"},
])
def test_unproven_composed_join_rejected(tmp_path, options):
    result = execute(tmp_path, options)
    assert result["status"] == "unsupported", result
    assert "No mapping-edge witness" in result["reason"]


def test_ambiguous_path_rejected(tmp_path):
    result = execute(tmp_path, {"duplicate_path": True})
    assert result["status"] == "ambiguous", result
    assert "Ambiguous verified FK path" in result["reason"]


@pytest.mark.integration
def test_missing_intermediate_table_rejected(tmp_path):
    _, annotation, mapping, prefix, graph = fixture(tmp_path)
    (tmp_path / "middle.csv").unlink()
    result = prov.run(annotation, "T01", mapping, tmp_path, graph, prefix,
                      tmp_path / "out", execution_backend="sparql")
    assert result["status"] == "unsupported", result


@pytest.mark.integration
def test_missing_graph_link_not_reconstructed(tmp_path):
    _, annotation, mapping, prefix, path = fixture(tmp_path)
    g = Graph().parse(path)
    g.remove((URIRef(NS + "result/R1"), URIRef(NS + "references"), URIRef(NS + "middle/L1")))
    g.serialize(destination=path, format="turtle")
    result = prov.run(annotation, "T01", mapping, tmp_path, path, prefix,
                      tmp_path / "out", execution_backend="sparql")
    assert result["status"] == "mismatch", result
    assert result["missing_count"] == 1


@pytest.mark.parametrize("direction", ["forward", "reverse"])
@pytest.mark.parametrize("backend", ["indexed", "sparql"])
@pytest.mark.parametrize("parent_role", [False, True])
def test_explicit_composed_join_without_literal_key(tmp_path, direction, backend, parent_role):
    result = execute(tmp_path, {"explicit_path": direction, "omit_parent_key": True,
                                "parent_role": parent_role}, backend)
    assert result["status"] == "exact_match", result
    assert result["candidate_answer_count"] == 2
    plan = json.loads((tmp_path / "out" / "02_provenance_graph.json").read_text())
    proof, = plan["verified_fk_path_proofs"]
    assert proof["policy"] == "explicit_two_edge_full_source_fk_agreement_v1"
    assert proof["checked_child_rows"] == 2
    assert len(proof["required_edges"]) == len(plan["edges"]) == 2
    assert all(not e.get("kind") for e in plan["edges"])
    query = (tmp_path / "out" / "03_generated_query.rq").read_text()
    assert NS + "references" in query
    assert NS + ("belongsTo" if direction == "forward" else "contains") in query
    assert "sameAs" not in query


@pytest.mark.parametrize("options", [
    {"links": [("R1", "L1", "P2")]},
    {"links": [("R1", "missing", "P1")]},
    {"links": [("R1", "L1", "P1"), ("R1", "L2", "P2")]},
    {"intermediates": [("L1", "P1"), ("L1", "P2"), ("L2", "P2")]},
])
def test_explicit_composed_join_rejects_unverified_source_relationship(tmp_path, options):
    result = execute(tmp_path, {"explicit_path": "reverse", "omit_parent_key": True, **options})
    assert result["status"] == "unsupported", result
    assert "No mapping-edge witness" in result["reason"]


def test_explicit_composed_join_rejects_competing_paths(tmp_path):
    result = execute(tmp_path, {"explicit_path": "reverse", "duplicate_path": True})
    assert result["status"] == "ambiguous", result
    assert "Ambiguous verified FK path" in result["reason"]


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
def test_explicit_composed_join_missing_rdf_edge_is_not_reconstructed(tmp_path, backend):
    _, annotation, mapping, prefix, path = fixture(
        tmp_path, explicit_path="reverse", omit_parent_key=True)
    g = Graph().parse(path)
    g.remove((URIRef(NS + "parent/P1"), URIRef(NS + "contains"), URIRef(NS + "middle/L1")))
    g.serialize(destination=path, format="turtle")
    result = prov.run(annotation, "T01", mapping, tmp_path, path, prefix,
                      tmp_path / "out", execution_backend=backend)
    assert result["status"] == "mismatch", result
    assert result["missing_count"] == 1


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
@pytest.mark.parametrize("identical", [True, False])
def test_competing_explicit_paths_require_equal_observed_bindings(tmp_path, backend, identical):
    _, annotation, mapping, prefix, path = fixture(
        tmp_path, explicit_path="reverse", duplicate_path=True)
    g = Graph().parse(path)
    pairs = sorted(g.subject_objects(URIRef(NS + "references")))
    for s, o in pairs if identical else pairs[:1]:
        g.add((s, URIRef(NS + "anotherReference"), o))
    g.serialize(destination=path, format="turtle")
    result = prov.run(annotation, "T01", mapping, tmp_path, path, prefix,
                      tmp_path / "out", execution_backend=backend)
    if identical:
        assert result["status"] == "exact_match", result
        plan = json.loads((tmp_path / "out" / "02_provenance_graph.json").read_text())
        proof, = plan["verified_fk_path_proofs"]
        assert proof["observed_equivalence"]["observed_binding_count"] == 2
        assert len(proof["observed_equivalence"]["alternatives"]) == 2
    else:
        assert result["status"] == "ambiguous", result
