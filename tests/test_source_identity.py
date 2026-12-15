"""Source identity and reference audit controls on the compact GTFS fixture."""
from pathlib import Path

import pytest

from kgc_eval.benchmark_contracts import ContractError, load_manifest
from kgc_eval.evaluation.source_identity import (
    CASE, IdentitySpec, audit_compact_reference, inventory, correspondence_summary,
    subject_iri,
)

ROOT = Path(__file__).resolve().parents[1]


def test_compact_source_inventory():
    spec = load_manifest(ROOT / CASE / "identity_roles.json", IdentitySpec)
    keys = inventory(spec, ROOT / CASE / "InputData")
    assert len(keys) == 1047
    assert sum(k[0] == "shape" for k in keys) == 15
    assert sum(k[0] == "shape_point" for k in keys) == 74
    assert sum(k[0] == "stop_time" and k[1][1] == "" for k in keys) == 18
    assert sum(k[0] == "service" for k in keys) == 5
    assert sum(k[0] == "calendar_rule" for k in keys) == 5


@pytest.mark.integration
def test_reference_correspondence(tmp_path):
    report = audit_compact_reference(ROOT, tmp_path / "audit")
    assert report["source_entities"] == 1047
    assert report["reference_subjects"] == 1046
    assert report["represented_source_entities"] == 1046
    assert report["correspondence_pairs"] == 1046
    assert len(report["unrepresented_source_entities"]) == 1
    assert report["unrepresented_source_entities"][0][0] == "feed"
    assert not report["duplicate_source_entities"]
    assert not report["colliding_subjects"]


def test_many_to_many_not_silently_collapsed():
    a, b = ("trip", ("001",)), ("trip", ("1",))
    keys = {a, b}
    edges = {("urn:x", a), ("urn:y", a), ("urn:y", b)}
    result = correspondence_summary(keys, edges)
    assert result["correspondence_pairs"] == 3
    assert result["duplicate_source_entities"] == [{"source_id": a, "iris": ["urn:x", "urn:y"]}]
    assert result["colliding_subjects"] == [{"iri": "urn:y", "source_ids": [a, b]}]


def test_subject_template_uses_lexical_keys_and_rml_encoding():
    subject = {"term_type": "iri", "template": "https://example.org/{id}/{time}"}
    assert subject_iri(subject, {"id": "001", "time": "00:01:00"}) == (
        "https://example.org/001/00%3A01%3A00")
    with pytest.raises(ContractError, match="Missing"):
        subject_iri(subject, {"id": "", "time": "00:01:00"})
