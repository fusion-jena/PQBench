"""Temporal provenance regression tests (no ePO or GTFS vocabulary)."""
import csv

import pytest
import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_provenance as generic
from kgc_eval import cq_shared as shared


def question():
    return {
        "id": "T01",
        "source": {
            "tables": {"r": {"file": "records.csv", "columns": ["key", "stamp"]}},
            "joins": [],
            "entity_roles": {"record": {"source": "r", "identity_columns": ["key"]}},
            "value_bindings": {"stamp": {"source": "r", "column": "stamp"}},
        },
        "parameters": {"start": {}, "end": {}},
        "conditions": [
            {"left": "r.stamp", "operator": "gte", "right": {"parameter": "start"}},
            {"left": "r.stamp", "operator": "lt", "right": {"parameter": "end"}},
        ],
        "answer": {"kind": "rows", "select": ["record"], "distinct": True},
    }


@pytest.mark.parametrize("datatype,lower,upper,rows", [
    ("date", "2020-12-01", "2021-01-01",
     [("before", "2020-11-30"), ("start", "2020-12-01"),
      ("inside", "2020-12-31"), ("end", "2021-01-01")]),
    ("dateTime", "2020-12-01T00:00:00", "2021-01-01T00:00:00",
     [("before", "2020-11-30T23:59:59"), ("start", "2020-12-01T00:00:00"),
      ("inside", "2020-12-31T23:59:59"), ("end", "2021-01-01T00:00:00")]),
])
@pytest.mark.parametrize("backend", ["indexed", "sparql"])
def test_temporal_bounds_source_and_candidate(tmp_path, datatype, lower, upper, rows, backend):
    q = question()
    params = {"start": lower, "end": upper}
    req = generic.requirements(q, params)
    expected_type = str(XSD[datatype])
    assert [c["datatype"] for c in req["conditions"]] == [expected_type] * 2

    with (tmp_path / "records.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["key", "stamp"])
        writer.writerows(rows)

    mapping = tmp_path / "mapping.csv"
    ns = "https://example.org/temporal/"
    cols = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
            "Subject Generation", "Join", "Datatype", "Language Annotations",
            "Function Name", "Function Output", "Object Term Type"]
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        for col, dtype in [("key", "string"), ("stamp", datatype)]:
            writer.writerow({"Data Reference": "records.csv " + col,
                             "Ontology Property": ns + col,
                             "Entity Class": ns + "Record",
                             "Subject Generation": ns + "record/{key}",
                             "Datatype": str(XSD[dtype])})
    prefix = tmp_path / "prefixes.ttl"
    prefix.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    annotations = tmp_path / "annotations.yaml"
    annotations.write_text(yaml.safe_dump({"questions": [q]}), encoding="utf-8")
    graph = Graph()
    for key, stamp in rows:
        subject = URIRef(ns + "record/" + key)
        graph.add((subject, RDF.type, URIRef(ns + "Record")))
        graph.add((subject, URIRef(ns + "key"), Literal(key, datatype=XSD.string)))
        graph.add((subject, URIRef(ns + "stamp"), Literal(stamp, datatype=XSD[datatype])))
    graph_path = tmp_path / "graph.ttl"
    graph.serialize(destination=graph_path, format="turtle")
    gold, _, _ = generic.source_oracle(q, req, tmp_path, params)
    assert set(gold) == {(("start",),), (("inside",),)}

    plan = generic.resolve(q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefix), {}, params)
    query = shared.render_query(generic.build_query_ir(q, plan))
    assert f'"{lower}"^^<{expected_type}>' in query
    assert f'"{upper}"^^<{expected_type}>' in query
    result = generic.run(annotations, "T01", mapping, tmp_path, graph_path, prefix,
                         tmp_path / "run", parameters=params, execution_backend=backend)
    assert result["status"] == "exact_match", result
    assert result["source_answer_count"] == result["candidate_answer_count"] == 2

    # A direct mapping with the wrong temporal datatype must not be coerced.
    wrong_rows = shared.mapping_rows(mapping)
    for row in wrong_rows:
        if shared.data_reference(row) == ("records.csv", "stamp"):
            row["Datatype"] = str(XSD.date if datatype == "dateTime" else XSD.dateTime)
    with pytest.raises(generic.MatchingFailure, match="requires a direct xsd:"):
        generic.resolve(q, wrong_rows, shared.rdf_prefixes(prefix), {}, params)


@pytest.mark.parametrize("bound", [
    "2020-12-01T00:00:00Z", "2020-12-01T00:00:00+01:00",
    "2020-12-01T00:00:00.123", "2020-12-01 00:00:00",
    "2020-12-01T00:00", "2020-02-30T00:00:00",
])
def test_unsupported_datetime_bound(bound):
    with pytest.raises(generic.MatchingFailure, match="Date bounds require"):
        generic.requirements(question(), {"start": bound, "end": "2021-01-01T00:00:00"})


def test_mixed_bound_precision_rejected():
    with pytest.raises(generic.MatchingFailure, match="matching precision"):
        generic.requirements(question(), {"start": "2020-12-01", "end": "2021-01-01T00:00:00"})


