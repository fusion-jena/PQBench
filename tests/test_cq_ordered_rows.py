"""Q14 ordered multihop QueryIR and source-preparation value verification."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD

from kgc_eval import cq_ordered_rows as ordered
from kgc_eval import cq_q14_readiness as readiness
from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_pipeline
from kgc_eval.cq_sparql_executor import execute_query_ir


def prepared():
    q = multihop.get_annotation(cq_id="Q14")
    plan = provenance.resolve(
        q, shared.mapping_rows(ordered.MAPPING),
        shared.rdf_prefixes(ordered.PREFIXES),
        provenance.load_lineage(ordered.MANIFEST), {},
        source_manifest=ordered.MANIFEST,
    )
    return q, plan


def test_q14_prepared_numeric_value_has_declared_mapping_witness():
    q, plan = prepared()
    seq = plan["values"]["sequence"]
    assert seq["prepared_source_value"]["original_column"] == "stop_sequence"
    assert seq["prepared_source_value"]["prepared_column"] == "normalized_stop_sequence"
    assert seq["prepared_source_value"]["datatype"] == str(XSD.nonNegativeInteger)
    assert seq["property_iri"] == "http://vocab.gtfs.org/terms#stopSequence"
    assert set(plan["prepared_identity_roles"]) == {"stop_time"}
    ir = provenance.build_query_ir(q, plan)
    assert ir.distinct is False
    assert ir.order_by == [("sequence", "asc")]
    rewritten = shared.optimize_bound_type_constraints(ir)
    assert rewritten >= 4
    query = shared.render_query(ir)
    assert "ORDER BY ASC(?sequence)" in query
    assert "?sequence" in query
    assert "SELECT DISTINCT" not in query


def test_q14_original_blank_source_values_are_preserved_only_after_verification(prepared_gtfs):
    q, plan = prepared()
    checks = ordered.sequence_check(
        q, plan, ordered.SOURCE, prepared_gtfs, ordered.MANIFEST)
    spec = checks["sequence"]
    assert spec["subject_role"] == "stop_time"
    assert spec["rdf_datatype"] == str(XSD.nonNegativeInteger)
    assert len(spec["by_subject_iri"]) == 407
    blank = [
        row for row in spec["by_subject_iri"].values()
        if row["original"] == ""
    ]
    assert len(blank) == 18
    assert {row["prepared"] for row in blank} == {"0"}
    assert any(row["original"] == Decimal("10.0")
               for row in spec["by_subject_iri"].values())


def test_q14_rejects_numerically_invalid_prepared_row(tmp_path, prepared_gtfs):
    root = tmp_path / "prepared"
    root.mkdir()
    path = prepared_gtfs / "stop_times.csv"
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, records = list(reader.fieldnames), list(reader)
    selected = next(row for row in records if row["stop_sequence"] != "")
    selected["normalized_stop_sequence"] = "999"
    with (root / "stop_times.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    q, plan = prepared()
    with pytest.raises(ordered.prepared_identity.PreparationIdentityError,
                       match="changed a nonblank"):
        ordered.sequence_check(
            q, plan, ordered.SOURCE, root, ordered.MANIFEST)


@pytest.mark.integration
def test_candidate_rdf_wrong_sequence_is_mismatch_not_silently_repaired(tmp_path):
    graph = Graph()
    owner = URIRef("http://example.org/stop_time/one")
    number = URIRef("http://example.org/value")
    graph.add((owner, number, Literal(99, datatype=XSD.nonNegativeInteger)))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["stop_time", "sequence"],
        triples=[shared.Triple(shared.var("stop_time"),
                               shared.iri(str(number)),
                               shared.var("sequence"))],
    )
    result = execute_query_ir(
        rdf, ir, {"stop_time": {str(owner): ("trip1", "3.0")}},
        source_value_checks={
            "sequence": {
                "subject_role": "stop_time",
                "rdf_datatype": str(XSD.nonNegativeInteger),
                "by_subject_iri": {
                    str(owner): {"original": Decimal("3.0"), "prepared": "3"}
                },
            }
        },
        timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"][0][1][0] == "__mismatched_prepared_value__"
    assert shared.compare_rows(
        [(("trip1", "3.0"), Decimal("3.0"))],
        result["rows"], distinct=False)["status"] == "mismatch"


@pytest.mark.integration
def test_candidate_rdf_verified_sequence_recovers_original_blank(tmp_path):
    graph = Graph()
    owner = URIRef("http://example.org/stop_time/one")
    number = URIRef("http://example.org/value")
    graph.add((owner, number, Literal(0, datatype=XSD.nonNegativeInteger)))
    rdf = tmp_path / "toy.ttl"
    graph.serialize(destination=rdf, format="turtle")
    ir = shared.QueryIR(
        select=["stop_time", "sequence"],
        triples=[shared.Triple(shared.var("stop_time"),
                               shared.iri(str(number)),
                               shared.var("sequence"))],
    )
    result = execute_query_ir(
        rdf, ir, {"stop_time": {str(owner): ("trip1", "")}},
        source_value_checks={
            "sequence": {
                "subject_role": "stop_time",
                "rdf_datatype": str(XSD.nonNegativeInteger),
                "by_subject_iri": {
                    str(owner): {"original": "", "prepared": "0"}
                },
            }
        }, timeout_seconds=20,
    )
    assert result["status"] == "ok", result
    assert result["rows"] == [(("trip1", ""), "")]


def test_candidate_order_checks_are_not_replaced_by_sorting():
    q, _ = prepared()
    gold, _ = readiness.ordered_source_answers(
        q, ordered.SOURCE, ordered.MANIFEST)
    assert len(gold) == 407
    assert gold != gold[::-1]
    assert shared.compare_rows(gold, gold[::-1], distinct=False)["status"] == "exact_match"
    order_check = shared.compare_ordered_rows(
        gold, gold[::-1], distinct=False)
    assert order_check["status"] == "mismatch"
    assert order_check["ordered_rows_equal"] is False
    assert order_check["first_order_mismatch"] == 0


def test_q14_rejects_non_sparql_backend(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q14", engine="provenance",
            annotations=ordered.ANNOTATIONS, output=tmp_path)


@pytest.mark.integration
def test_q14_reference_end_to_end(tmp_path, prepared_gtfs):
    result = ordered.run(prepared_root=prepared_gtfs, out_dir=tmp_path, timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == result["candidate_count"] == 407
    assert result["missing_count"] == result["extra_count"] == 0
    assert result["ordered_rows_exact"] is True
