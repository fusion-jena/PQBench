from pathlib import Path

from kgc_eval.evaluation.candidate_identity import project_alignment
import json
import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_projection_preserves_noninjective_evidence():
    a, b, c = ("trip", ("001",)), ("trip", ("002",)), ("trip", ("003",))
    candidate = {("urn:a", a), ("urn:b", a), ("urn:c", b), ("urn:c", c)}
    reference = {("urn:r1", a), ("urn:r2", b), ("urn:r3", c)}
    pairs, excluded = project_alignment(candidate, reference)
    assert not pairs
    assert len(excluded) == 3


def test_projection_excludes_uncertain_subject():
    key = ("trip", ("001",))
    assert project_alignment({("urn:c", key)}, {("urn:r", key)}, ["urn:c"])[0] == {}
    assert project_alignment({("urn:c", key)}, {("urn:r", key)})[0] == {"urn:c": "urn:r"}


@pytest.mark.integration
def test_real_compact_candidate_control(compact_control):
    out, report = compact_control
    assert report.modules["M1"].status == "computed"
    folder = out / "run/evaluation/E2/identity"
    result = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert result["source_entities"] == 1047
    assert result["observed_candidate_subjects"] == 38
    assert result["subjects_with_evidence"] == 33
    assert result["represented_source_entities_with_evidence"] == 32
    assert len(result["unresolved_subjects"]) == 5
    assert len(result["duplicate_source_entities"]) == 1
    assert result["duplicate_source_entities"][0]["source_id"][0] == "agency"
    assert result["projected_one_to_one_pairs"] == 31
    assert not result["complete_subject_evidence"]
    pairs = json.loads((folder / "alignment_projection.json").read_text())["pairs"]
    assert sum("/trip/" in k for k in pairs) == 18
    assert all(m.status == "blocked" for m in report.metrics
               if m.metric_id in {"SA2","SA3","SA4"} and m.variant == "default")
    aligned = [m for m in report.metrics if m.metric_id in {"SA2","SA3","SA4"}
               and m.variant.startswith("aligned_")]
    assert len(aligned) == 7
    assert all(m.status == "partial" and m.value is not None for m in aligned)
    scope = json.loads((out / "run/evaluation/E2/semantic_scope.json").read_text())
    assert scope["pairs"] == 31
    assert scope["reference"]["full_assertions"] == 8483
    assert scope["candidate"]["full_uri_subjects"] == 38
    assert scope["candidate"]["retained_assertions"] == 62
    assert scope["reference"]["assertion_coverage"] < 1
    sa2 = json.loads((out / "run/evaluation/E2/sa2_aligned.json").read_text())
    assert sa2["modes"]["raw"]["criteria"]["cinsttype"]["TP"] == 13
    assert sa2["modes"]["raw"]["criteria"]["cinsttype"]["predicted_assertions"] == 31
    full = [m for m in report.metrics if m.metric_id in {"SA2","SA3","SA4"}
            and m.variant.startswith("evidence_full_")]
    assert len(full) == 7
    assert all(m.status == "partial" and m.value is not None for m in full)
    full_scope = json.loads((folder.parent / "semantic_full_scope.json").read_text())
    assert full_scope["candidate"]["assertions"] == 76
    assert full_scope["reference"]["assertions"] == 8483
    assert full_scope["subject_pairs"] == 31
    assert full_scope["unresolved_candidate_subjects"] == 5
    full_sa2 = json.loads((folder.parent / "sa2_evidence_full.json").read_text())
    assert full_sa2["modes"]["raw"]["micro"]["TP"] == 44
    assert full_sa2["modes"]["raw"]["micro"]["FP"] == 32
    assert full_sa2["modes"]["raw"]["micro"]["FN"] == 8439
    assert full_sa2["modes"]["raw"]["micro"]["f1"] == pytest.approx(88 / 8559)
    task = json.loads((out / "task/task.json").read_text())
    assert "identity_roles.json" not in json.dumps(task)
