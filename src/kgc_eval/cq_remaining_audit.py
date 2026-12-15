"""Reviewable audit of the GTFS CQs not yet validated on the reference KG.

Compute independent CSV answers for Q09, Q13, Q16, Q18; classify the
candidate mapping's source-join evidence without inventing missing RDF
edges. Q15 is graph-representation-dependent and excluded from this source
oracle. All source interpretations remain explicitly PROVISIONAL.

This audit does NOT mark questions with indirect two-hop mapping evidence
as implemented; Q16/Q18 still need QueryIR compilation and RDF execution.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared


ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
SOURCE = Path("datasets/gtfs_compact/InputData")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
MANIFEST = Path("datasets/gtfs_compact/source_preparation.json")
OUTPUT = Path("reports/cq_gtfs_remaining_audit")
SCENARIOS = {
    "Q09": {"latitude_threshold": "40.45"},
    "Q13": {},
    "Q16": {"month": "2017-08"},
    "Q18": {},
}


class RemainingCQAuditError(ValueError):
    pass


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise RemainingCQAuditError(reason)


def _read(root: Path, name: str) -> list[dict[str, str]]:
    path = Path(root) / name
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(bool(reader.fieldnames), "Missing source columns: " + name)
        return list(reader)


def _declared_query(q: dict, *, kind: str, selected: list[str],
                    operators: list[str], joins: int) -> None:
    require(q["answer"]["kind"] == kind and
            q["answer"]["select"] == selected,
            f"Annotation {q['id']} answer changed; revise source oracle")
    require([item["operator"] for item in q.get("conditions", [])] == operators,
            f"Annotation {q['id']} source filters changed")
    require(len(q["source"]["joins"]) == joins,
            f"Annotation {q['id']} source joins changed")


def _answers(q: dict, root: Path, parameters: dict) -> tuple[list[tuple], dict]:
    """Source truth only: no mappings, RDF, prepared files or ontology names."""
    cq = q["id"]
    rows = []
    if cq == "Q09":
        _declared_query(q, kind="rows", selected=["trip", "shape"],
                        operators=["gt"], joins=1)
        cond = q["conditions"][0]
        require(cond["left"] == "s.shape_pt_lat" and
                cond["right"] == {"parameter": "latitude_threshold"},
                "Unexpected Q09 numeric source condition")
        try:
            threshold = Decimal(str(parameters["latitude_threshold"]))
        except (InvalidOperation, KeyError) as exc:
            raise RemainingCQAuditError("Invalid Q09 numeric threshold") from exc
        require(threshold.is_finite(), "Nonfinite source threshold")
        eligible = set()
        for shape in _read(root, q["source"]["tables"]["s"]["file"]):
            try:
                latitude = Decimal(shape["shape_pt_lat"])
            except InvalidOperation as exc:
                raise RemainingCQAuditError("Invalid source latitude") from exc
            require(latitude.is_finite(), "Nonfinite source latitude")
            if latitude > threshold:
                eligible.add(shape["shape_id"])
        rows = sorted({
            ((trip["trip_id"],), (trip["shape_id"],))
            for trip in _read(root, q["source"]["tables"]["t"]["file"])
            if trip["shape_id"] in eligible and trip["shape_id"]
        }, key=repr)
    elif cq == "Q13":
        _declared_query(
            q, kind="rows", selected=["access", "station"],
            operators=(["eq", "eq"] if len(q["conditions"]) == 2 else ["eq"]),
            joins=1,
        )
        require(q["conditions"][0] == {
            "operator": "eq", "left": "access.location_type",
            "right": {"literal": 2}
        }, "Unexpected Q13 access filter")
        require(
            len(q["conditions"]) == 1
            or q["conditions"][1] == {
                "operator": "eq", "left": "parent.location_type",
                "right": {"literal": 1}
            },
            "Unexpected Q13 parent-station constraint",
        )
        require_parent_station = len(q["conditions"]) == 2
        source = q["source"]["tables"]["access"]["file"]
        require(source == q["source"]["tables"]["parent"]["file"],
                "Expected self-join source table")
        stops = _read(root, source)
        parents = {
            row["stop_id"]
            for row in stops
            if not require_parent_station or row["location_type"] == "1"
        }
        rows = sorted({
            ((row["stop_id"],), (row["parent_station"],))
            for row in stops
            if row["location_type"] == "2"
            and row["parent_station"] in parents
            and row["parent_station"]
        }, key=repr)
    elif cq == "Q16":
        _declared_query(q, kind="rows",
                        selected=["route", "service", "date", "change_type"],
                        operators=["eq"], joins=1)
        require([d["method"] for d in q["derivations"]] == ["date_in_month"],
                "Q16 requires declared date_in_month derivation")
        month = str(parameters["month"])
        require(len(month) == 7 and month[4] == "-",
                "Q16 month must be YYYY-MM")
        try:
            date.fromisoformat(month + "-01")
        except ValueError as exc:
            raise RemainingCQAuditError("Invalid source month") from exc
        calendar = _read(root, q["source"]["tables"]["e"]["file"])
        trips = _read(root, q["source"]["tables"]["t"]["file"])
        changes = {}
        for row in calendar:
            d = date.fromisoformat(row["date"])
            if d.isoformat().startswith(month):
                changes.setdefault(row["service_id"], []).append(row)
        rows = sorted({
            ((t["route_id"],), (t["service_id"],),
             shared.normalized_literal(c["date"]),
             shared.normalized_literal(c["exception_type"]))
            for t in trips for c in changes.get(t["service_id"], [])
        }, key=repr)
    elif cq == "Q18":
        _declared_query(q, kind="rows", selected=["route"],
                        operators=["eq"], joins=2)
        require(q["conditions"][0] == {
            "operator": "eq", "left": "c.sunday",
            "right": {"literal": 1}
        }, "Unexpected recurring-Sunday condition")
        require(q["source"]["joins"][0]["kind"] == "inner" and
                q["source"]["joins"][1]["kind"] == "left" and
                q["source"]["value_bindings"] == {},
                "Q18 ignores only an unused optional route-name source join")
        active = {
            row["service_id"]
            for row in _read(root, q["source"]["tables"]["c"]["file"])
            if row["sunday"] == "1"
        }
        rows = sorted({
            ((t["route_id"],),)
            for t in _read(root, q["source"]["tables"]["t"]["file"])
            if t["service_id"] in active
        }, key=repr)
    else:
        raise RemainingCQAuditError("No independent source oracle for " + cq)
    return rows, {
        "source_only": True,
        "row_count": len(rows),
        "source_files": sorted({t["file"] for t in q["source"]["tables"].values()}),
        "parameters": parameters,
        "answer_semantics": (
            "distinct source identities/values under the current annotated interpretation"
        ),
    }


def _mapping_rows_by_reference(rows: list[dict], file: str, col: str) -> list[dict]:
    return [r for r in rows if shared.data_reference(r) == (file, col)]


def _direct_coverage(q: dict, mapping: list[dict], *, cq_id: str) -> dict:
    """Detect a required source join key for which no candidate mapping exists."""
    join = q["source"]["joins"][0]
    left_alias, left_col = join["left"].split(".", 1)
    left_file = q["source"]["tables"][left_alias]["file"]
    require(
        (cq_id == "Q09" and (left_file, left_col) == ("trips.csv", "shape_id"))
        or (cq_id == "Q13" and (left_file, left_col) ==
            ("stops.csv", "parent_station")),
        "Unexpected source join: cannot certify mapping coverage",
    )
    witnesses = _mapping_rows_by_reference(mapping, left_file, left_col)
    return {
        "status": (
            "source_join_column_not_represented_in_mapping"
            if not witnesses else "source_join_column_mapped_requires_deeper_check"
        ),
        "required_source_column": [left_file, left_col],
        "matching_mapping_lines": [r["_line"] for r in witnesses],
        "conclusion_scope": (
            "No mapping-level evidence for this required source column; "
            "not a proof of logical non-entailment under external assumptions."
        ),
        "generated_query": False,
    }


def _composed_service_join(q: dict, mapping: list[dict],
                           manifest: Path, target_alias: str) -> dict:
    """Require both source-key mapping joins via a declared service index.

    This is a narrowly evidenced 2-hop candidate path, NOT a synthetic
    direct edge between the original source tables.
    """
    join = q["source"]["joins"][0]
    left_alias, key = join["left"].split(".", 1)
    right_alias, target_key = join["right"].split(".", 1)
    source = q["source"]["tables"][left_alias]["file"]
    target = q["source"]["tables"][right_alias]["file"]
    require(right_alias == target_alias and key == target_key == "service_id"
            and source == "trips.csv",
            "Unexpected source join for derived Service path")
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    union = [
        op for op in data["operations"]
        if op.get("operation") == "union_distinct_sorted"
        and op.get("column") == key
        and target in {Path(file).name for file in op.get("inputs", [])}
    ]
    require(len(union) == 1,
            "No unique declared source-key union for Service path")
    via = Path(union[0]["output"]).name
    def evidence(a: str, b: str):
        exact = []
        for row in mapping:
            if not row["Join"].strip():
                continue
            try:
                conditions = provenance.join_conditions(row["Join"], {})
            except (ValueError, provenance.MatchingFailure):
                continue
            if len(conditions) != 1:
                continue
            c = conditions[0]
            if provenance.source_pair(
                c["child_source"], c["child"],
                c["parent_source"], c["parent"]
            ) == provenance.source_pair(a, key, b, key):
                exact.append(row)
        return exact
    first = evidence(source, via)
    second = evidence(via, target)
    require(len(first) == len(second) == 1,
            "Two-hop service path has ambiguous or missing mapped source joins")
    return {
        "status": "composed_source_key_candidate_path_present",
        "source_join": [source, key, target, target_key],
        "via_declared_prepared_source": via,
        "source_preparation_operation": union[0]["operation"],
        "mapping_lines": [first[0]["_line"], second[0]["_line"]],
        "predicates": [first[0]["Ontology Property"], second[0]["Ontology Property"]],
        "requires_generic_compound_witness_planning": True,
        "generated_query": False,
    }


def run(*, annotations: Path = ANNOTATIONS, source_root: Path = SOURCE,
        mapping: Path = MAPPING, manifest: Path = MANIFEST,
        out_dir: Path = OUTPUT) -> dict:
    doc = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))
    by_id = {q["id"]: q for q in doc["questions"]}
    current_mapping = shared.mapping_rows(mapping)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for cq_id in ("Q09", "Q13", "Q15", "Q16", "Q18"):
        q = by_id[cq_id]
        if cq_id == "Q15":
            records.append({
                "cq_id": cq_id,
                "classification": "representation_dependent",
                "source_answer_status": "not_source_groundable_as_stated",
                "annotation_status": q["status"],
                "review_open_questions": q["review"]["open_questions"],
            })
            continue
        parameters = SCENARIOS[cq_id]
        answer, evidence = _answers(q, source_root, parameters)
        filename = out_dir / f"{cq_id}_source_answers.json"
        filename.write_text(json.dumps({
            "cq_id": cq_id, "status": "provisional",
            "evidence": evidence,
            "rows": [
                [list(value) if isinstance(value, tuple) else str(value)
                 for value in row] for row in answer
            ],
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if cq_id in {"Q09", "Q13"}:
            candidate = _direct_coverage(q, current_mapping, cq_id=cq_id)
        else:
            candidate = _composed_service_join(
                q, current_mapping, manifest, "e" if cq_id == "Q16" else "c")
        records.append({
            "cq_id": cq_id,
            "classification": "source_groundable_provisional",
            "annotation_status": q["status"],
            "source_answer_count": len(answer),
            "source_answer_status": "generated_provisional",
            "source_parameters": parameters,
            "source_answer_file": filename.name,
            "candidate_mapping_evidence": candidate,
            "review_open_questions": q["review"]["open_questions"],
        })
    report = {
        "status": "provisional_remaining_gtfs_cq_audit",
        "implemented_and_validated_before_audit": 13,
        "not_automatically_added_to_implemented_count": True,
        "source_oracle_cq_count": 4,
        "representation_dependent": ["Q15"],
        "all_cqs_remain_unreviewed": True,
        "questions": records,
    }
    (out_dir / "remaining_cq_audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--annotations", type=Path, default=ANNOTATIONS)
    p.add_argument("--source-root", type=Path, default=SOURCE)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--manifest", type=Path, default=MANIFEST)
    p.add_argument("--out-dir", type=Path, default=OUTPUT)
    args = p.parse_args()
    report = run(annotations=args.annotations, source_root=args.source_root,
                 mapping=args.mapping, manifest=args.manifest,
                 out_dir=args.out_dir)
    print(json.dumps({
        "status": report["status"],
        "questions": [{
            "cq_id": q["cq_id"],
            "source_answer_count": q.get("source_answer_count"),
            "candidate_mapping_status": q.get(
                "candidate_mapping_evidence", {}).get("status"),
        } for q in report["questions"]],
        "output": str(args.out_dir / "remaining_cq_audit.json"),
    }, indent=2))


if __name__ == "__main__":
    main()
