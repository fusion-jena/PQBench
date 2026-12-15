"""Q03 OPTIONAL source-code normalization and shared QueryIR execution tests."""
from __future__ import annotations

import csv

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from kgc_eval import cq_optional_rows as optional
from kgc_eval import cq_pipeline
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir


PARAMS = {"location_type_code": "1"}
ENTRANCES = {"location_type_code": "2"}


def plan(params=PARAMS):
    q = optional.load_question()
    return optional.mapping_plan(q, optional.MAPPING, optional.PREFIXES, params)


def test_q03_source_oracle_station_rows_and_source_codes():
    q = optional.load_question()
    source, evidence = optional.source_oracle(q, optional.SOURCE, PARAMS)
    assert len(source) == 46
    assert evidence["independent_of_candidate_mapping_and_rdf"]
    assert evidence["null_accessibility_rows"] == 0
    assert {row[1] for row in source} == {"0", "2"}
    assert sum(row[1] == "0" for row in source) == 32
    assert sum(row[1] == "2" for row in source) == 14


def test_q03_entrance_scenario_source_semantics_are_provisional():
    q = optional.load_question()
    source, _ = optional.source_oracle(q, optional.SOURCE, ENTRANCES)
    assert len(source) == 4
    assert {row[1] for row in source} == {"0"}


def test_q03_plan_is_mapping_dependent_and_renders_optional():
    p = plan()
    assert p["role"]["source"] == "stops.csv"
    assert p["filter"]["source_column"] == "location_type"
    assert p["optional"]["source_column"] == "wheelchair_boarding"
    assert p["filter"]["code"] == (
        "http://transport.linkeddata.es/kos/location-type/station")
    assert p["optional"]["codebook"]["0"].endswith("no-information")
    tree = optional.query_ir(p)
    assert tree.optional_select == ["accessibility"]
    query = shared.render_query(tree)
    assert "OPTIONAL {" in query
    assert "SELECT DISTINCT ?location ?accessibility" in query
    assert "wheelchairAccessible" in query
    assert "locationType" in query


@pytest.mark.integration
def test_q03_optional_unbound_and_code_inverse_toy(tmp_path):
    p = plan()
    graph = Graph()
    cls = URIRef(p["role"]["class"])
    kind_pred = URIRef(p["filter"]["predicate"])
    value_pred = URIRef(p["optional"]["predicate"])
    stop_code = URIRef(p["filter"]["code"])
    wheelchair_code = URIRef(p["optional"]["codebook"]["2"])
    for key, has_access in [("found", True), ("absent", False)]:
        resource = URIRef(p["role"]["template"].replace("{stop_id}", key))
        graph.add((resource, RDF.type, cls))
        graph.add((resource, kind_pred, stop_code))
        if has_access:
            graph.add((resource, value_pred, wheelchair_code))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    lookup = {
        p["role"]["template"].replace("{stop_id}", key): (key,)
        for key in ("found", "absent")
    }
    value_lookup = {v: k for k, v in p["optional"]["codebook"].items()}
    result = execute_query_ir(
        rdf, optional.query_ir(p), {"location": lookup},
        value_lookups={"accessibility": value_lookup},
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert set(result["rows"]) == {
        (("found",), "2"), (("absent",), None),
    }


def test_q03_optional_missing_codebook_is_unsupported(tmp_path):
    with optional.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns, rows = reader.fieldnames, list(reader)
    for row in rows:
        if row["Data Reference"] == "stops.csv wheelchair_boarding":
            row["Function Name"] = ""
            row["Function Output"] = ""
    altered = tmp_path / "mapping.csv"
    with altered.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(optional.UnsupportedOptionalRows, match="enumIRI"):
        optional.mapping_plan(optional.load_question(), altered,
                              optional.PREFIXES, PARAMS)


def test_shared_optional_render_rejects_unbound_optional_projection():
    p = plan()
    query = optional.query_ir(p)
    query.optional_patterns = []
    with pytest.raises(shared.QueryPlanError, match="OPTIONAL"):
        shared.render_query(query)


@pytest.mark.integration
def test_unified_q03_parameter_validation(tmp_path):
    with pytest.raises(ValueError, match="accepts only"):
        cq_pipeline.run(
            cq_id="Q03", engine="provenance",
            annotations=optional.ANNOTATIONS,
            parameters={"not_a_filter": "1"},
            execution_backend="sparql", output=tmp_path,
        )


@pytest.mark.integration
@pytest.mark.parametrize("params,count", [
    (PARAMS, 46), (ENTRANCES, 4),
])
def test_q03_full_materialized_reference(params, count, tmp_path):
    report = optional.run(
        params=params, out_dir=tmp_path / params["location_type_code"],
        timeout=90,
    )
    assert report["status"] == "exact_match", report
    assert report["source_count"] == report["candidate_count"] == count
