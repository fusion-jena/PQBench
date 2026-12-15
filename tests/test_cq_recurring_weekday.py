"""Q18 composed mapping provenance, source-only Sunday answers and negatives."""
from __future__ import annotations

import csv

import pytest

from kgc_eval import cq_recurring_weekday as sunday
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_pipeline


def test_q18_source_answers_stay_independent_of_mapping():
    q = sunday.question()
    gold, evidence = sunday.source_oracle(q, sunday.SOURCE)
    assert len(gold) == 1
    assert len(set(gold)) == 1
    assert evidence["independent_of_candidate_mapping_and_rdf"]
    assert evidence["source_interpretation"].startswith("recurring sunday=1")
    assert evidence["removed_unused_source_left_join"]["preserves_left_side_results"]
    adapted, _ = sunday.essential(q)
    assert len(adapted["source"]["joins"]) == 1
    assert set(adapted["source"]["tables"]) == {"t", "c"}


def test_q18_composed_witness_requires_two_real_mapping_edges():
    q = sunday.question()
    plan, ir, info = sunday.plan_query(
        q, sunday.MAPPING, sunday.PREFIXES, sunday.MANIFEST)
    assert plan["status"] == "supported_provenance_graph_fragment"
    assert len(plan["source_joins"]) == 1
    assert len(plan["candidate_witness_joins"]) == 2
    assert len(plan["composed_join_proofs"]) == 1
    proof = plan["composed_join_proofs"][0]
    assert proof["prepared_source"] == "services.csv"
    assert proof["required_mapping_lines"] == [59, 36]
    assert set(plan["path_search"]["selected_mapping_lines"]) >= {59, 36}
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    assert ir.select == ["route"] and ir.distinct
    assert info["rewritten_type_constraints"] >= 1
    sql = shared.render_query(ir)
    assert "SELECT DISTINCT ?route" in sql
    assert "http://transport.linkeddata.es/kos/day/available" in sql
    assert "GROUP BY" not in sql
    assert sql.count("FILTER(EXISTS") >= 1


def test_q18_no_implicit_composition_without_manifest():
    q = sunday.question()
    adapted, _ = sunday.essential(q)
    rows = shared.mapping_rows(sunday.MAPPING)
    registry = shared.rdf_prefixes(sunday.PREFIXES)
    with pytest.raises(provenance.MatchingFailure, match="source constraint"):
        provenance.resolve(
            adapted, rows, registry,
            provenance.load_lineage(sunday.MANIFEST), {},
            source_manifest=None,
            infer_filter_bindings=True,
            allow_composed_join_witnesses=True,
        )


def test_q18_missing_second_mapping_edge_is_not_guessed(tmp_path):
    q = sunday.question()
    rows = shared.mapping_rows(sunday.MAPPING)
    filtered = [
        row for row in rows if not (
            row["Join"].strip() and
            row["Data Reference"] == "services.csv service_id"
            and "calendar.csv" in row["Join"]
        )
    ]
    with sunday.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        columns = list(csv.DictReader(stream).fieldnames)
    mapping = tmp_path / "without_calendar_rule.csv"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows([
            {key: row.get(key, "") for key in columns}
            for row in filtered
        ])
    with pytest.raises(provenance.MatchingFailure):
        sunday.plan_query(q, mapping, sunday.PREFIXES, sunday.MANIFEST)


def test_q18_bad_sunday_filter_value_does_not_generate_iri(tmp_path):
    q = sunday.question()
    adapted, _ = sunday.essential(q)
    adapted["conditions"][0]["right"]["literal"] = 99
    with pytest.raises(provenance.MatchingFailure, match="enumIRI"):
        provenance.resolve(
            adapted, shared.mapping_rows(sunday.MAPPING),
            shared.rdf_prefixes(sunday.PREFIXES),
            provenance.load_lineage(sunday.MANIFEST), {},
            source_manifest=sunday.MANIFEST,
            infer_filter_bindings=True,
            allow_composed_join_witnesses=True,
        )


def test_q18_unified_rejects_non_sparql(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q18", engine="provenance",
            annotations=sunday.ANNOTATIONS, output=tmp_path)


@pytest.mark.integration
def test_q18_full_reference(tmp_path):
    report = sunday.run(out_dir=tmp_path, timeout=90)
    assert report["status"] == "exact_match", report
    assert report["source_count"] == report["candidate_count"] == 1
    assert report["missing_count"] == report["extra_count"] == 0


def test_q18_direct_calendar_join(tmp_path):
    rows = shared.mapping_rows(sunday.MAPPING)
    calendar = next(r for r in rows if r["Data Reference"] == "calendar.csv sunday")
    trip = next(r for r in rows if r["Data Reference"] == "trips.csv service_id")
    trip["Related Entity Class"] = calendar["Entity Class"]
    trip["Join"] = "trips.csv service_id = calendar.csv service_id"
    rows = [r for r in rows if not (r["Data Reference"] == "services.csv service_id")]
    for r in rows:
        if r["Data Reference"].startswith("calendar.csv "):
            r["Subject Generation"] = "https://example.org/calendar/{service_id}"
    with sunday.MAPPING.open(newline="", encoding="utf-8-sig") as stream:
        columns = list(csv.DictReader(stream).fieldnames)
    mapping = tmp_path / "direct.csv"
    with mapping.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows([{k: r.get(k, "") for k in columns} for r in rows])
    plan, ir, info = sunday.plan_query(sunday.question(), mapping, sunday.PREFIXES, sunday.MANIFEST)
    assert info["source_join_mode"] == "direct"
    assert not plan["composed_join_proofs"]
    assert ir.select == ["route"]
