from pathlib import Path

from kgc_eval.cq_source_matcher import match_file

CASE = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact"
ANNOTATIONS = CASE / "gtfs_cq_annotations_v0_2.yaml"
MAPPING = CASE / "MappingTable/gold.csv"


def test_q01_shape_point_mapping_evidence():
    report = match_file(ANNOTATIONS, MAPPING, "Q01")
    assert report["status"] == "provenance_evidence_only"
    assert report["values"]["latitude"]["status"] == "matching_rows_found"
    assert report["values"]["longitude"]["status"] == "matching_rows_found"
    assert any(
        "shape_pt_sequence" in item["template_variables"]
        for item in report["roles"]["point"]["candidate_subject_templates"]
    )
    assert report["source_joins"] == []


def test_q06_agency_field_and_route_key_evidence():
    report = match_file(ANNOTATIONS, MAPPING, "Q06")
    assert report["values"]["agency_id"]["status"] == "matching_rows_found"
    assert report["roles"]["route"]["key_field_mapping_evidence"]["route_id"]


def test_q07_multi_source_evidence_requires_join_resolution():
    report = match_file(ANNOTATIONS, MAPPING, "Q07")
    assert len(report["source_joins"]) == 2
    assert report["values"]["accessibility"]["status"] == "matching_rows_found"
    assert "limitations" in report


def test_q15_has_no_source_requirements_to_match():
    report = match_file(ANNOTATIONS, MAPPING, "Q15")
    assert report["roles"] == {}
    assert report["values"] == {}
