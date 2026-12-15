"""Q10 GTFS-duration operator, provenance resolution, and shared SPARQL regression."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_q10_duration as q10
from kgc_eval import cq_pipeline
from kgc_eval import cq_shared as ir
from kgc_eval import cq_sparql_executor as executor

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / q10.SOURCE
MAPPING = ROOT / q10.MAPPING
ANNOT = ROOT / q10.ANNOTATIONS
PREFIXES = ROOT / q10.PREFIXES
MANIFEST = ROOT / q10.MANIFEST


@pytest.mark.integration
def test_gtfs_extended_hours_and_sequence_parsing():
    assert q10.elapsed_seconds("24:30:00") == 88200
    assert q10.elapsed_seconds("100:00:01") == 360001
    assert q10.integer_sequence("3.0") == 3
    for invalid in ("23:59:60", "-01:00:00", "24:4:00", "", "23:00"):
        with pytest.raises(q10.UnsupportedQ10):
            q10.elapsed_seconds(invalid)
    for invalid in ("", "2.5", "-1", "not a number"):
        with pytest.raises(q10.UnsupportedQ10):
            q10.integer_sequence(invalid)


@pytest.mark.integration
def test_q10_original_gtfs_source_gold():
    gold, details = q10.source_oracle(q10.annotation(ANNOT), SOURCE, MANIFEST)
    assert gold == [(Decimal(14),)]
    assert details["trip_count"] == 18
    assert details["qualifying_trip_count"] == 14
    assert details["imputation_count"] == 18


@pytest.mark.integration
def test_q10_mapping_driven_plan_and_typed_ir():
    plan = q10.build_provenance_plan(
        q10.annotation(ANNOT), MAPPING, PREFIXES, MANIFEST)
    assert plan["link"]["direction"] == "stop_time_to_trip"
    assert plan["attributes"]["sequence"]["mapped_source"] == "normalized_stop_sequence"
    assert plan["attributes"]["departure"]["source"] == "departure_time"
    tree = q10.build_query_ir(plan)
    query = ir.render_query(tree)
    assert isinstance(tree.aggregate, ir.Aggregate)
    assert "COUNT(DISTINCT ?trip)" in query
    assert "SELECT ?trip (MIN(?sequence) AS ?minSequence)" in query
    assert "(MAX(?sequence) AS ?maxSequence)" in query
    assert "GROUP BY ?trip" in query
    assert "NOT EXISTS" not in query
    assert "STRBEFORE" in query and "STRAFTER" in query
    assert "3600" in query and "1800" in query
    assert "gtfs:trip" not in query
    assert ir.to_report(tree)["aggregate"]["output"] == "trip_count"


def fixture_source_and_graph(tmp_path, plan):
    source = tmp_path / "sources"
    source.mkdir()
    # Trip 1: 31 minutes; trip 2: exactly 30; trip 3: crosses midnight;
    # trip 4: too short. Blank first sequence is justified by the manifest
    # and contiguous subsequent sequences.
    entries = {
        "trip1": [
            ("", "00:00:00", "00:00:00"),
            ("1.0", "00:31:00", "00:31:00"),
        ],
        "trip2": [
            ("0.0", "00:00:00", "00:00:00"),
            ("1.0", "00:30:00", "00:30:00"),
        ],
        "trip3": [
            ("0.0", "23:55:00", "23:55:00"),
            ("1.0", "24:40:00", "24:40:00"),
        ],
        "trip4": [
            ("0.0", "00:00:00", "00:00:00"),
            ("1.0", "00:10:00", "00:10:00"),
        ],
    }
    with (source / "stop_times.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=[
                "trip_id", "stop_sequence", "arrival_time", "departure_time"
            ])
        writer.writeheader()
        for trip_id, values in entries.items():
            for seq, arrival, departure in values:
                writer.writerow({
                    "trip_id": trip_id, "stop_sequence": seq,
                    "arrival_time": arrival, "departure_time": departure,
                })
    with (source / "trips.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["trip_id"])
        writer.writeheader()
        writer.writerows({"trip_id": trip_id} for trip_id in entries)
    graph = Graph()
    trip_cls = URIRef(plan["role"]["trip_class"])
    stop_cls = URIRef(plan["role"]["stop_class"])
    link = URIRef(plan["link"]["predicate"])
    attrs = plan["attributes"]
    for trip_id, values in entries.items():
        trip = URIRef("http://example.org/trip/" + trip_id)
        graph.add((trip, RDF.type, trip_cls))
        for index, (_, arrival, departure) in enumerate(values):
            stop = URIRef("http://example.org/stoptimes/" + trip_id + "_" + str(index))
            graph.add((stop, RDF.type, stop_cls))
            graph.add((stop, link, trip))
            graph.add((stop, URIRef(attrs["sequence"]["predicate"]),
                       Literal(index, datatype=XSD.nonNegativeInteger)))
            for key, text in (("arrival", arrival), ("departure", departure)):
                graph.add((stop, URIRef(attrs[key]["predicate"]),
                           Literal(text, datatype=XSD.string)))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    return source, rdf


@pytest.mark.integration
def test_q10_independent_source_oracle_and_spaqrl_toy(tmp_path):
    plan = q10.build_provenance_plan(
        q10.annotation(ANNOT), MAPPING, PREFIXES, MANIFEST)
    source, rdf = fixture_source_and_graph(tmp_path, plan)
    gold, evidence = q10.source_oracle(q10.annotation(ANNOT), source, MANIFEST)
    assert gold == [(Decimal(2),)]
    assert evidence["imputation_count"] == 1
    assert evidence["boundary_exactly_1800"] == 1
    result = executor.execute_query_ir(
        rdf, q10.build_query_ir(plan), {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == gold
    report = q10.run(
        ANNOT, MAPPING, source, MANIFEST, PREFIXES, rdf,
        tmp_path / "report", timeout=30, diagnose_identities=True)
    assert report["status"] == "exact_match", report
    assert report["source_count"] == report["candidate_count"] == 2
    assert report["trip_identity_diagnostic"]["status"] == "exact_match"


@pytest.mark.integration
@pytest.mark.parametrize("representation", ["renamed_vocabulary", "alternative_iri_templates"])
def test_q10_query_reconstruction_with_alternative_mapping(tmp_path, representation):
    with MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        columns, records = list(reader.fieldnames), list(reader)
    prefix = tmp_path / "alternate.ttl"
    prefix.write_text(
        "@prefix gtfs: <http://vocab.gtfs.org/terms#> .\n"
        "@prefix alternate: <http://example.org/q10-alternative#> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n",
        encoding="utf-8")
    for row in records:
        if representation == "renamed_vocabulary":
            if row["Entity Class"] == "gtfs:StopTime":
                row["Entity Class"] = "alternate:PlatformEvent"
            if row["Entity Class"] == "gtfs:Trip":
                row["Entity Class"] = "alternate:VehicleJourney"
            if row["Related Entity Class"] == "gtfs:Trip":
                row["Related Entity Class"] = "alternate:VehicleJourney"
            row["Ontology Property"] = {
                "gtfs:trip": "alternate:forJourney",
                "gtfs:stopSequence": "alternate:sequence",
                "gtfs:arrivalTime": "alternate:arrival",
                "gtfs:departureTime": "alternate:departure",
            }.get(row["Ontology Property"], row["Ontology Property"])
        else:
            if row["Subject Generation"].startswith(
                    "http://example.org/stoptimes/"):
                row["Subject Generation"] = (
                    "http://example.org/q10/v2/events/{trip_id}/{iri_stop_sequence}")
            elif row["Subject Generation"].startswith("http://example.org/trip/"):
                row["Subject Generation"] = (
                    "http://example.org/q10/v2/journeys/{trip_id}")
    candidate_map = tmp_path / "candidate_mapping.csv"
    with candidate_map.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(records)
    plan = q10.build_provenance_plan(
        q10.annotation(ANNOT), candidate_map, prefix, MANIFEST)
    source, rdf = fixture_source_and_graph(tmp_path, plan)
    result = q10.run(
        ANNOT, candidate_map, source, MANIFEST, prefix,
        rdf, tmp_path / "report", timeout=30)
    assert result["status"] == "exact_match", result
    generated = (tmp_path / "report/03_generated_query.rq").read_text(
        encoding="utf-8")
    if representation == "renamed_vocabulary":
        assert "q10-alternative#" in generated
    else:
        assert "http://vocab.gtfs.org/terms#" in generated


@pytest.mark.integration
def test_q10_rejects_missing_required_source_value_mapping(tmp_path):
    import csv
    with MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        header, rows = list(reader.fieldnames), list(reader)
    rows = [
        row for row in rows
        if row["Data Reference"] != "stop_times.csv arrival_time"
    ]
    path = tmp_path / "missing.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(q10.UnsupportedQ10, match="arrival"):
        q10.build_provenance_plan(
            q10.annotation(ANNOT), path, PREFIXES, MANIFEST)


@pytest.mark.integration
def test_q10_rejects_missing_source_manifest_evidence(tmp_path):
    bad = tmp_path / "source_preparation.json"
    bad.write_text('{"operations":[]}', encoding="utf-8")
    with pytest.raises(q10.UnsupportedQ10, match="sequence provenance"):
        q10.source_oracle(q10.annotation(ANNOT), SOURCE, bad)


@pytest.mark.integration
def test_q10_unified_dispatch_parameter_validation(tmp_path):
    with pytest.raises(ValueError, match="does not accept"):
        cq_pipeline.run(
            cq_id="Q10", engine="provenance", annotations=ANNOT,
            execution_backend="sparql",
            parameters={"query_date": "2017-12-08"},
            output=tmp_path)
    with pytest.raises(ValueError, match="SPARQL execution"):
        cq_pipeline.run(
            cq_id="Q10", engine="provenance", annotations=ANNOT,
            output=tmp_path)


@pytest.mark.integration
def test_q10_numeric_ir_fails_closed_on_unrecognized_function():
    good = ir.Triple(ir.var("entity"), ir.rdf_type(),
                     ir.iri("http://example.org/Entity"))
    tree = ir.QueryIR(select=["entity"], triples=[good],
                      calculations=[ir.ComputedBinding(
                          "unsafe", ir.ScalarCall("raw_sparql", (ir.var("entity"),)))])
    with pytest.raises(ir.QueryPlanError, match="Unsupported scalar function"):
        ir.render_query(tree)


@pytest.mark.integration
def test_grouped_query_ir_rejects_unbound_aggregate_or_group():
    p = ir.iri("http://example.org/p")
    base = ir.Triple(ir.var("s"), p, ir.var("value"))
    invalid = ir.QueryIR(
        select=["result"], triples=[base],
        subqueries=[ir.GroupedSubquery(
            triples=(base,), group_by=("unbound",),
            aggregates=(ir.GroupAggregate("minimum", "min", "value"),),
        )],
    )
    with pytest.raises(ir.QueryPlanError, match="GROUP BY variable"):
        ir.render_query(invalid)
    invalid.subqueries = [ir.GroupedSubquery(
        triples=(base,), group_by=("s",),
        aggregates=(ir.GroupAggregate("minimum", "min", "missing"),),
    )]
    with pytest.raises(ir.QueryPlanError, match="operand is not bound"):
        ir.render_query(invalid)


@pytest.mark.integration
@pytest.mark.integration
def test_q10_full_source_and_real_materialization(tmp_path):
    result = q10.run(
        ANNOT, MAPPING, SOURCE, MANIFEST, PREFIXES,
        ROOT / q10.GRAPH, tmp_path, timeout=90)
    assert result["status"] == "exact_match", result


@pytest.mark.integration
def test_q10_direct_time_datatype_uses_actual_rdf_lexical_values(tmp_path):
    with MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = list(reader.fieldnames), list(reader)
    for row in rows:
        if row["Data Reference"] in {"stop_times.csv arrival_time", "stop_times.csv departure_time"}:
            row["Datatype"] = "xsd:time"
    mapping = tmp_path / "time.csv"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    plan = q10.build_provenance_plan(q10.annotation(ANNOT), mapping, PREFIXES, MANIFEST)
    assert plan["attributes"]["arrival"]["datatype"] == str(XSD.time)
    source, rdf = fixture_source_and_graph(tmp_path, plan)
    graph = Graph().parse(rdf, format="turtle")
    for field in ("arrival", "departure"):
        predicate = URIRef(plan["attributes"][field]["predicate"])
        for subject, value in list(graph.subject_objects(predicate)):
            graph.remove((subject, predicate, value))
            graph.add((subject, predicate, Literal(str(value), datatype=XSD.time, normalize=False)))
    graph.serialize(destination=rdf, format="turtle")
    gold, _ = q10.source_oracle(q10.annotation(ANNOT), source, MANIFEST)
    result = executor.execute_query_ir(rdf, q10.build_query_ir(plan), {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == gold == [(Decimal(2),)]
    # Change an actual graph value: the source oracle must not restore it.
    predicate = URIRef(plan["attributes"]["arrival"]["predicate"])
    subject = URIRef("http://example.org/stoptimes/trip3_1")
    graph.set((subject, predicate, Literal("24:00:00", datatype=XSD.time, normalize=False)))
    graph.serialize(destination=rdf, format="turtle")
    result = executor.execute_query_ir(rdf, q10.build_query_ir(plan), {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == [(Decimal(1),)]


@pytest.mark.integration
def test_q10_direct_alternative_key_requires_bijective_source_partition(tmp_path):
    base = "https://example.org/"
    trip = base + "trip/{trip_id}"
    event = base + "event/{trip_id}/{stop_id}/{arrival_time}"
    fields = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
              "Subject Generation", "Join", "Datatype", "Language Annotations",
              "Function Name", "Function Output", "Object Term Type"]
    rows = [
        {"Data Reference": "trips.csv trip_id", "Ontology Property": base + "id",
         "Entity Class": base + "Trip", "Subject Generation": trip, "Datatype": "xsd:string"},
        {"Data Reference": "stop_times.csv trip_id", "Ontology Property": base + "trip",
         "Entity Class": base + "Event", "Related Entity Class": base + "Trip",
         "Subject Generation": event, "Join": "stop_times.csv trip_id = trips.csv trip_id"},
    ]
    for field in ("stop_sequence", "arrival_time", "departure_time"):
        rows.append({"Data Reference": "stop_times.csv " + field,
                     "Ontology Property": base + field, "Entity Class": base + "Event",
                     "Subject Generation": event, "Datatype": "xsd:string"})
    mapping = tmp_path / "mapping.csv"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    source = tmp_path / "stop_times.csv"
    source.write_text("trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
                      "T,A,0,00:00:00,00:00:00\n"
                      "T,B,1,00:31:00,00:31:00\n", encoding="utf-8")
    plan = q10.build_provenance_plan(q10.annotation(ANNOT), mapping, PREFIXES, MANIFEST,
                                     source_root=tmp_path)
    assert plan["identity_key_mode"] == "verified_candidate_alternative_key"
    graph = Graph()
    t = URIRef(base + "trip/T")
    graph.add((t, RDF.type, URIRef(base + "Trip")))
    for stop, seq, time in (("A", "0", "00:00:00"), ("B", "1", "00:31:00")):
        s = URIRef(base + "event/T/" + stop)
        graph.add((s, RDF.type, URIRef(base + "Event")))
        graph.add((s, URIRef(base + "trip"), t))
        graph.add((s, URIRef(base + "stop_sequence"), Literal(seq)))
        for field in ("arrival_time", "departure_time"):
            graph.add((s, URIRef(base + field), Literal(time)))
    rdf = tmp_path / "graph.ttl"
    graph.serialize(destination=rdf, format="turtle")
    result = executor.execute_query_ir(rdf, q10.build_query_ir(plan), {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == [(Decimal(1),)]
    with source.open("a", encoding="utf-8") as stream:
        stream.write("T,A,2,00:00:00,00:00:00\n")
    with pytest.raises(q10.UnsupportedQ10, match="verified alternative key"):
        q10.build_provenance_plan(q10.annotation(ANNOT), mapping, PREFIXES, MANIFEST,
                                 source_root=tmp_path)
