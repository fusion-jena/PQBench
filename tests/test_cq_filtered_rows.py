"""Q02/Q05 filtered-row provenance, source gold and bounded SPARQL tests."""
from __future__ import annotations

from decimal import Decimal
import csv

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_filtered_rows as filtered
from kgc_eval import cq_pipeline
from kgc_eval.cq_sparql_executor import execute_query_ir


Q02 = {"latitude_threshold": "40.45", "longitude_threshold": "-3.70"}
Q02_EMPTY = {"latitude_threshold": "99", "longitude_threshold": "99"}
Q05 = {"after_date": "2017-07-01"}
Q05_EMPTY = {"after_date": "2018-01-01"}


def prepared(cq_id, params):
    q = filtered.load_question(filtered.ANNOTATIONS, cq_id)
    config = filtered.load_semantics(
        filtered.SOURCE_SEMANTICS, cq_id, q, params)
    return q, config, filtered.build_plan(
        q, filtered.MAPPING, filtered.PREFIXES, params, config)


def test_q05_uses_projected_service_role_not_contextual_exception():
    question = filtered.load_question(filtered.ANNOTATIONS, "Q05")
    assert set(question["source"]["entity_roles"]) == {"service", "exception"}
    assert filtered._projected_identity_role(question)[0] == "service"
    assert filtered._source_context(question) == (
        "calendar_dates.csv", "service", "service_id", "c"
    )
    # Identity selection is based on the answer projection, not the
    # insertion order of the declared entity roles.
    question["source"]["entity_roles"] = dict(
        reversed(list(question["source"]["entity_roles"].items()))
    )
    assert filtered._projected_identity_role(question)[0] == "service"
    assert filtered._source_context(question)[2] == "service_id"


def test_filtered_rows_rejects_multiple_projected_identity_roles():
    question = filtered.load_question(filtered.ANNOTATIONS, "Q05")
    question["answer"]["select"] = ["service", "exception"]
    with pytest.raises(filtered.UnsupportedFilteredRows, match="exactly one projected"):
        filtered._projected_identity_role(question)


@pytest.mark.parametrize("cq_id,params,count", [
    ("Q02", Q02, 49),
    ("Q02", Q02_EMPTY, 0),
    ("Q05", Q05, 3),
    ("Q05", Q05_EMPTY, 0),
])
def test_original_source_oracles(cq_id, params, count):
    q, config, _ = prepared(cq_id, params)
    rows, evidence = filtered.source_oracle(
        q, filtered.SOURCE, params, config)
    assert len(rows) == count
    assert evidence["independent_of_candidate_mapping_and_graph"] is True


def test_q02_numeric_comparison_uses_mapping_properties_and_datatypes():
    _, _, plan = prepared("Q02", Q02)
    assert plan["relation"] is None
    assert plan["role"]["identity_column"] == "stop_id"
    assert set(plan["value_bindings"]) == {"latitude", "longitude"}
    assert all(item["datatype"] == str(XSD.double)
               for item in plan["values"].values())
    query = filtered.shared.render_query(filtered.build_query_ir(plan))
    assert query.count("FILTER(") == 2
    assert "40.45" in query and "-3.7" in query
    assert "COUNT(" not in query


def test_q05_date_comparison_and_source_key_justified_one_hop():
    _, _, plan = prepared("Q05", Q05)
    assert plan["relation"] is not None
    assert plan["relation"]["direction"] == "role_to_carrier"
    assert plan["relation"]["join"] == (
        "services.csv service_id = calendar_dates.csv service_id")
    assert plan["values"]["date"]["datatype"] == str(XSD.date)
    assert plan["values"]["exception_type"]["function"] == "kgc:enumIRI"
    query = filtered.shared.render_query(filtered.build_query_ir(plan))
    assert query.count("FILTER(") == 2
    assert '"2017-07-01"^^<http://www.w3.org/2001/XMLSchema#date>' in query
    assert "http://transport.linkeddata.es/kos/exception-type/added" in query
    assert "GROUP BY" not in query


@pytest.mark.integration
def test_q02_toy_query_and_typed_result_normalization(tmp_path):
    _, _, plan = prepared("Q02", Q02)
    graph = Graph()
    stop_class = URIRef(plan["role"]["class"])
    predicate_lat = URIRef(plan["values"]["stop_lat"]["predicate"])
    predicate_lon = URIRef(plan["values"]["stop_lon"]["predicate"])
    for key, lat, lon in [
        ("eligible", "40.50", "-3.60"),
        ("low_lat", "40.40", "-3.60"),
        ("low_lon", "40.50", "-3.80"),
    ]:
        subject = URIRef(plan["role"]["template"].replace("{stop_id}", key))
        graph.add((subject, RDF.type, stop_class))
        graph.add((subject, predicate_lat, Literal(lat, datatype=XSD.double)))
        graph.add((subject, predicate_lon, Literal(lon, datatype=XSD.double)))
    graph_file = tmp_path / "toy.ttl"
    graph.serialize(destination=graph_file, format="turtle")
    result = execute_query_ir(
        graph_file, filtered.build_query_ir(plan), {
            "stop": {
                plan["role"]["template"].replace("{stop_id}", name): (name,)
                for name in ("eligible", "low_lat", "low_lon")
            }
        }, timeout_seconds=20)
    assert result["status"] == "ok", result
    assert result["rows"] == [(("eligible",), Decimal("40.50"), Decimal("-3.60"))]


