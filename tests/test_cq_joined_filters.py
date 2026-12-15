"""Positive/negative provenance controls without modifying reference resources."""
import csv
import json
from pathlib import Path

import pytest
import yaml
from rdflib import Graph

from kgc_eval import cq_joined_filters as joined
from kgc_eval import cq_shared as shared
from kgc_eval.cq_provenance import MatchingFailure, load_lineage

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/gtfs_compact"
ANNOTATIONS = ROOT / "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"
PREFIXES = CASE / "Ontologies/ontology_complete.ttl"


def annotation(cid):
    return next(q for q in yaml.safe_load(ANNOTATIONS.read_text(encoding="utf-8"))["questions"]
                if q["id"] == cid)


@pytest.mark.integration
def test_q13_existing_reference(tmp_path):
    result = joined.run(cq_id="Q13", annotations=ANNOTATIONS, mapping=CASE / "reference_mapping.csv",
        prefixes=PREFIXES, source_root=CASE / "InputData", graph=CASE / "reference_build/materialized.ttl",
        parameters={}, manifest=CASE / "source_preparation.json", out_dir=tmp_path)
    assert result["status"] == "exact_match", result
    assert result["candidate_count"] == result["source_count"] == 4
    plan = json.loads((tmp_path / "02_provenance_plan.json").read_text())
    assert plan["roles"]["access"]["node"] == plan["roles"]["station"]["node"]
    ir = json.loads((tmp_path / "02b_query_ir.json").read_text())
    assert ir["select"] == ["access", "station"]


@pytest.mark.integration
def test_q09_original_reference_unsupported():
    with pytest.raises(MatchingFailure, match="required source-join"):
        joined.resolve(annotation("Q09"), shared.mapping_rows(CASE / "reference_mapping.csv"),
                       shared.rdf_prefixes(PREFIXES), load_lineage(CASE / "source_preparation.json"),
                       {"latitude_threshold": "40.45"})


@pytest.mark.integration
def test_q09_positive_control(tmp_path):
    # Independent evaluator fixture: augment a COPY only, using original source
    # keys for the missing relationship; never alter the registered reference.
    mapping = tmp_path / "mapping.csv"
    with (CASE / "reference_mapping.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    rows.append({"Data Reference": "trips.csv shape_id", "Entity Class": "gtfs:Trip",
                 "Related Entity Class": "gtfs:Shape", "Ontology Property": "gtfs:shape",
                 "Subject Generation": "http://example.org/trip/{trip_id}",
                 "Join": "trips.csv shape_id = shape_index.csv shape_id"})
    with mapping.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    # Direct graph-scorer control, not a compiler/materialization control.
    from rdflib import URIRef
    g = Graph().parse(CASE / "reference_build/materialized.ttl", format="turtle")
    predicate = URIRef("http://vocab.gtfs.org/terms#shape")
    with (CASE / "InputData/trips.csv").open(encoding="utf-8-sig", newline="") as stream:
        for r in csv.DictReader(stream):
            if r["shape_id"]:
                g.add((URIRef("http://example.org/trip/" + r["trip_id"]), predicate,
                       URIRef("http://example.org/shape/" + r["shape_id"])))
    graph = tmp_path / "graph.ttl"
    g.serialize(destination=graph, format="turtle")
    result = joined.run(cq_id="Q09", annotations=ANNOTATIONS, mapping=mapping,
        prefixes=PREFIXES, source_root=CASE / "InputData", graph=graph,
        parameters={"latitude_threshold":"40.45"}, manifest=CASE / "source_preparation.json",
        out_dir=tmp_path / "result")
    assert result["status"] == "exact_match", result
    assert result["candidate_count"] == result["source_count"] == 11


