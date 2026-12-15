import csv

from kgc_eval import cq_q11_service as q11
from kgc_eval.cq_grouped_count import ANNOTATIONS, MAPPING, PREFIXES


def test_required_weekday_subset_is_date_specific(tmp_path):
    filename = tmp_path / "friday.csv"
    with MAPPING.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    with filename.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(
            [
                row
                for row in rows
                if row["Data Reference"]
                not in (
                    "calendar.csv monday",
                    "calendar.csv tuesday",
                    "calendar.csv wednesday",
                    "calendar.csv thursday",
                    "calendar.csv saturday",
                    "calendar.csv sunday",
                )
            ]
        )
    plan = q11.build_provenance_plan(
        q11.annotation(ANNOTATIONS),
        filename,
        PREFIXES,
        requested=q11.iso_date("2017-12-08"),
    )
    assert set(plan["codebooks"]) == {"friday", "exception_type"}