@pytest.mark.integration
def test_q05_toy_query_and_empty_result(tmp_path):
    _, _, plan = prepared("Q05", Q05)
    graph = Graph()
    rule_class = URIRef(plan["carrier"]["class"])
    service_class = URIRef(plan["role"]["class"])
    relationship = URIRef(plan["relation"]["predicate"])
    added = URIRef(plan["values"]["exception_type"]["enum_codes"]["1"])
    date_predicate = URIRef(plan["values"]["date"]["predicate"])
    type_predicate = URIRef(plan["values"]["exception_type"]["predicate"])
    for key, d, code in [
        ("eligible", "2017-12-08", added),
        ("old", "2017-01-06", added),
        ("removed", "2017-12-08", URIRef(plan["values"]["exception_type"]["enum_codes"]["2"])),
    ]:
        service = URIRef(plan["role"]["template"].replace("{service_id}", key))
        rule = URIRef(plan["carrier"]["template"].replace(
            "{service_id}", key).replace("{date}", d))
        graph.add((service, RDF.type, service_class))
        graph.add((rule, RDF.type, rule_class))
        graph.add((service, relationship, rule))
        graph.add((rule, date_predicate, Literal(d, datatype=XSD.date)))
        graph.add((rule, type_predicate, code))
    path = tmp_path / "toy.ttl"
    graph.serialize(destination=path, format="turtle")
    lookup = {"service": {
        plan["role"]["template"].replace("{service_id}", name): (name,)
        for name in ("eligible", "old", "removed")
    }}
    result = execute_query_ir(
        path, filtered.build_query_ir(plan), lookup, timeout_seconds=20)
    assert result["status"] == "ok", result
    assert result["rows"] == [(("eligible",),)]
    _, _, empty = prepared("Q05", Q05_EMPTY)
    zero = execute_query_ir(
        path, filtered.build_query_ir(empty), lookup, timeout_seconds=20)
    assert zero["status"] == "ok", zero
    assert zero["rows"] == []


def test_wrong_numeric_datatype_is_unsupported(tmp_path):
    with filtered.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames
        rows = list(reader)
    for row in rows:
        if row["Data Reference"] == "stops.csv stop_lat":
            row["Datatype"] = "xsd:string"
    path = tmp_path / "wrong.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    q, config, _ = prepared("Q02", Q02)
    with pytest.raises(filtered.UnsupportedFilteredRows, match="numeric"):
        filtered.build_plan(q, path, filtered.PREFIXES, Q02, config)


def test_q05_missing_source_to_service_path_is_unsupported(tmp_path):
    with filtered.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames
        rows = [row for row in reader if not (
            row["Data Reference"] == "services.csv service_id" and
            "calendar_dates.csv" in row["Join"])]
    path = tmp_path / "missing_link.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    q, config, _ = prepared("Q05", Q05)
    with pytest.raises(filtered.UnsupportedFilteredRows, match="one-hop"):
        filtered.build_plan(q, path, filtered.PREFIXES, Q05, config)


def test_unified_pipeline_requires_explicit_sparql_backend(tmp_path):
    with pytest.raises(ValueError, match="SPARQL"):
        cq_pipeline.run(
            cq_id="Q02", annotations=filtered.ANNOTATIONS,
            engine="provenance", parameters=Q02, output=tmp_path)


