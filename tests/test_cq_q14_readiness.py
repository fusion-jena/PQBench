from __future__ import annotations

import csv
from decimal import Decimal

import pytest
from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_prepared_identity as identity
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_q14_readiness as q14


def test_q14_source_order_preserves_original_blanks():
    question = multihop.get_annotation(q14.ANNOTATIONS, "Q14")
    ordered, evidence = q14.ordered_source_answers(question, q14.SOURCE, q14.MANIFEST)
    assert evidence["source_answer_count"] == 407
    assert evidence["missing_original_sequence_values"] == 18
    assert evidence["justified_missing_initial_sequences"] == 18
    assert len(ordered) == len(set(ordered))
    assert evidence["ties_unordered"] is True
    keys = [
        q14.numeric_sequence_key(row, question["answer"]["select"]) for row in ordered
    ]
    assert keys == sorted(keys)
    sequence = question["answer"]["select"].index("sequence")
    assert sum(row[sequence] == "" for row in ordered) == 18


def test_q14_numeric_sequence_not_lexical():
    select = ["trip", "sequence"]
    raw = [
        (("journey",), Decimal("10")),
        (("journey",), Decimal("2")),
        (("journey",), ""),
    ]
    expected = sorted(raw, key=lambda row: q14.source_order_key(row, select))
    assert [row[1] for row in expected] == ["", Decimal("2"), Decimal("10")]


def test_q14_candidate_sequence_witness_is_mapping_derived(prepared_gtfs):
    question = multihop.get_annotation(q14.ANNOTATIONS, "Q14")
    proof, aligned = q14.candidate_sequence_proof(
        question,
        q14.MAPPING,
        q14.PREFIXES,
        q14.MANIFEST,
        q14.SOURCE,
        prepared_gtfs,
    )
    assert proof["status"] == "mapping_provenance_witnessed"
    assert proof["prepared_integer_column"] == "normalized_stop_sequence"
    assert proof["rdf_datatype"] == (
        "http://www.w3.org/2001/XMLSchema#nonNegativeInteger"
    )
    assert proof["source_identity_alignment"]["aligned_iri_count"] == 407
    assert len(aligned) == 407
    assert sum(row[1] == "" for row in aligned.values()) == 18
    assert proof["candidate_value_inverse_not_yet_executed"]


def test_q14_mapping_without_normalized_sequence_rejected(tmp_path, prepared_gtfs):
    with q14.MAPPING.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields, records = list(reader.fieldnames), list(reader)
    records = [
        row
        for row in records
        if row["Data Reference"] != "stop_times.csv normalized_stop_sequence"
    ]
    target = tmp_path / "missing_sequence.csv"
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    question = multihop.get_annotation(q14.ANNOTATIONS, "Q14")
    with pytest.raises((identity.PreparationIdentityError, provenance.MatchingFailure)):
        q14.candidate_sequence_proof(
            question, target, q14.PREFIXES, q14.MANIFEST, q14.SOURCE, prepared_gtfs
        )


def test_q14_report_not_mislabeled_complete(tmp_path, prepared_gtfs):
    result = q14.run(out_dir=tmp_path, prepared_root=prepared_gtfs)
    assert result["status"] == "ready_for_ordered_value_queryir"
    assert result["is_completed_cq"] is False
    assert result["source_answer_count"] == 407
    assert (tmp_path / "01_ordered_source_answers.json").is_file()
    assert (tmp_path / "02_prepared_stop_time_identity_lookup.json").is_file()
    assert (tmp_path / "03_readiness.json").is_file()
