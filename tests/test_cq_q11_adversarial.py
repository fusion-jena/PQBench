import csv
import json

from kgc_eval import cq_q11_service as q11
from kgc_eval.cq_grouped_count import ANNOTATIONS, MAPPING, PREFIXES


def test_swapped_bijective_exception_codes_remain_reversible(tmp_path):
    with MAPPING.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers, rows = reader.fieldnames, list(reader)
    row = next(
        item
        for item in rows
        if item["Data Reference"] == "calendar_dates.csv exception_type"
    )
    codes = json.loads(row["Function Output"])
    row["Function Output"] = json.dumps({"1": codes["2"], "2": codes["1"]})
    mapping = tmp_path / "swapped.csv"
    with mapping.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    plan = q11.build_provenance_plan(
        q11.annotation(ANNOTATIONS),
        mapping,
        PREFIXES,
        requested=q11.iso_date("2017-12-08"),
    )
    assert plan["codebooks"]["exception_type"] == {"1": codes["2"], "2": codes["1"]}