@pytest.mark.integration
@pytest.mark.parametrize("cq_id,params,expected", [
    ("Q02", Q02, 49),
    ("Q02", Q02_EMPTY, 0),
    ("Q05", Q05, 3),
    ("Q05", Q05_EMPTY, 0),
])
def test_materialized_reference(cq_id, params, expected, tmp_path):
    result = filtered.run(
        cq_id=cq_id, parameters=params, out_dir=tmp_path / cq_id,
        timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == expected
    assert result["candidate_count"] == expected


@pytest.mark.integration
def test_q05_explicit_lexical_identity_on_exception(tmp_path):
    """Project the actual service key, not the exception IRI or source value."""
    with filtered.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns, rows = list(reader.fieldnames), list(reader)
    rows = [r for r in rows if not (
        r["Data Reference"] == "services.csv service_id" and "calendar_dates.csv" in r["Join"])]
    carrier = next(r for r in rows if r["Data Reference"] == "calendar_dates.csv date")
    rows.append({**{k: "" for k in columns},
        "Data Reference": "calendar_dates.csv service_id",
        "Ontology Property": "https://example.org/serviceKey",
        "Entity Class": carrier["Entity Class"],
        "Subject Generation": carrier["Subject Generation"], "Datatype": "xsd:string"})
    path = tmp_path / "direct.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    q, config, _ = prepared("Q05", Q05)
    plan = filtered.build_plan(q, path, filtered.PREFIXES, Q05, config)
    assert plan["lexical_identity"]["source_column"] == "service_id"
    tree = filtered.build_query_ir(plan)
    graph = Graph()
    cls = URIRef(plan["carrier"]["class"])
    date_pred = URIRef(plan["values"]["date"]["predicate"])
    enum_pred = URIRef(plan["values"]["exception_type"]["predicate"])
    key_pred = URIRef(plan["lexical_identity"]["predicate"])
    for i, key, day in [(1, "001", "2017-12-01"), (2, "001", "2017-12-02"),
                         (3, "002", "2017-01-01"), (4, "wrong", "2017-12-03")]:
        s = URIRef(f"https://example.org/exception/{i}")
        graph.add((s, RDF.type, cls))
        graph.add((s, key_pred, Literal(key, datatype=XSD.string)))
        graph.add((s, date_pred, Literal(day, datatype=XSD.date)))
        graph.add((s, enum_pred, URIRef(plan["values"]["exception_type"]["enum_codes"]["1"])))
    rdf = tmp_path / "direct.ttl"
    graph.serialize(destination=rdf, format="turtle")
    result = execute_query_ir(rdf, tree, {}, lexical_identity_fields={"service"}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert set(result["rows"]) == {(("001",),), (("wrong",),)}


@pytest.mark.integration
@pytest.mark.parametrize("composite", [False, True])
def test_relationship_only_source_key_carrier(tmp_path, composite):
    """A same-source key resource can be minted by its relationship row."""
    q, config, _ = prepared("Q05", Q05)
    with filtered.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns, rows = reader.fieldnames, list(reader)
    carrier = next(r for r in rows if r["Data Reference"] == "calendar_dates.csv date")
    rows = [r for r in rows if r["Data Reference"] != "services.csv service_id"]
    link = {**{k: "" for k in columns},
        "Data Reference": "calendar_dates.csv service_id",
        "Ontology Property": "https://example.org/hasRule",
        "Entity Class": "https://example.org/Service",
        "Related Entity Class": carrier["Entity Class"],
        "Subject Generation": "https://example.org/service/{service_id}",
        "Join": "calendar_dates.csv service_id = calendar_dates.csv service_id"
                + (" and calendar_dates.csv date = calendar_dates.csv date" if composite else "")}
    rows.append(link)
    path = tmp_path / "relationship.csv"
    def write():
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    write()
    plan = filtered.build_plan(q, path, filtered.PREFIXES, Q05, config)
    assert plan["relation"]["direction"] == "role_to_carrier"
    assert plan["role"]["template"] == link["Subject Generation"]
    graph = Graph()
    service = URIRef("https://example.org/service/S")
    rule = URIRef("https://example.org/rule/R")
    graph.add((service, RDF.type, URIRef(plan["role"]["class"])))
    graph.add((rule, RDF.type, URIRef(plan["carrier"]["class"])))
    predicate = URIRef(plan["relation"]["predicate"])
    graph.add((service, predicate, rule))
    graph.add((rule, URIRef(plan["values"]["date"]["predicate"]),
               Literal("2017-12-01", datatype=XSD.date)))
    graph.add((rule, URIRef(plan["values"]["exception_type"]["predicate"]),
               URIRef(plan["values"]["exception_type"]["enum_codes"]["1"])))
    rdf = tmp_path / "graph.ttl"
    lookup = {"service": {str(service): ("S",)}}
    tree = filtered.build_query_ir(plan)
    graph.serialize(destination=rdf, format="turtle")
    result = execute_query_ir(rdf, tree, lookup, timeout_seconds=30)
    assert result["status"] == "ok" and result["rows"] == [(("S",),)]
    graph.remove((service, predicate, rule))
    graph.serialize(destination=rdf, format="turtle")
    result = execute_query_ir(rdf, tree, lookup, timeout_seconds=30)
    assert result["status"] == "ok" and result["rows"] == []
    link["Join"] = "calendar_dates.csv date = calendar_dates.csv date"
    write()
    with pytest.raises(filtered.UnsupportedFilteredRows, match="one-hop"):
        filtered.build_plan(q, path, filtered.PREFIXES, Q05, config)
