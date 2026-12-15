"""Unit and integration tests for conservative pragmatic-quality scoring."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kgc_eval import cq_pq_scoring as pq


def fields(*names):
    return {name: "lexical" for name in names}


def test_exact_set_and_numeric_only_for_declared_fields():
    spec = {"select": ["route", "count"], "distinct": True}
    kinds = {"route": "identity", "count": "numeric"}
    gold = [[["0001"], 13], [["0002"], "0"]]
    candidate = [[["0001"], "13.0"], [["0002"], "0.00"]]
    r = pq.compute_answer(gold, candidate, spec, kinds, None)
    assert r["exact"] is True and r["f1"] == 1
    wrong_id = [[["1"], "13"], [["0002"], 0]]
    r = pq.compute_answer(gold, wrong_id, spec, kinds, None)
    assert r["exact"] is False and r["matched"] == 1
    with pytest.raises(pq.ScoreError, match="numeric"):
        pq.compute_answer(gold, [[["0001"], "NaN"]], spec, kinds, None)


def test_lexical_codes_preserve_leading_zeros_and_optional_null():
    spec = {"select": ["route_short_name", "accessibility"], "distinct": True}
    kinds = fields("route_short_name", "accessibility")
    gold = [["01", "0"], ["02", None]]
    same = pq.compute_answer(
        gold, [["01", "0"], ["02", None]], spec, kinds, None)
    assert same["exact"]
    different = pq.compute_answer(
        gold, [["1", "0"], ["02", None]], spec, kinds, None)
    assert not different["exact"]
    assert different["matched"] == 1


def test_multiset_multiplicity_matters():
    spec = {"select": ["value"], "distinct": False}
    kinds = fields("value")
    gold = [["A"], ["A"], ["B"]]
    r = pq.compute_answer(gold, [["A"], ["B"], ["B"]], spec, kinds, None)
    assert r["matched"] == 2
    assert r["missing_cardinality"] == 1
    assert r["extra_cardinality"] == 1
    assert r["precision"] == pytest.approx(2/3)
    assert r["recall"] == pytest.approx(2/3)
    assert not r["exact"]


def test_distinct_duplicate_collapses_for_metrics_but_violates_exact_output():
    spec = {"select": ["value"], "distinct": True}
    r = pq.compute_answer(
        [["A"]], [["A"], ["A"]], spec, fields("value"), None)
    assert r["f1"] == 1
    assert r["raw_duplicate_count"] == 1
    assert not r["distinct_contract_ok"]
    assert r["exact"] is False


def test_empty_answers_and_one_sided_empty():
    spec = {"select": ["value"], "distinct": False}
    both = pq.compute_answer([], [], spec, fields("value"), None)
    assert both["precision"] == both["recall"] == both["f1"] == 1
    assert both["exact"]
    for gold, candidate in [([], [["A"]]), ([["A"]], [])]:
        result = pq.compute_answer(
            gold, candidate, spec, fields("value"), None)
        assert result["precision"] == result["recall"] == 0
        assert result["f1"] == 0
        assert result["exact"] is False


def test_q14_global_order_ties_and_original_blanks():
    spec = {"select": ["id", "sequence"], "distinct": False}
    kinds = {"id": "identity", "sequence": "lexical"}
    policy = {"key": ["sequence"], "numeric_columns": ["sequence"],
              "blank_sequence_zero": True, "ties_unordered": True}
    gold = [[["A"], ""], [["B"], ""], [["C"], "1"]]
    tie_swap = [[["B"], ""], [["A"], ""], [["C"], "1"]]
    r = pq.compute_answer(gold, tie_swap, spec, kinds, policy)
    assert r["exact"] and r["ordering_ok"] and r["f1"] == 1
    wrong_order = [[["C"], "1"], [["A"], ""], [["B"], ""]]
    result = pq.compute_answer(gold, wrong_order, spec, kinds, policy)
    assert result["f1"] == 1
    assert not result["ordering_ok"] and not result["exact"]
    lost_blank = [[["A"], "0"], [["B"], ""], [["C"], "1"]]
    assert not pq.compute_answer(gold, lost_blank, spec, kinds, policy)["exact"]


def test_q01_lexical_identity_and_numeric_sequence_order():
    spec = {"select": ["shape", "sequence"], "distinct": False}
    kinds = {"shape": "identity", "sequence": "numeric"}
    policy = {"key": ["shape", "sequence"], "numeric_columns": ["sequence"]}
    gold = [[["001"], "1"], [["001"], "2"], [["002"], "1"]]
    assert pq.compute_answer(
        gold, [[["001"], 1], [["001"], 2], [["002"], 1]],
        spec, kinds, policy)["exact"]
    reversed_candidate = list(reversed(gold))
    r = pq.compute_answer(gold, reversed_candidate, spec, kinds, policy)
    assert r["f1"] == 1 and not r["exact"]


def test_scalar_13_not_13_result_rows():
    spec = {"select": ["route_count"], "kind": "scalar"}
    kinds = {"route_count": "numeric"}
    assert pq.compute_answer(
        [[13]], [["13.0"]], spec, kinds, None)["exact"]
    assert not pq.compute_answer(
        [[13]], [[1]], spec, kinds, None)["exact"]


def test_no_candidate_artifacts_are_unknown_not_zero(tmp_path):
    report = pq.score(candidate_dir=tmp_path, output=None)
    assert report["denominators"]["eligible"] == 17
    assert report["denominators"]["unresolved"] == 17
    assert report["denominators"]["evaluated"] == 0
    assert report["pq1_macro_correctness"] is None
    assert report["pq5_exact_satisfaction_evaluated"] is None
    assert report["pq5_exact_satisfaction_bounds_all_eligible"] == {
        "lower": 0, "upper": 1,
    }
    assert report["evaluator_error_analysis"]["by_reason_kind"] == {
        "no_candidate_result": 17
    }


def test_independent_missing_evidence_required(tmp_path):
    (tmp_path / "Q09.json").write_text(json.dumps({
        "id": "Q09", "status": "missing_adjudicated",
    }), encoding="utf-8")
    with pytest.raises(pq.ScoreError, match="adjudication"):
        pq.score(candidate_dir=tmp_path, output=None)


def test_unknown_diagnostics_are_not_incorrect_answers(tmp_path):
    (tmp_path / "Q09.json").write_text(json.dumps({
        "id": "Q09", "status": "unresolved",
        "reason_kind": "planner_unsupported",
        "stage": "query_planning",
        "details": "Alternate resource path not resolved",
    }), encoding="utf-8")
    report = pq.score(candidate_dir=tmp_path, output=None)
    assert report["denominators"]["unresolved"] == 17
    assert report["evaluator_error_analysis"]["by_reason_kind"] == {
        "no_candidate_result": 16, "planner_unsupported": 1,
    }
    assert report["questions"][8]["f1"] is None


def test_adjudicated_missing_is_zero_but_unknown_remains_unscored(tmp_path):
    (tmp_path / "Q09.json").write_text(json.dumps({
        "id": "Q09", "status": "missing_adjudicated",
        "evidence": {
            "reviewer": "third-party analyst",
            "method": "negative-control source-to-KG audit",
            "artifact": "reports/negative_control/Q09.md",
            "summary": "Link between Trip and Shape was deliberately omitted",
        },
    }), encoding="utf-8")
    result = pq.score(candidate_dir=tmp_path, output=None)
    assert result["denominators"]["evaluated"] == 1
    assert result["denominators"]["unresolved"] == 16
    assert result["pq3_macro_f1"] == 0
    assert result["coverage_diagnostics"][
        "upper_bound_not_adjudicated_missing_fraction"] == pytest.approx(16/17)
    assert result["pq4_micro"]["f1"] == 0


def test_reference_like_answer_input_can_score_one_q_without_overclaim(tmp_path):
    g = pq.read(Path("datasets/gtfs_compact/source_gold/Q06.json"))
    (tmp_path / "Q06.json").write_text(json.dumps({
        "id": "Q06", "status": "answered",
        "rows": [[13]],
    }), encoding="utf-8")
    report = pq.score(candidate_dir=tmp_path, output=None)
    assert report["denominators"]["evaluated"] == 1
    assert report["denominators"]["unresolved"] == 16
    assert report["pq1_macro_correctness"] == 1
    assert report["pq4_micro"]["f1"] == 1
    assert report["pq5_exact_satisfaction_evaluated"] == 1
    assert report["pq5_exact_satisfaction_bounds_all_eligible"]["lower"] == pytest.approx(1/17)
    assert report["pq5_exact_satisfaction_bounds_all_eligible"]["upper"] == 1
    assert g["rows"] == [[13]]


def test_wrong_field_type_is_rejected(tmp_path):
    contract = pq.read(pq.CONTRACT)
    contract["field_semantics"]["Q06"]["route_count"] = "identity"
    path = tmp_path / "wrong.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    (tmp_path / "Q06.json").write_text(json.dumps({
        "id": "Q06", "status": "answered", "rows": [[13]]
    }), encoding="utf-8")
    with pytest.raises(pq.ScoreError, match="identity"):
        pq.score(candidate_dir=tmp_path, contract_path=path, output=None)


def test_pipeline_attempted_failure_retains_gold_denominator():
    rows=[
        dict(id="A",status="answered",precision=1,recall=1,f1=1,exact=True,
             matched=4,candidate_cardinality=4,gold_cardinality=4),
        dict(id="B",status="failed",precision=0,recall=0,f1=0,exact=False,
             matched=0,candidate_cardinality=0,gold_cardinality=1),
    ]
    r=pq.aggregate_pipeline(rows)
    assert r["status"]=="computed"
    assert r["pq3_macro_f1"]==r["pq5_exact_satisfaction"]==.5
    assert r["pq4_micro"]["precision"]==1
    assert r["pq4_micro"]["recall"]==.8
    assert r["pq4_micro"]["gold_total"]==5
    assert r["denominators"]["failed"]==1


def test_pipeline_subset_not_full_score():
    r=pq.aggregate_pipeline([
        dict(id="A",status="answered",precision=1,recall=1,f1=1,exact=True,
             matched=1,candidate_cardinality=1,gold_cardinality=1),
        dict(id="B",status="not_attempted_or_missing_artifact",gold_cardinality=2)])
    assert r["status"]=="partial"
    assert r["pq3_macro_f1"]==1
    assert r["macro_bounds_all_eligible"]["f1"]=={"lower":.5,"upper":1}


def test_pipeline_unsupported_is_failed_not_kg_missing(tmp_path):
    (tmp_path/"Q09.json").write_text(json.dumps({
        "id":"Q09","status":"unresolved","reason_kind":"planner_unsupported",
        "stage":"query_planning","details":"missing witness"}),encoding="utf-8")
    r=pq.score(candidate_dir=tmp_path,output=None)
    assert r["pq3_macro_f1"] is None
    pipeline=r["pipeline_answer_sets"]
    assert pipeline["status"]=="partial"
    assert pipeline["denominators"]["failed"]==1
    assert pipeline["pq3_macro_f1"]==0
    assert pipeline["pq4_micro"]["gold_total"]==11
    assert r["denominators"]["adjudicated_missing"]==0


def test_pipeline_set_semantics_keep_rc1_duplicate_diagnostic(tmp_path):
    (tmp_path/"Q06.json").write_text(json.dumps({
        "id":"Q06","status":"answered","rows":[[13],[13]]}),encoding="utf-8")
    r=pq.score(candidate_dir=tmp_path,output=None)
    assert r["pipeline_answer_sets"]["pq5_exact_satisfaction"]==1
    assert r["pipeline_answer_sets"]["pq4_micro"]["candidate_total"]==1


@pytest.mark.parametrize("path,release,count,total", [
    ("datasets/gtfs_compact/cq_contract.json","gtfs-madrid-compact-rc1",17,1180),
    ("datasets/ppds_curated_v2/contract.json","ppds-curated-v2-privacy",10,228),
])
def test_characterization_available_without_candidate_answers(tmp_path,path,release,count,total):
    from kgc_eval.cq_dataset import load
    report=pq.score_dataset(load(Path(path)),tmp_path)
    desc=report["cq_characterization"]
    assert desc["release"]==release
    assert desc["eligible_count"]==count
    assert desc["total_canonical_answer_tuples"]==total
    assert report["pipeline_answer_sets"]["status"]=="blocked"
    assert report["denominators"]["evaluated"]==0
    assert len(desc["questions"])==count
