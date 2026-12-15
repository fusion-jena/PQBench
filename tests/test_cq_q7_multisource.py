"""Q07 multi-table query composition and source-grounded validation.

The main integration case runs against the compact reference materialization.
These tests do not take expected SPARQL from the original GTFS benchmark.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import yaml
from kgc_eval.cq_q7_multisource import (
    UnsupportedQ7,
    compose,
    load_mapping,
    resolve,
    run,
    source_oracle,
)
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/gtfs_compact"
ANNOTATIONS = ROOT / "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"
EXECUTABLE = CASE / "reference_mapping.csv"
GRAPH = CASE / "reference_build/materialized.ttl"
ONTOLOGY = CASE / "Ontologies/ontology_complete.ttl"
MANIFEST = CASE / "source_preparation.json"


def cq():
    return next(
        q
        for q in yaml.safe_load(ANNOTATIONS.read_text(encoding="utf-8"))["questions"]
        if q["id"] == "Q07"
    )


def test_source_oracle_q7_route_accessible_stop():
    q = cq()
    sources = {
        name: CASE / "InputData" / name
        for name in ("trips.csv", "stop_times.csv", "stops.csv")
    }
    keys, progress, _ = source_oracle(q, sources, "4__1___")
    assert keys == [("par_4_12",)]
    assert progress[-1]["count"] == 1


def test_generate_joined_query_and_enum_filter():
    q = cq()
    plan = resolve(q, load_mapping(EXECUTABLE), MANIFEST, ONTOLOGY, "4__1___")
    sparql = compose(q, plan)
    assert "SELECT DISTINCT ?stop" in sparql
    assert "http://vocab.gtfs.org/terms#route" in sparql
    assert "http://vocab.gtfs.org/terms#trip" in sparql
    assert "http://vocab.gtfs.org/terms#stop" in sparql
    assert "http://vocab.gtfs.org/terms#wheelchairAccessible" in sparql
    assert "http://transport.linkeddata.es/kos/wheelchair-accesible/accesible" in sparql
    assert plan["source_aliases"]["stops_stop.csv"]["original"] == "stops.csv"
    assert plan["literal_filter"]["function"] == "kgc:enumIRI"
    assert len(plan["source_joins"]) == 2


@pytest.mark.integration
def test_full_materialized_q7_route(tmp_path):
    report = run(
        ANNOTATIONS,
        EXECUTABLE,
        CASE / "InputData",
        MANIFEST,
        ONTOLOGY,
        GRAPH,
        tmp_path,
        "4__1___",
    )
    assert report["status"] == "exact_match", report
    assert report["source_answer_count"] == 1
    assert report["candidate_answer_count"] == 1
    assert report["missing_count"] == report["extra_count"] == 0
    assert json.loads((tmp_path / "04_candidate_answers.json").read_text())[0][
        "source_identity"
    ] == ["par_4_12"]


@pytest.mark.integration
def test_no_matching_route_has_empty_distinct_answer(tmp_path):
    report = run(
        ANNOTATIONS,
        EXECUTABLE,
        CASE / "InputData",
        MANIFEST,
        ONTOLOGY,
        GRAPH,
        tmp_path,
        "nonexistent_route",
    )
    assert report["status"] == "exact_match"
    assert report["source_answer_count"] == 0
    assert report["candidate_answer_count"] == 0


@pytest.mark.integration
def test_lost_membership_edge_reports_missing(tmp_path):
    q = cq()
    plan = resolve(q, load_mapping(EXECUTABLE), MANIFEST, ONTOLOGY, "4__1___")
    shape = URIRef(plan["parameter"]["candidate_route_iri"])
    trip = URIRef("http://example.org/trip/test")
    event = URIRef("http://example.org/event/test")
    stop = URIRef(
        plan["role_bindings"]["stop"]["template"].replace("{stop_id}", "par_4_12")
    )
    edges = {r["kind"]: URIRef(r["predicate"]) for r in plan["relationships"]}
    classes = plan["role_bindings"]
    g = Graph()
    g.add((trip, RDF.type, URIRef(classes["trip"]["class"])))
    g.add((event, RDF.type, URIRef(plan["association_node"]["class"])))
    g.add((stop, RDF.type, URIRef(classes["stop"]["class"])))
    g.add((stop, RDF.type, URIRef(plan["literal_filter"]["value_subject_class"])))
    g.add((trip, edges["trip_to_route"], shape))
    g.add((event, edges["event_to_trip"], trip))
    g.add((event, edges["event_to_stop"], stop))
    g.add(
        (
            stop,
            URIRef(plan["literal_filter"]["property"]),
            URIRef(plan["literal_filter"]["object_value"]),
        )
    )
    path = tmp_path / "one_stop.ttl"
    g.serialize(destination=path, format="turtle")
    good = run(
        ANNOTATIONS,
        EXECUTABLE,
        CASE / "InputData",
        MANIFEST,
        ONTOLOGY,
        path,
        tmp_path / "good",
        "4__1___",
    )
    assert good["status"] == "exact_match"
    g.remove((event, edges["event_to_stop"], stop))
    g.serialize(destination=path, format="turtle")
    broken = run(
        ANNOTATIONS,
        EXECUTABLE,
        CASE / "InputData",
        MANIFEST,
        ONTOLOGY,
        path,
        tmp_path / "broken",
        "4__1___",
    )
    assert broken["status"] == "mismatch"
    assert broken["missing_count"] == 1
    assert broken["extra_count"] == 0


def test_incorrect_relationship_mapping_is_rejected(tmp_path):
    with EXECUTABLE.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = reader.fieldnames
    target = next(
        r
        for r in rows
        if r["Ontology Property"] == "gtfs:stop"
        and r["Entity Class"] == "gtfs:StopTime"
    )
    target["Join"] = "stop_times.csv stop_id = stops_stop.csv stop_code"
    mapping = tmp_path / "bad.csv"
    with mapping.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(UnsupportedQ7):
        resolve(cq(), load_mapping(mapping), MANIFEST, ONTOLOGY, "4__1___")
