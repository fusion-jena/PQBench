"""Direct sequence controls: no candidate preparation or source-value repair."""
import csv
import json
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_q10_duration as duration
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/gtfs_compact"
ANNOT = ROOT / "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"
PREFIXES = CASE / "Ontologies/ontology_complete.ttl"
EX = Namespace("http://example.org/direct/")


@pytest.mark.integration
@pytest.mark.parametrize("missing,expected", [(False, 1), (True, 0)])
def test_q10_direct_sequence(tmp_path, missing, expected):
    mapping = tmp_path / "mapping.csv"
    with (CASE / "reference_mapping.csv").open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    for row in rows:
        row["Subject Generation"] = row["Subject Generation"].replace("{iri_stop_sequence}", "{stop_sequence}")
        if row["Data Reference"] == "stop_times.csv normalized_stop_sequence":
            row["Data Reference"] = "stop_times.csv stop_sequence"
            row["Datatype"] = "xsd:string"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    empty = tmp_path / "empty.json"
    empty.write_text('{"operations":[]}', encoding="utf-8")
    plan = duration.build_provenance_plan(duration.annotation(ANNOT), mapping, PREFIXES, empty)
    assert plan["direct_sequence"] is True
    from rdflib import URIRef
    graph = Graph()
    trip = EX.trip
    graph.add((trip, RDF.type, URIRef(plan["role"]["trip_class"])))
    for idx, seq, time in [(0, "", "00:00:00"), (1, "2.0", "00:20:00"), (2, "10.0", "00:40:00")]:
        stop = EX[f"stop{idx}"]
        graph.add((stop, RDF.type, URIRef(plan["role"]["stop_class"])))
        graph.add((stop, URIRef(plan["link"]["predicate"]), trip))
        for field, value in [("sequence", seq), ("arrival", time), ("departure", time)]:
            if field == "sequence" and idx == 0 and missing:
                continue
            graph.add((stop, URIRef(plan["attributes"][field]["predicate"]), Literal(value, datatype=XSD.string)))
    rdf = tmp_path / "graph.ttl"
    graph.serialize(destination=rdf, format="turtle")
    result = execute_query_ir(rdf, duration.build_query_ir(plan), {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == [(expected,)]


@pytest.mark.integration
def test_numeric_order_preserves_observed_lexical_values(tmp_path):
    graph = Graph()
    for idx, seq in enumerate(["10.0", "", "2.0", "bad"]):
        graph.add((EX[f"s{idx}"], EX.sequence, Literal(seq)))
    graph.add((EX.missing, RDF.type, EX.Stop))
    rdf = tmp_path / "graph.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(select=["sequence"],
        triples=[shared.Triple(shared.var("stop"), shared.iri(str(EX.sequence)), shared.var("sequence"))],
        regex_filters=[shared.RegexFilter(shared.ScalarCall("str", (shared.var("sequence"),)), r"^(|[0-9]+([.]0+)?)$")],
        calculations=[shared.ComputedBinding("numericSequence", shared.ScalarCall("blank_as_zero_decimal", (shared.var("sequence"),)))],
        order_by=[("numericSequence", "asc")])
    result = execute_query_ir(rdf, ir, {}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert [d["rdf_bindings"]["sequence"]["value"] for d in result["details"]] == ["", "2.0", "10.0"]


@pytest.mark.integration
@pytest.mark.parametrize(("missing", "independent_key"), [(False, False), (True, False), (True, True)])
def test_q14_direct_planner_and_pq_export(tmp_path, missing, independent_key):
    from dataclasses import replace
    from kgc_eval import cq_dataset, cq_pq_candidate

    source = tmp_path / "sources"
    source.mkdir()
    def write_csv(path, fields, rows):
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    trips = [{"trip_id": "t1", "route_id": "r1"}, {"trip_id": "t2", "route_id": "r1"}]
    stops = [{"stop_id": "s1", "stop_name": "A"}]
    events = [
        {"trip_id": trip, "stop_id": "s1", "stop_sequence": seq,
         "arrival_time": time, "departure_time": time}
        for trip, seq, time in [("t2", "10.0", "00:45:00"), ("t1", "1.0", "00:40:00"),
                                ("t2", "2.0", "00:00:00"), ("t1", "", "00:00:00")]
    ]
    if independent_key:
        for i, event in enumerate(events):
            event["event_id"] = str(i)
    for name, rows in [("trips", trips), ("stops", stops), ("stop_times", events)]:
        write_csv(source / (name + ".csv"), list(rows[0]), rows)
    write_csv(source / "routes.csv", ["route_id"], [{"route_id": "r1"}])
    mapping = tmp_path / "mapping.csv"
    with (CASE / "reference_mapping.csv").open(encoding="utf-8-sig", newline="") as stream:
        fields = csv.DictReader(stream).fieldnames
    rows = []
    templates = {"Trip": str(EX) + "trip/{trip_id}", "Route": str(EX) + "route/{route_id}",
                 "Stop": str(EX) + "stop/{stop_id}", "StopTime": str(EX) + "event/{trip_id}_{stop_sequence}"}
    if independent_key:
        templates["StopTime"] = str(EX) + "record/{event_id}"
    def row(file, column, cls, pred, target="", join=""):
        rows.append({"Data Reference": f"{file}.csv {column}", "Entity Class": "gtfs:" + cls,
                     "Ontology Property": "gtfs:" + pred, "Subject Generation": templates[cls],
                     "Related Entity Class": "gtfs:" + target if target else "", "Join": join,
                     "Datatype": "" if target else "xsd:string"})
    row("trips", "trip_id", "Trip", "id")
    row("routes", "route_id", "Route", "id")
    row("stops", "stop_id", "Stop", "id")
    row("trips", "route_id", "Trip", "route", "Route", "trips.csv route_id = routes.csv route_id")
    row("stop_times", "trip_id", "StopTime", "trip", "Trip", "stop_times.csv trip_id = trips.csv trip_id")
    row("stop_times", "stop_id", "StopTime", "stop", "Stop", "stop_times.csv stop_id = stops.csv stop_id")
    for field, pred in [("stop_sequence", "stopSequence"), ("arrival_time", "arrivalTime"), ("departure_time", "departureTime")]:
        row("stop_times", field, "StopTime", pred)
    write_csv(mapping, fields, rows)
    vocab = Namespace("http://vocab.gtfs.org/terms#")
    g = Graph()
    for t in trips:
        trip = EX["trip/" + t["trip_id"]]
        g.add((trip, RDF.type, vocab.Trip))
        g.add((trip, vocab.route, EX["route/r1"]))
    g.add((EX["route/r1"], RDF.type, vocab.Route))
    g.add((EX["stop/s1"], RDF.type, vocab.Stop))
    for e in events:
        event = URIRef(templates["StopTime"].format(**e))
        g.add((event, RDF.type, vocab.StopTime))
        g.add((event, vocab.trip, EX["trip/" + e["trip_id"]]))
        g.add((event, vocab.stop, EX["stop/s1"]))
        for field, pred in [("stop_sequence", "stopSequence"), ("arrival_time", "arrivalTime"), ("departure_time", "departureTime")]:
            if missing and field == "stop_sequence" and not e[field]:
                continue
            g.add((event, vocab[pred], Literal(e[field], datatype=XSD.string)))
    rdf = tmp_path / "graph.ttl"
    g.serialize(destination=rdf, format="turtle")
    contract = cq_dataset.load(CASE / "cq_contract.json", root=ROOT)
    # Exercise the actual candidate subprocess/export path without requiring
    # preparation. Keep the release's original gold resource files unchanged.
    planners = dict(contract.planners)
    for cid in ("Q10", "Q14"):
        planners[cid] = replace(planners[cid], preparation_required=None)
    contract = replace(contract, planners=planners)
    out = tmp_path / "pq"
    answers = cq_pq_candidate.execute(mapping=mapping, graph=rdf, prefixes=PREFIXES,
        out_dir=out, contract=contract, source_root=source, cq_ids=["Q10", "Q14"],
        gold_manifest=CASE / "source_preparation.json", allow_required_preparation=False, timeout=30)
    for cid in ("Q10", "Q14"):
        result = json.loads((answers / (cid + ".json")).read_text(encoding="utf-8"))
        assert result["status"] == "answered", result
    q14 = json.loads((answers / "Q14.json").read_text(encoding="utf-8"))
    lost_event = missing and not independent_key
    assert [r[4] for r in q14["rows"]] == (["1.0", "2.0", "10.0"] if lost_event else ["", "1.0", "2.0", "10.0"])
    comparison = json.loads((out / "Q14/06_comparison.json").read_text(encoding="utf-8"))
    assert comparison["status"] == ("mismatch" if lost_event else "exact_match"), comparison
    q10 = json.loads((answers / "Q10.json").read_text(encoding="utf-8"))
    assert int(q10["rows"][0][0]) == (1 if lost_event else 2)
