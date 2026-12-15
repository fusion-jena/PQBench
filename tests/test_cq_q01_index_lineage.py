"""Q01 compact dataset identity reconstruction from declared shape-index lineage.

Only mapping metadata plus the versioned source preparation manifest are
used for representation resolution. This does not introduce a hard-coded
SPARQL query or infer arbitrary missing RDF resources.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared

CASE = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact"
ANNOTATIONS = CASE / "gtfs_cq_annotations_v0_2.yaml"
MAPPING = CASE / "reference_mapping.csv"
PREPARATION = CASE / "source_preparation.json"
PREFIXES = CASE / "Ontologies/ontology_complete.ttl"


def _q01():
    data = yaml.safe_load(ANNOTATIONS.read_text(encoding="utf-8"))
    return next(q for q in data["questions"] if q["id"] == "Q01")


def _plan(rows=None, *, with_manifest=True):
    q = _q01()
    return provenance.resolve(
        q,
        rows if rows is not None else shared.mapping_rows(MAPPING),
        shared.rdf_prefixes(PREFIXES),
        provenance.load_lineage(PREPARATION if with_manifest else None),
        {},
        source_manifest=PREPARATION if with_manifest else None,
    )


def test_declared_distinct_index_maps_to_original_source_identity():
    lineage = provenance.load_lineage(PREPARATION)
    assert lineage["shape_index.csv"]["operation"] == "distinct_sorted"
    assert lineage["shape_index.csv"]["column"] == "shape_id"
    assert lineage["shape_index.csv"]["source"] == "shapes.csv"


def test_q01_provenance_reconstructs_shape_and_point_via_mapping():
    plan = _plan()
    assert plan["status"] == "supported_provenance_graph_fragment"
    assert len(plan["source_joins"]) == 0
    assert len(plan["edges"]) == 1
    assert plan["path_search"]["equally_minimal_valid_plans"] == 1
    assert plan["path_search"]["selected_mapping_lines"] == [23]
    assert plan["roles"]["shape"] != plan["roles"]["point"]
    shape = plan["nodes"][plan["roles"]["shape"]]
    point = plan["nodes"][plan["roles"]["point"]]
    assert shape["source"] == point["source"] == "shapes.csv"
    assert shape["template"] == "http://example.org/shape/{shape_id}"
    assert point["template"] == (
        "http://example.org/shape/{shape_id}_{shape_pt_sequence}"
    )
    assert plan["values"]["sequence"]["mapping_line"] == 21
    prepared = plan["values"]["sequence"]["prepared_source_value"]
    assert prepared["original_column"] == "shape_pt_sequence"
    assert prepared["prepared_column"] == "normalized_shape_pt_sequence"
    assert prepared["iri_column"] is None
    ir = provenance.build_query_ir(_q01(), plan)
    query = shared.render_query(ir)
    assert "gtfs:shapePoint" not in query  # renderer uses candidate IRIs
    assert "<http://vocab.gtfs.org/terms#shapePoint>" in query
    assert "<http://vocab.gtfs.org/terms#pointSequence>" in query
    assert ir.select == ["shape", "point", "latitude", "longitude", "sequence"]
    assert ir.order_by == [("shape", "asc"), ("sequence", "asc")]


def test_q01_fails_closed_without_index_provenance():
    with pytest.raises(provenance.MatchingFailure):
        _plan(with_manifest=False)


def test_q01_fails_closed_without_shape_point_relationship():
    rows = [
        row
        for row in shared.mapping_rows(MAPPING)
        if row["Data Reference"] != "shape_index.csv shape_id"
        or row["Ontology Property"] != "gtfs:shapePoint"
    ]
    with pytest.raises(provenance.MatchingFailure):
        _plan(rows)


def test_q01_fails_closed_without_prepared_sequence_mapping():
    rows = [
        row
        for row in shared.mapping_rows(MAPPING)
        if row["Data Reference"] != "shapes.csv normalized_shape_pt_sequence"
    ]
    with pytest.raises(provenance.MatchingFailure):
        _plan(rows)