@pytest.mark.parametrize("source_value", [
    "2020-12-15", "2020-12-15T00:00:00Z", "2020-12-15T00:00:00.001",
])
def test_incompatible_source_datetime_rejected(source_value):
    clause = generic.requirements(question(), {
        "start": "2020-12-01T00:00:00", "end": "2021-01-01T00:00:00",
    })["conditions"][0]
    with pytest.raises(generic.MatchingFailure, match="source dateTime"):
        generic._matches_condition(source_value, clause)


def test_missing_datetime_does_not_match():
    clause = generic.requirements(question(), {
        "start": "2020-12-01T00:00:00", "end": "2021-01-01T00:00:00",
    })["conditions"][0]
    assert not generic._matches_condition("", clause)


@pytest.mark.parametrize("datatype,lower,upper,values", [
    ("date", "2020-12-01", "2021-01-01",
     ["2020-11-30", "2020-12-01", "2020-12-31", "2021-01-01"]),
    ("dateTime", "2020-12-01T00:00:00", "2021-01-01T00:00:00",
     ["2020-11-30T23:59:59", "2020-12-01T00:00:00",
      "2020-12-31T23:59:59", "2021-01-01T00:00:00"]),
])
def test_indexed_temporal_multihop_and_wrong_term_kind(tmp_path, datatype, lower, upper, values):
    ns = "https://example.org/temporal/path/"
    graph = Graph()
    # Two independent branches join at the parent. Wrong RDF term types
    # must not be interpreted as date values by the indexed executor.
    for i, value in enumerate(values + [lower, lower, lower]):
        parent, child = URIRef(ns + f"p{i}"), URIRef(ns + f"c{i}")
        graph.add((parent, RDF.type, URIRef(ns + "Parent")))
        graph.add((child, RDF.type, URIRef(ns + "Child")))
        graph.add((parent, URIRef(ns + "hasChild"), child))
        graph.add((parent, URIRef(ns + "name"), Literal(f"p{i}")))
        if i < 4:
            stamp = Literal(value, datatype=XSD[datatype])
        elif i == 4:
            stamp = Literal(value, datatype=XSD.string)
        elif i == 5:
            stamp = URIRef(ns + "not-a-literal")
        else:
            stamp = None
        if stamp is not None:
            graph.add((child, URIRef(ns + "stamp"), stamp))
    path = tmp_path / "graph.ttl"
    graph.serialize(destination=path, format="turtle")
    ir = shared.QueryIR(select=["name"], distinct=True, triples=[
        shared.Triple(shared.var("p"), shared.rdf_type(), shared.iri(ns + "Parent")),
        shared.Triple(shared.var("c"), shared.rdf_type(), shared.iri(ns + "Child")),
        shared.Triple(shared.var("p"), shared.iri(ns + "hasChild"), shared.var("c")),
        shared.Triple(shared.var("p"), shared.iri(ns + "name"), shared.var("name")),
        shared.Triple(shared.var("c"), shared.iri(ns + "stamp"), shared.var("stamp")),
    ], comparisons=[
        shared.Comparison(shared.var("stamp"), ">=", shared.literal(lower, str(XSD[datatype]))),
        shared.Comparison(shared.var("stamp"), "<", shared.literal(upper, str(XSD[datatype]))),
    ])
    indexed, _ = shared.execute_indexed_ir(path, ir, {})
    # RDFLib's date comparisons with differently typed literals are not
    # uniformly portable across versions; compare the supported fragment
    # against the explicit expected rows instead of using those as an oracle.
    assert set(indexed) == {("p1",), ("p2",)}


def test_indexed_temporal_outside_fragment_fails_closed(tmp_path):
    ns = "https://example.org/temporal/path/"
    graph = Graph()
    graph.add((URIRef(ns + "r"), URIRef(ns + "stamp"),
               Literal("2020-12-15T00:00:00+01:00", datatype=XSD.dateTime)))
    path = tmp_path / "graph.ttl"
    graph.serialize(destination=path, format="turtle")
    ir = shared.QueryIR(select=["stamp"], distinct=True, triples=[
        shared.Triple(shared.iri(ns + "r"), shared.iri(ns + "stamp"), shared.var("stamp")),
    ], comparisons=[
        shared.Comparison(shared.var("stamp"), ">=",
                          shared.literal("2020-12-01T00:00:00", str(XSD.dateTime))),
    ])
    with pytest.raises(shared.QueryPlanError, match="canonical timezone-free"):
        shared.execute_indexed_ir(path, ir, {})


def test_indexed_non_temporal_comparison_rejected(tmp_path):
    ns = "https://example.org/temporal/path/"
    ir = shared.QueryIR(select=["v"], distinct=True, triples=[
        shared.Triple(shared.iri(ns + "r"), shared.iri(ns + "value"), shared.var("v")),
    ], comparisons=[
        shared.Comparison(shared.var("v"), ">", shared.literal("1", str(XSD.integer))),
    ])
    with pytest.raises(shared.QueryPlanError, match="only variable"):
        shared.execute_indexed_ir(tmp_path / "unused.ttl", ir, {})
