import yaml
from kgc_eval.cq_grouped_count import ANNOTATIONS


def test_reviewed_gtfs_source_annotations_are_datatype_independent():
    questions = yaml.safe_load(ANNOTATIONS.read_bytes())["questions"]
    assert sorted(q["id"] for q in questions) == [f"Q{i:02}" for i in range(1, 19)]
    for q in questions:
        assert q["status"] == (
            "not_source_groundable" if q["id"] == "Q15" else "reviewed"
        )
        for binding in q["source"]["value_bindings"].values():
            assert "datatype" not in binding
        for parameter in q["parameters"].values():
            assert "datatype" not in parameter
