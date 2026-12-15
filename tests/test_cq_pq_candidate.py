"""Exercise fixed-instance candidate evaluation and lossless answer export."""
import json
from pathlib import Path
import subprocess

import pytest

from kgc_eval import cq_pq_candidate as adapter
from kgc_eval import cq_pq_scoring as pq
from kgc_eval.cq_dataset import Planner, load


ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
ROUTES = [
    "4__1___", "4__2___", "4__3___", "4__4___", "4__5___", "4__6___",
    "4__7___", "4__8___", "4__9___", "4__10___", "4__11___", "4__12___",
    "4__R___",
]


@pytest.mark.integration
@pytest.mark.parametrize(("route_count", "exact"), [(13, True), (12, False)])
def test_q06_alternate_schema_and_missing_edge(tmp_path, route_count, exact):
    mapping = tmp_path / "mapping.csv"
    mapping.write_text(
        "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
        "Subject Generation,Join,Datatype,Function Name,Function Output\n"
        "routes.csv route_id,alt:key,alt:Line,,urn:variant:line:{route_id},,xsd:string,,\n"
        "routes.csv agency_id,alt:operatorCode,alt:Line,,urn:variant:line:{route_id},,xsd:string,,\n",
        encoding="utf-8",
    )
    prefixes = tmp_path / "vocab.ttl"
    prefixes.write_text(
        "@prefix alt: <urn:variant:> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    graph = tmp_path / "candidate.ttl"
    graph.write_text("".join(
        f'<urn:variant:line:{key}> a <urn:variant:Line>; <urn:variant:key> "{key}"'
        + ('; <urn:variant:operatorCode> "CRTM"^^<http://www.w3.org/2001/XMLSchema#string>' if index < route_count else "")
        + " .\n"
        for index, key in enumerate(ROUTES)
    ), encoding="utf-8")
    folder = tmp_path / "Q06"
    folder.mkdir()
    kinds = {"route_count": "numeric"}
    spec = {"select": ["route_count"], "kind": "scalar", "distinct": True}
    gtfs = load(pq.CONTRACT)
    result = adapter.run_question(
        "Q06", {"agency_id": "CRTM"}, folder, spec, kinds,
        {"annotations": ANNOTATIONS.resolve(), "mapping": mapping, "graph": graph,
         "prefixes": prefixes, "source-root": gtfs.source_root}, 10, gtfs.planners["Q06"],
    )
    assert result["status"] == "answered", result
    assert result["rows"] == [[str(route_count)]]
    assert pq.compute_answer([[13]], result["rows"], spec, kinds, None)["exact"] is exact


def artifacts(folder, columns, answers):
    adapter.write(folder / "02b_query_ir.json", {"select": columns})
    (folder / adapter.ANSWER_FILE).write_text(json.dumps(answers), encoding="utf-8")


@pytest.mark.integration
def test_lexical_and_bag_export(tmp_path):
    fields = ["route_short_name", "route_type"]
    answer = {
        "normalized_row": ["1", "2"],
        "rdf_bindings": {
            "route_short_name": {"kind": "literal", "value": "01"},
            "route_type": {"kind": "iri", "value": "urn:code:02"},
        },
        "source_lexical_values": {"route_type": "02"},
    }
    artifacts(tmp_path, fields, [answer, answer])
    kinds = dict.fromkeys(fields, "lexical")
    spec = {"select": fields, "distinct": False}
    assert adapter.answer_rows(tmp_path, "Q17", spec, kinds, Planner("gtfs")) == [["01", "02"]] * 2


@pytest.mark.integration
def test_q16_reapplies_distinct_after_projecting_out_change(tmp_path):
    fields = ["route", "change_type"]
    answers = [{"normalized_row": [["1"], "02", [key]],
                "rdf_bindings": dict.fromkeys([*fields, "change"], {"kind": "iri"})}
               for key in ("first", "second")]
    artifacts(tmp_path, [*fields, "change"], answers)
    assert adapter.answer_rows(
        tmp_path, "Q16", {"select": fields, "distinct": True},
        {"route": "identity", "change_type": "lexical"}, Planner("gtfs", internal_projection=("change",)),
    ) == [[["1"], "02"]]


@pytest.mark.integration
def test_q14_verified_blank_and_invalid_sequence_are_distinct(tmp_path):
    fields = ["stop_time", "sequence"]
    evidence = ["__mismatched_prepared_value__", "1", None, "0", "urn:type"]
    answers = [
        {"normalized_row": [["T1", ""], ""],
         "rdf_bindings": {"stop_time": {"kind": "iri"}, "sequence": {"kind": "literal", "value": "0"}},
         "source_lexical_values": {"sequence": ""}},
        {"normalized_row": [["T2", ""], evidence],
         "rdf_bindings": dict.fromkeys(fields, {"kind": "literal", "value": "1"})},
    ]
    artifacts(tmp_path, fields, answers)
    spec = {"select": fields, "distinct": False}
    kinds = {"stop_time": "identity", "sequence": "lexical"}
    rows = adapter.answer_rows(tmp_path, "Q14", spec, kinds, Planner("gtfs"))
    metric = pq.compute_answer(
        [[["T1", ""], ""], [["T2", ""], ""]], rows, spec, kinds,
        {"key": ["sequence"], "numeric_columns": ["sequence"], "blank_sequence_zero": True},
    )
    assert metric["matched"] == 1
    assert metric["extra_cardinality"] == 1
    assert not metric["ordering_ok"]


@pytest.mark.integration
def test_unaligned_identity_remains_unresolved(tmp_path, monkeypatch):
    def worker(*args, **kwargs):
        adapter.write(tmp_path / adapter.RESULT_FILE, {"cq_id": "Q07", "status": "mismatch"})
        artifacts(tmp_path, ["stop"], [
            {"normalized_row": [["__unmatched_candidate_iri__", "urn:unknown"]],
             "rdf_bindings": {"stop": "urn:unknown"}},
        ])
        return subprocess.CompletedProcess([], 2)

    monkeypatch.setattr(adapter.subprocess, "run", worker)
    result = adapter.run_question(
        "Q07", {}, tmp_path, {"select": ["stop"], "distinct": True},
        {"stop": "identity"}, {}, 1, Planner("gtfs", "indexed"),
    )
    assert result["status"] == "unresolved"
    assert result["reason_kind"] == "identity_alignment_failed"


@pytest.mark.integration
def test_timeout_and_missing_planners_remain_unresolved(tmp_path, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("candidate", 1)

    monkeypatch.setattr(adapter.subprocess, "run", timeout)
    timed_out = adapter.run_question("Q06", {}, tmp_path, {}, {}, {}, 1, Planner("gtfs"))
    assert timed_out["reason_kind"] == "query_timeout"
    gap = adapter.run_question("Q13", {}, tmp_path, {}, {}, {}, 1, Planner("unsupported"))
    assert gap["reason_kind"] == "planner_unsupported"
    assert all(item["status"] == "unresolved" for item in (timed_out, gap))
