"""Q16 dated calendar exceptions: source month oracle and composed RDF provenance."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest

from kgc_eval import cq_month_exceptions as month
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_frequency_windows as frequency
from kgc_eval import cq_pipeline


def test_q16_independent_source_oracle_and_month_bounds():
    q = month.question()
    answers, evidence = month.source_oracle(q, month.SOURCE, "2017-08")
    assert len(answers) == 17
    assert len(answers) == len(set(answers))
    assert evidence["source_gold_uses_candidate_mapping"] is False
    assert evidence["source_month_bounds"] == {
        "inclusive_start": "2017-08-01",
        "exclusive_end": "2017-09-01",
    }
    assert {row[3] for row in answers} == {Decimal(1), Decimal(2)}
    assert all(str(row[2]).startswith("2017-08-") for row in answers)


@pytest.mark.parametrize("value,expected", [
    ("2017-08", ("2017-08-01", "2017-09-01")),
    ("2017-12", ("2017-12-01", "2018-01-01")),
    ("2024-02", ("2024-02-01", "2024-03-01")),
])
def test_month_bounds_are_half_open_and_cross_years(value, expected):
    assert month.month_bounds(value) == expected


@pytest.mark.parametrize("invalid", ["2017-13", "2017-8", "2017-00", "NaN", "0000-01"])
def test_invalid_month_is_rejected(invalid):
    with pytest.raises(month.UnsupportedMonthExceptions):
        month.month_bounds(invalid)


def test_q16_plan_preserves_source_join_and_validates_mapped_date():
    q = month.question()
    adapted, plan, ir, info = month.build_plan(
        q, month.MAPPING, month.PREFIXES, month.MANIFEST, "2017-08")
    assert adapted["answer"]["select"] == [
        "route", "service", "date", "change_type", "change"]
    assert len(plan["source_joins"]) == 1
    assert len(plan["candidate_witness_joins"]) == 2
    assert len(plan["composed_join_proofs"]) == 1
    assert plan["composed_join_proofs"][0]["required_mapping_lines"] == [59, 72]
    assert plan["values"]["date"]["property_iri"] == "http://vocab.gtfs.org/terms#date"
    assert plan["values"]["change_type"]["function"] == "kgc:enumIRI"
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    assert len(ir.comparisons) == 2
    assert ir.distinct is True
    assert len(ir.select) == 5
    assert info["rewritten_bound_type_constraints"] >= 1
    sparql = shared.render_query(ir)
    assert '"2017-08-01"^^<http://www.w3.org/2001/XMLSchema#date>' in sparql
    assert '"2017-09-01"^^<http://www.w3.org/2001/XMLSchema#date>' in sparql
    assert "FILTER(" in sparql and "SELECT DISTINCT" in sparql


def test_q16_exception_codes_are_verified_by_change_identity():
    q = month.question()
    adapted, plan, _, _ = month.build_plan(
        q, month.MAPPING, month.PREFIXES, month.MANIFEST, "2017-08")
    req = provenance.requirements(adapted, {})
    _, records, _ = provenance.source_oracle(adapted, req, month.SOURCE, {})
    checks, evidence = frequency.source_value_checks(adapted, plan, records)
    assert set(checks) == {"change_type"}
    assert checks["change_type"]["comparison"] == "iri"
    assert checks["change_type"]["subject_role"] == "change"
    assert evidence["change_type"]["function"] == "kgc:enumIRI"
    assert len(checks["change_type"]["by_subject_iri"]) >= 1


def test_q16_refuses_missing_calendar_exception_relation(tmp_path):
    q = month.question()
    with month.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns, rows = list(reader.fieldnames), list(reader)
    rows = [row for row in rows if not (
        row["Join"].strip() and
        row["Data Reference"] == "services.csv service_id" and
        "calendar_dates.csv" in row["Join"]
    )]
    candidate = tmp_path / "missing.csv"
    with candidate.open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(provenance.MatchingFailure):
        month.build_plan(q, candidate, month.PREFIXES, month.MANIFEST, "2017-08")


def test_q16_bad_mapping_enum_fails_closed(tmp_path):
    q = month.question()
    with month.MAPPING.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns, rows = list(reader.fieldnames), list(reader)
    target = next(row for row in rows if
                  row["Data Reference"] == "calendar_dates.csv exception_type")
    target["Function Output"] = "{}"
    candidate = tmp_path / "bad.csv"
    with candidate.open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(provenance.MatchingFailure):
        month.build_plan(q, candidate, month.PREFIXES, month.MANIFEST, "2017-08")


def test_q16_unified_rejects_non_sparql(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q16", engine="provenance",
            annotations=month.ANNOTATIONS, output=tmp_path)


@pytest.mark.integration
def test_q16_reference_integration(tmp_path):
    report = month.run(out_dir=tmp_path, timeout=90)
    assert report["status"] == "exact_match", report
    assert report["source_count"] == report["candidate_count"] == 17
    assert report["missing_count"] == report["extra_count"] == 0
