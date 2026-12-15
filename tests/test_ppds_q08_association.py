"""Evaluator-only association controls for the fixed PPDS reference.

Do not use these as candidate-facing queries or as M2 fallback logic.
"""
import csv
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Namespace, URIRef

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "datasets/ppds_curated_v2/InputData/awards.csv"
GRAPH = ROOT / "datasets/ppds_curated_v2/reference/materialized.ttl"
RES = "https://example.org/kgc/ppds/resource/"
EPO = Namespace("http://data.europa.eu/a4g/ontology#")
PPDS = Namespace("https://example.org/kgc/ppds/evidence/")


def resource(kind, *keys):
    return URIRef(RES + kind + "/" + "/".join(quote(k, safe="") for k in keys))


def association_pairs(rows):
    """Compare source row association to a shared-lot join before projection."""
    direct = set()
    by_lot = defaultdict(set)
    for row in rows:
        contract = (row["procedure_fk"], row["contract_id"])
        direct.add((row["award_key"], contract))
        by_lot[row["lot_key"]].add(contract)
    via_lot = {(row["award_key"], contract)
               for row in rows for contract in by_lot[row["lot_key"]]}
    return direct, via_lot


def test_frozen_reference_preserves_direct_award_contract_association():
    with SOURCE.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len({row["award_key"] for row in rows}) == 37
    assert len({row["lot_key"] for row in rows}) == 37
    expected, via_lot = association_pairs(rows)
    assert expected == via_lot
    graph = Graph().parse(GRAPH, format="turtle")
    direct = {(resource("award", key), resource("contract", *contract))
              for key, contract in expected}
    assert set(graph.subject_objects(PPDS.reportedContract)) == direct
    assert set(graph.subject_objects(EPO.concernsLot)) == {
        (resource("award", r["award_key"]), resource("lot", r["lot_key"]))
        for r in rows}
    assert set(graph.subject_objects(EPO.hasLotReference)) == {
        (resource("contract", r["procedure_fk"], r["contract_id"]),
         resource("lot", r["lot_key"])) for r in rows}
    actual_via_lot = {(award, contract)
                      for award, lot in graph.subject_objects(EPO.concernsLot)
                      for contract in graph.subjects(EPO.hasLotReference, lot)}
    assert actual_via_lot == direct


def test_shared_lot_is_not_a_general_award_contract_identity_witness():
    rows = [
        {"award_key": "A1", "lot_key": "L", "procedure_fk": "P",
         "contract_id": "C1", "award_date": "2020-12-10"},
        {"award_key": "A2", "lot_key": "L", "procedure_fk": "P",
         "contract_id": "C2", "award_date": "2021-01-10"},
    ]
    direct, via_lot = association_pairs(rows)
    eligible = {r["award_key"] for r in rows
                if "2020-12-01" <= r["award_date"] < "2021-01-01"}
    expected = {contract for award, contract in direct if award in eligible}
    indirect = {contract for award, contract in via_lot if award in eligible}
    assert expected == {("P", "C1")}
    assert indirect - expected == {("P", "C2")}
    assert len(via_lot - direct) == 2


def test_shared_lot_with_same_contract_is_not_necessarily_lossy():
    rows = [{"award_key": award, "lot_key": "L", "procedure_fk": "P",
             "contract_id": "C"} for award in ("A1", "A2")]
    direct, via_lot = association_pairs(rows)
    assert direct == via_lot