@pytest.mark.integration
@pytest.mark.parametrize("direction,composite", [
    ("point_to_shape", False), ("point_to_shape", True),
    ("shape_to_point", True),
])
def test_q09_reverse_point_relationship(tmp_path, direction, composite):
    """A source-grounded point-to-shape edge is equally usable."""
    from rdflib import URIRef, Literal
    from rdflib.namespace import RDF, XSD
    q = annotation("Q09")
    rows = []
    def add(ref, cls, template, prop, related="", join="", dtype=""):
        rows.append({"Data Reference": ref, "Entity Class": cls,
                     "Subject Generation": template, "Ontology Property": prop,
                     "Related Entity Class": related, "Join": join,
                     "Datatype": dtype, "Function Name": "", "Function Output": "",
                     "Language Annotations": "", "Object Term Type": "",
                     "_line": len(rows)+2})
    base = "https://example.org/"
    trip, shape, point = base+"trip/{trip_id}", base+"shape/{shape_id}", base+"point/{shape_id}_{shape_pt_sequence}"
    add("trips.csv trip_id", base+"Trip", trip, base+"id", dtype="xsd:string")
    add("shapes.csv shape_id", base+"Shape", shape, base+"id", dtype="xsd:string")
    add("trips.csv shape_id", base+"Trip", trip, base+"shape", base+"Shape",
        "trips.csv shape_id = shapes.csv shape_id")
    point_subject = direction == "point_to_shape"
    add("shapes.csv shape_id", base+("Point" if point_subject else "Shape"),
        point if point_subject else shape, base+"shape",
        base+("Shape" if point_subject else "Point"),
        "shapes.csv shape_id = shapes.csv shape_id"
        + (" and shapes.csv shape_pt_sequence = shapes.csv shape_pt_sequence" if composite else ""))
    add("shapes.csv shape_pt_lat", base+"Point", point, base+"lat", dtype="xsd:float")
    params = {"latitude_threshold": "40.45"}
    plan = joined.resolve(q, rows, shared.rdf_prefixes(PREFIXES), {}, params)
    assert plan["point"]["direction"] == direction
    assert len(plan["point"]["edge"]["conditions"]) == (2 if composite else 1)
    query = joined.query_ir(plan)
    pattern = ("?point <https://example.org/shape> ?shape" if point_subject
               else "?shape <https://example.org/shape> ?point")
    assert pattern in shared.render_query(query)
    assert "?trip a <https://example.org/Trip>" in shared.render_query(query)
    g = Graph()
    t, s, p = map(URIRef, (base+"trip/T", base+"shape/S", base+"point/S_1"))
    g.add((t, URIRef(base+"shape"), s))
    g.add((p if point_subject else s, URIRef(base+"shape"), s if point_subject else p))
    for resource, cls in ((t, "Trip"), (s, "Shape"), (p, "Point")):
        g.add((resource, RDF.type, URIRef(base+cls)))
    g.add((p, URIRef(base+"lat"), Literal(41.0, datatype=XSD.float)))
    graph = tmp_path / "reverse.ttl"
    g.serialize(destination=graph, format="turtle")
    result = joined.execute_query_ir(graph, query, {"trip": {str(t): ("T",)}, "shape": {str(s): ("S",)}}, timeout_seconds=30)
    assert result["status"] == "ok", result
    assert result["rows"] == [(("T",), ("S",))]
    # A missing relationship cannot be reconstructed just from source keys.
    with pytest.raises(MatchingFailure, match="shape-point"):
        joined.resolve(q, [row for row in rows if not (row["Data Reference"].startswith("shapes.csv") and row["Join"])],
                       shared.rdf_prefixes(PREFIXES), {}, params)
    # A composite condition cannot substitute for the required shape key.
    wrong = [dict(row) for row in rows]
    link = next(row for row in wrong if row["Data Reference"].startswith("shapes.csv") and row["Join"])
    link["Join"] = "shapes.csv shape_pt_sequence = shapes.csv shape_pt_sequence"
    with pytest.raises(MatchingFailure, match="shape-point"):
        joined.resolve(q, wrong, shared.rdf_prefixes(PREFIXES), {}, params)
    # Do not recover absent candidate relations using the source snapshot.
    g.remove((p if point_subject else s, URIRef(base+"shape"), s if point_subject else p))
    g.serialize(destination=graph, format="turtle")
    missing = joined.execute_query_ir(graph, query,
        {"trip": {str(t): ("T",)}, "shape": {str(s): ("S",)}}, timeout_seconds=30)
    assert missing["status"] == "ok" and missing["rows"] == []
