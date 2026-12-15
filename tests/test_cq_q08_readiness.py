from __future__ import annotations

import csv

import pytest
from kgc_eval import cq_multihop_rows as readiness
from kgc_eval import cq_prepared_identity as identity


def test_q08_prepared_stop_time_iri_identity_alignment(prepared_gtfs):
    source = readiness.SOURCE / "stop_times.csv"
    prepared = prepared_gtfs / "stop_times.csv"
    template = "http://example.org/stoptimes/{trip_id}_{iri_stop_sequence}"
    lookup, evidence = identity.original_to_prepared_identity_lookup(
        source,
        prepared,
        template=template,
        identity_columns=["trip_id", "stop_sequence"],
        manifest=readiness.MANIFEST,
    )
    assert evidence["status"] == "aligned"
    assert evidence["original_rows"] == 407
    assert evidence["prepared_rows"] == 407
    assert evidence["aligned_iri_count"] == 407
    assert evidence["source_rows_with_missing_original_sequence"] == 18
    assert len(lookup) == 407
    assert any(value[1] == "" for value in lookup.values())
    assert any(
        iri.endswith("_0.0") and identity_tuple[1] == ""
        for iri, identity_tuple in lookup.items()
    )


def test_q08_identity_alignment_rejects_unproven_source_change(tmp_path, prepared_gtfs):
    source = readiness.SOURCE / "stop_times.csv"
    prepared = prepared_gtfs / "stop_times.csv"
    with prepared.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        columns, rows = list(reader.fieldnames), list(reader)
    # Alter one original source field, not merely a prepared derivative.
    rows[0]["stop_id"] = "deliberately-not-the-original-stop"
    changed = tmp_path / "stop_times.csv"
    with changed.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(
        identity.PreparationIdentityError, match="exactly preserve original"
    ):
        identity.original_to_prepared_identity_lookup(
            source,
            changed,
            template="http://example.org/stoptimes/{trip_id}_{iri_stop_sequence}",
            identity_columns=["trip_id", "stop_sequence"],
            manifest=readiness.MANIFEST,
        )


def test_q08_identity_alignment_rejects_colliding_prepared_iris(
    tmp_path, prepared_gtfs
):
    source = readiness.SOURCE / "stop_times.csv"
    prepared = prepared_gtfs / "stop_times.csv"
    with prepared.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        columns, rows = list(reader.fieldnames), list(reader)
    same_trip = [row for row in rows if row["trip_id"] == rows[0]["trip_id"]]
    assert len(same_trip) > 1
    sibling = next(row for row in same_trip if row is not rows[0])
    sibling["iri_stop_sequence"] = rows[0]["iri_stop_sequence"]
    changed = tmp_path / "stop_times.csv"
    with changed.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(identity.PreparationIdentityError, match="template collides"):
        identity.original_to_prepared_identity_lookup(
            source,
            changed,
            template="http://example.org/stoptimes/{trip_id}_{iri_stop_sequence}",
            identity_columns=["trip_id", "stop_sequence"],
            manifest=readiness.MANIFEST,
        )
