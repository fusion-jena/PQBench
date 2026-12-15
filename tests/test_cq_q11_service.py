"""Q11 source-oracle, mapping-provenance and materialized GTFS regression tests."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from kgc_eval import cq_q11_service as q11
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/gtfs_compact"
SOURCE = CASE / "InputData"
ANNOT = ROOT / "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"
EXEC = ROOT / "datasets/gtfs_compact"
MAPPING = EXEC / "reference_mapping.csv"
GRAPH = EXEC / "reference_build/materialized.ttl"
PREFIXES = CASE / "Ontologies/ontology_complete.ttl"


@pytest.mark.integration
@pytest.mark.parametrize("day,count,services", [
    ("2017-08-15", 16, {"4_I12", "4_I14", "4_I15"}),
    ("2017-12-08", 16, {"4_I12", "4_I14", "4_I15"}),
    ("2017-07-07", 2, {"4_I15", "4_I16"}),
    ("2017-07-09", 1, {"4_I13"}),
    ("2017-01-06", 16, {"4_I12", "4_I14", "4_I15"}),
    ("2018-07-01", 0, set()),
])
def test_q11_source_oracle_dates(day, count, services):
    gold, evidence = q11.independent_source_oracle(
        q11.annotation(ANNOT), SOURCE, q11.iso_date(day))
    assert len(gold) == count
    assert set(evidence["active_service_ids"]) == services
    assert all(len(row) == len(row[0]) == 1 for row in gold)


@pytest.mark.integration
@pytest.mark.parametrize("invalid", ["2017/08/15", "2017-02-30", "2017-8-15", "foo", ""])
def test_q11_invalid_dates(invalid):
    with pytest.raises(ValueError):
        q11.iso_date(invalid)


@pytest.mark.integration
def test_q11_mapping_paths_are_derived_from_source_keys():
    q = q11.annotation(ANNOT)
    plan = q11.build_provenance_plan(q, MAPPING, PREFIXES)
    assert plan["operator"] == "gtfs_service_active_on_date"
    assert {key: len(path) for key, path in plan["paths"].items()} == {
        "trip_to_service": 1, "service_to_calendar": 1,
        "service_to_exception": 1,
    }
    assert plan["codebooks"]["exception_type"]["1"] != plan["codebooks"]["exception_type"]["2"]
    sparql = q11.generate_sparql(plan, q11.iso_date("2017-08-15"))
    assert "NOT EXISTS" in sparql and "EXISTS" in sparql
    assert "serviceRule" in sparql and "exceptionType" in sparql
    assert "reference_sparql" not in sparql


@pytest.mark.integration
@pytest.mark.parametrize("day,count", [
    ("2017-08-15", 16), ("2017-12-08", 16), ("2017-07-07", 2),
    ("2017-07-09", 1), ("2017-01-06", 16),
    ("2018-07-01", 0),
])
def test_q11_full_materialized_graph(day, count, tmp_path):
    report = q11.run(ANNOT, MAPPING, SOURCE, GRAPH, PREFIXES,
                     tmp_path / day, query_date=day)
    assert report["status"] == "exact_match", report
    assert report["source_answer_count"] == report["candidate_answer_count"] == count
    assert report["missing_count"] == report["extra_count"] == 0
    assert (tmp_path / day / "03_generated_query.rq").exists()


@pytest.mark.integration
def test_q11_oracle_exception_override_and_exception_only_service(tmp_path):
    source = tmp_path / "InputData"
    source.mkdir()
    def write(name, fields, rows):
        with (source / name).open("w", encoding="utf-8", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    write("trips.csv", ["trip_id", "service_id"], [
        {"trip_id": "added", "service_id": "A"},
        {"trip_id": "removed", "service_id": "B"},
        {"trip_id": "regular", "service_id": "C"},
    ])
    write("calendar.csv", ["service_id", *q11.WEEKDAYS, "start_date", "end_date"], [
        {"service_id": s, **{day: "1" for day in q11.WEEKDAYS},
         "start_date": "2017-01-01", "end_date": "2017-12-31"}
        for s in ("B", "C")])
    write("calendar_dates.csv", ["service_id", "date", "exception_type"], [
        {"service_id": "A", "date": "2017-07-07", "exception_type": "1"},
        {"service_id": "B", "date": "2017-07-07", "exception_type": "2"},
    ])
    gold, trace = q11.independent_source_oracle(
        q11.annotation(ANNOT), source, q11.iso_date("2017-07-07"))
    assert gold == [(("added",),), (("regular",),)]
    assert trace["exception_added"] == ["A"]
    assert trace["exception_removed"] == ["B"]
    assert "A" in trace["no_calendar"]
    with (source / "calendar_dates.csv").open("a", encoding="utf-8") as fp:
        fp.write("B,2017-07-07,1\n")
    with pytest.raises(q11.UnsupportedQ11, match="Duplicate or conflicting"):
        q11.independent_source_oracle(
            q11.annotation(ANNOT), source, q11.iso_date("2017-07-07"))


@pytest.mark.integration
def test_q11_multi_edge_provenance_and_false_key_rejection():
    graph = {"edges": [
        {"from": "trip", "to": "service", "mapping_line": 2,
         "conditions": [{"child_source": "trips.csv", "child": "service_id",
                         "parent_source": "services.csv", "parent": "service_id"}]},
        {"from": "service", "to": "cal", "mapping_line": 3,
         "conditions": [{"child_source": "services.csv", "child": "service_id",
                         "parent_source": "calendar.csv", "parent": "service_id"}]},
    ]}
    path = q11.source_key_path(
        graph, "trip", "cal", ("trips.csv", "service_id"),
        ("calendar.csv", "service_id"))
    assert [row["mapping_line"] for row in path] == [2, 3]
    with pytest.raises(q11.UnsupportedQ11):
        q11.source_key_path(
            graph, "trip", "cal", ("trips.csv", "trip_id"),
            ("calendar.csv", "service_id"))


@pytest.mark.integration
def test_q11_rejects_transformed_dates_and_mismatched_mapping_evidence():
    mapping = shared.mapping_rows(MAPPING)
    prefixes = shared.rdf_prefixes(PREFIXES)
    graph = provenance.catalog(mapping, prefixes, {})
    node = q11._single_source_node(graph, "calendar.csv")
    attribute = q11._attribute(graph, node, ("calendar.csv", "start_date"), prefixes)
    q11._date_attribute(attribute)
    for modified in (
        {**attribute, "function": "grel:toUpperCase"},
        {**attribute, "datatype": "xsd:integer"},
        {**attribute, "object_term_type": "rr:IRI"},
    ):
        with pytest.raises(q11.UnsupportedQ11):
            q11._date_attribute(modified)



@pytest.mark.integration
def test_q11_candidate_rejects_conflicting_date_exceptions(tmp_path):
    """Two contradictory matching RDF exceptions must fail rather than choose."""
    from rdflib import Graph, Literal, URIRef
    from rdflib.namespace import RDF

    plan = q11.build_provenance_plan(q11.annotation(ANNOT), MAPPING, PREFIXES)
    n, paths = plan["nodes"], plan["paths"]
    trip = URIRef(n["trip"]["template"].replace("{trip_id}", "demo"))
    service = URIRef(n["service"]["template"].replace("{service_id}", "A"))
    rule1 = URIRef(n["exception"]["template"].replace(
        "{service_id}", "A").replace("{date}", "2017-08-15"))
    rule2 = URIRef(n["exception"]["template"].replace(
        "{service_id}", "A").replace("{date}", "2017-08-16"))
    graph = Graph()
    graph.add((trip, RDF.type, URIRef(n["trip"]["class"])))
    graph.add((service, RDF.type, URIRef(n["service"]["class"])))
    graph.add((trip, URIRef(paths["trip_to_service"][0]["predicate"]), service))
    for rule, code in ((rule1, "1"), (rule2, "2")):
        graph.add((rule, RDF.type, URIRef(n["exception"]["class"])))
        graph.add((service, URIRef(paths["service_to_exception"][0]["predicate"]), rule))
        graph.add((rule, URIRef(plan["exception_attributes"]["date"]["property"]),
                   Literal("2017-08-15", datatype=URIRef(q11.XSD_DATE))))
        graph.add((rule, URIRef(plan["exception_attributes"]["exception_type"]["property"]),
                   URIRef(plan["codebooks"]["exception_type"][code])))
    file = tmp_path / "conflicts.ttl"
    graph.serialize(destination=file, format="turtle")
    with pytest.raises(q11.UnsupportedQ11, match="Conflicting date-matched"):
        q11.evaluate_candidate(plan, file, [{"trip_id": "demo"}],
                               q11.iso_date("2017-08-15"))


@pytest.mark.integration
def test_q11_unified_cli_provenance_dispatch(tmp_path):
    from kgc_eval import cq_pipeline

    result = cq_pipeline.run(
        cq_id="Q11", engine="provenance", annotations=ANNOT,
        parameters={"query_date": "2017-08-15"},
        output=tmp_path / "q11")
    assert result["status"] == "exact_match", result
    assert result["source_answer_count"] == 16
    assert (tmp_path / "q11/02_provenance_plan.json").exists()



@pytest.mark.integration
def test_q11_candidate_optional_calendar_and_exception_branches(tmp_path):
    """Exception-only service A and regular-only service B both yield trips."""
    from rdflib import Graph, Literal, URIRef
    from rdflib.namespace import RDF

    requested = q11.iso_date("2017-07-07")
    plan = q11.build_provenance_plan(
        q11.annotation(ANNOT), MAPPING, PREFIXES, requested=requested)
    n, paths = plan["nodes"], plan["paths"]
    graph = Graph()
    def resource(role, **keys):
        subject = n[role]["template"]
        for key, value in keys.items():
            subject = subject.replace("{" + key + "}", value)
        return URIRef(subject)
    def type_as(resource_iri, role):
        graph.add((resource_iri, RDF.type, URIRef(n[role]["class"])))
    def edge(subject, link, target):
        path = paths[link]
        assert len(path) == 1
        graph.add((subject, URIRef(path[0]["predicate"]), target))
    trips = []
    for service_id in ("A", "B"):
        trip = resource("trip", trip_id="trip_" + service_id)
        service = resource("service", service_id=service_id)
        type_as(trip, "trip")
        type_as(service, "service")
        edge(trip, "trip_to_service", service)
        trips.append({"trip_id": "trip_" + service_id})

    # No calendar for A: its exception is sufficient.
    exception = resource("exception", service_id="A", date="2017-07-07")
    type_as(exception, "exception")
    edge(resource("service", service_id="A"), "service_to_exception", exception)
    exc = plan["exception_attributes"]
    graph.add((exception, URIRef(exc["date"]["property"]),
               Literal("2017-07-07", datatype=URIRef(q11.XSD_DATE))))
    graph.add((exception, URIRef(exc["exception_type"]["property"]),
               URIRef(plan["codebooks"]["exception_type"]["1"])))

    # No exception for B: its regular calendar is sufficient.
    regular = resource("calendar", service_id="B")
    type_as(regular, "calendar")
    edge(resource("service", service_id="B"), "service_to_calendar", regular)
    cal = plan["calendar_attributes"]
    for field, value in (("start_date", "2017-06-29"),
                         ("end_date", "2018-06-29")):
        graph.add((regular, URIRef(cal[field]["property"]),
                   Literal(value, datatype=URIRef(q11.XSD_DATE))))
    graph.add((regular, URIRef(cal["friday"]["property"]),
               URIRef(plan["codebooks"]["friday"]["1"])))

    file = tmp_path / "optional_branches.ttl"
    graph.serialize(destination=file, format="turtle")
    answers, diagnostics = q11.evaluate_candidate(plan, file, trips, requested)
    assert answers == [(("trip_A",),), (("trip_B",),)]
    summary = diagnostics["diagnostics"]["service_decision_summary"]
    assert any("service/A" in value for value in summary["exception_added"])
    assert any("service/B" in value for value in summary["regular_active"])

    # Removing the exception must make A inactive, without affecting B.
    graph.remove((exception, URIRef(exc["exception_type"]["property"]), None))
    graph.remove((exception, URIRef(exc["date"]["property"]), None))
    graph.remove((resource("service", service_id="A"),
                  URIRef(paths["service_to_exception"][0]["predicate"]), exception))
    other = tmp_path / "missing_exception.ttl"
    graph.serialize(destination=other, format="turtle")
    answers, _ = q11.evaluate_candidate(plan, other, trips, requested)
    assert answers == [(("trip_B",),)]
