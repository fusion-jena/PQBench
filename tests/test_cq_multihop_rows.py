"""Q08 multi-hop generic provenance and preparation-aligned identity regressions."""
from __future__ import annotations

import csv

import pytest

from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_pipeline
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_prepared_identity as prepared


def _resolve(mapping=multihop.MAPPING, manifest=multihop.MANIFEST):
    question = multihop.get_annotation(multihop.ANNOTATIONS)
    rows = shared.mapping_rows(mapping)
    plan = provenance.resolve(
        question, rows, shared.rdf_prefixes(multihop.PREFIXES),
        provenance.load_lineage(manifest), {},
        source_manifest=manifest,
    )
    return question, plan


def test_q08_provenance_resolves_four_source_tables_and_prepared_identity():
    q, plan = _resolve()
    assert plan["status"] == "supported_provenance_graph_fragment"
    assert set(plan["roles"]) == {
        "route", "trip", "service", "stop", "stop_time",
    }
    assert set(plan["prepared_identity_roles"]) == {"stop_time"}
    assert len(plan["source_joins"]) == 3
    assert plan["path_search"]["required_witnesses"]
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    tree = provenance.build_query_ir(q, plan)
    assert tree.select == q["answer"]["select"]
    assert tree.distinct is False
    assert set(tree.select) == {
        "route", "trip", "service", "stop", "stop_time",
        "arrival_time", "departure_time",
    }
    assert "stop_sequence" not in tree.select
    query = shared.render_query(tree)
    assert "SELECT ?route ?trip ?service ?stop ?stop_time ?arrival_time ?departure_time" in query
    assert "SELECT DISTINCT" not in query
    assert query.count("<http://vocab.gtfs.org/terms#route>") >= 1
    assert query.count("<http://vocab.gtfs.org/terms#trip>") >= 1
    assert query.count("<http://vocab.gtfs.org/terms#stop>") >= 1


def test_q08_source_gold_and_identity_bridge_do_not_change_original_sequence(prepared_gtfs):
    q, plan = _resolve()
    req = provenance.requirements(q, {})
    gold, records, _ = provenance.source_oracle(q, req, multihop.SOURCE, {})
    assert len(gold) == 407
    assert len(set(gold)) == 407
    lookups, trace = multihop.role_lookups(
        q, plan, records, multihop.SOURCE, prepared_gtfs, multihop.MANIFEST,
    )
    assert len(lookups["stop_time"]) == 407
    assert trace["stop_time"]["source_rows_with_missing_original_sequence"] == 18
    assert any(identity[1] == "" for identity in lookups["stop_time"].values())
    assert any(iri.endswith("_0.0") and identity[1] == ""
               for iri, identity in lookups["stop_time"].items())
    for role in ("route", "trip", "service", "stop"):
        assert trace[role]["status"] == "direct_source_identity"
        assert lookups[role]


def test_q08_bag_comparison_detects_source_event_duplication(tmp_path):
    """A duplicate source row changes bag answers even if DISTINCT would hide it."""
    import shutil
    root = tmp_path / "original"
    root.mkdir()
    q = multihop.get_annotation()
    for table in q["source"]["tables"].values():
        source = multihop.SOURCE / table["file"]
        shutil.copyfile(source, root / table["file"])
    rows = multihop.SOURCE / "stop_times.csv"
    with rows.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        first = next(reader)
        columns = list(reader.fieldnames)
    with (root / "stop_times.csv").open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writerow(first)
    req = provenance.requirements(q, {})
    duplicated, _, _ = provenance.source_oracle(q, req, root, {})
    original, _, _ = provenance.source_oracle(q, req, multihop.SOURCE, {})
    assert len(duplicated) == len(original) + 1
    assert set(duplicated) == set(original)
    comparison = shared.compare_rows(
        duplicated, original, distinct=False)
    assert comparison["status"] == "mismatch"
    assert len(comparison["missing"]) == 1
    assert not comparison["extra"]
    assert shared.compare_rows(duplicated, original, distinct=True)["status"] == "exact_match"


def test_q08_fails_closed_when_manifest_is_missing():
    question = multihop.get_annotation()
    rows = shared.mapping_rows(multihop.MAPPING)
    prefixes = shared.rdf_prefixes(multihop.PREFIXES)
    with pytest.raises(provenance.MatchingFailure, match="source-grounded RDF identity"):
        provenance.resolve(
            question, rows, prefixes,
            provenance.load_lineage(multihop.MANIFEST), {},
            source_manifest=None,
        )


def test_q08_rejects_unproven_prepared_source_mutation(tmp_path, prepared_gtfs):
    q, plan = _resolve()
    _, records, _ = provenance.source_oracle(
        q, provenance.requirements(q, {}), multihop.SOURCE, {})
    prepared_root = tmp_path / "prepared"
    prepared_root.mkdir()
    source_file = prepared_gtfs / "stop_times.csv"
    with source_file.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = list(reader.fieldnames), list(reader)
    rows[0]["arrival_time"] = "44:44:44"
    with (prepared_root / "stop_times.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(prepared.PreparationIdentityError, match="exactly preserve"):
        multihop.role_lookups(
            q, plan, records, multihop.SOURCE, prepared_root, multihop.MANIFEST,
        )


@pytest.mark.integration
def test_q08_unified_rejects_non_sparql_and_parameters(tmp_path):
    with pytest.raises(ValueError, match="shared SPARQL"):
        cq_pipeline.run(
            cq_id="Q08", engine="provenance",
            annotations=multihop.ANNOTATIONS, output=tmp_path)
    with pytest.raises(ValueError, match="does not accept runtime parameters"):
        cq_pipeline.run(
            cq_id="Q08", engine="provenance",
            annotations=multihop.ANNOTATIONS, output=tmp_path,
            execution_backend="sparql", parameters={"route_id": "x"})


@pytest.mark.integration
def test_q08_reference_graph_end_to_end(tmp_path, prepared_gtfs):
    result = multihop.run(prepared_root=prepared_gtfs, out_dir=tmp_path, timeout=90)
    assert result["status"] == "exact_match", result
    assert result["source_count"] == 407
    assert result["candidate_count"] == 407
    assert result["missing_count"] == 0
    assert result["extra_count"] == 0
    assert result["comparison_policy"].endswith("multiset")
