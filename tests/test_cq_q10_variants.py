from __future__ import annotations

import csv

import pytest
from kgc_eval import cq_q10_duration as q10
from kgc_eval.cq_sparql_executor import execute_query_ir
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD


def reversed_relation(tmp_path, target_key):
    with q10.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    edge = next(
        row
        for row in rows
        if row["Data Reference"] == "stop_times.csv trip_id"
        and row["Ontology Property"] == "gtfs:trip"
    )
    edge.update(
        {
            "Data Reference": "trips.csv trip_id",
            "Ontology Property": "https://example.org/hasStopEvent",
            "Entity Class": "gtfs:Trip",
            "Related Entity Class": "gtfs:StopTime",
            "Subject Generation": "http://example.org/trip/{trip_id}",
            "Join": f"trips.csv trip_id = stop_times.csv {target_key}",
        }
    )
    path = tmp_path / "reversed.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return q10.build_provenance_plan(
        q10.annotation(q10.ANNOTATIONS), path, q10.PREFIXES, q10.MANIFEST
    )


def test_reversed_mapping_fails_if_join_not_source_key_proven(tmp_path):
    with pytest.raises(q10.UnsupportedQ10, match="source-key"):
        reversed_relation(tmp_path, "stop_id")


@pytest.mark.integration
def test_reversed_relationship_toy_sparql(tmp_path):
    plan = reversed_relation(tmp_path, "trip_id")
    graph = Graph()
    for name, seconds in (("long", 1900), ("short", 1800)):
        trip = URIRef("http://example.org/trip/" + name)
        graph.add((trip, RDF.type, URIRef(plan["role"]["trip_class"])))
        for index, value in enumerate(
            ("00:00:00", f"00:{seconds // 60:02d}:{seconds % 60:02d}")
        ):
            stop = URIRef(f"http://example.org/stoptimes/{name}_{index}.0")
            graph.add((stop, RDF.type, URIRef(plan["role"]["stop_class"])))
            graph.add((trip, URIRef(plan["link"]["predicate"]), stop))
            graph.add(
                (
                    stop,
                    URIRef(plan["attributes"]["sequence"]["predicate"]),
                    Literal(index, datatype=XSD.nonNegativeInteger),
                )
            )
            for attr in ("departure", "arrival"):
                graph.add(
                    (
                        stop,
                        URIRef(plan["attributes"][attr]["predicate"]),
                        Literal(value, datatype=XSD.string),
                    )
                )
    rdf = tmp_path / "reversed.ttl"
    graph.serialize(destination=rdf, format="turtle")
    query = q10.build_query_ir(plan)
    scalar = execute_query_ir(rdf, query, {}, timeout_seconds=25)
    assert scalar["status"] == "ok", scalar
    assert scalar["rows"] == [(1,)]
