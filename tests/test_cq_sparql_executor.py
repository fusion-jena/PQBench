"""Regression tests for shared QueryIR SPARQL execution and Q11 dispatch."""
from __future__ import annotations

from pathlib import Path
import subprocess

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from kgc_eval import cq_shared as ir
from kgc_eval import cq_sparql_executor as executor
from kgc_eval import cq_pipeline


EX = "http://example.org/"


@pytest.mark.integration
def test_shared_conditional_executor_and_source_identity_alignment(tmp_path):
    graph = Graph()
    for key, active in (("one", True), ("two", False)):
        subject = URIRef(EX + key)
        graph.add((subject, RDF.type, URIRef(EX + "Thing")))
        if active:
            graph.add((subject, URIRef(EX + "enabled"), Literal("yes")))
    rdf_file = tmp_path / "graph.ttl"
    graph.serialize(destination=rdf_file, format="turtle")
    plan = ir.QueryIR(
        select=["subject"], distinct=True,
        triples=[ir.Triple(ir.var("subject"), ir.rdf_type(),
                           ir.iri(EX + "Thing"))],
        condition=ir.Exists(ir.GraphPattern(triples=(
            ir.Triple(ir.var("subject"), ir.iri(EX + "enabled"),
                      ir.literal("yes")),))),
    )
    lookup = {EX + "one": ("source-one",), EX + "two": ("source-two",)}
    report = executor.execute_query_ir(
        rdf_file, plan, {"subject": lookup}, timeout_seconds=15)
    assert report["status"] == "ok", report
    assert report["rows"] == [(("source-one",),)]
    assert report["raw_count"] == 1

    # Successful SELECT with zero rows must be distinguishable from an error.
    plan.condition = ir.Exists(ir.GraphPattern(triples=(
        ir.Triple(ir.var("subject"), ir.iri(EX + "enabled"),
                  ir.literal("absent")),)))
    empty = executor.execute_query_ir(
        rdf_file, plan, {"subject": lookup}, timeout_seconds=15)
    assert empty["status"] == "ok" and empty["rows"] == []


@pytest.mark.integration
def test_shared_executor_reports_hard_timeout(monkeypatch, tmp_path):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("SPARQL worker", 1)
    monkeypatch.setattr(executor.subprocess, "run", timeout)
    plan = ir.QueryIR(
        select=["item"],
        triples=[ir.Triple(ir.var("item"), ir.rdf_type(),
                           ir.iri(EX + "Thing"))],
    )
    report = executor.execute_query_ir(
        tmp_path / "nonexistent.ttl", plan, {}, timeout_seconds=1)
    assert report["status"] == "timeout"
    assert "rows" not in report


@pytest.mark.integration
def test_shared_executor_reports_worker_error(monkeypatch, tmp_path):
    monkeypatch.setattr(executor.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(
                            args=a, returncode=1, stdout="", stderr="bad query"))
    plan = ir.QueryIR(
        select=["item"],
        triples=[ir.Triple(ir.var("item"), ir.rdf_type(),
                           ir.iri(EX + "Thing"))],
    )
    report = executor.execute_query_ir(
        tmp_path / "nonexistent.ttl", plan, {})
    assert report["status"] == "error"
    assert "bad query" in report["reason"]


@pytest.mark.integration
def test_unified_q11_dispatch_shared_sparql(monkeypatch, tmp_path):
    from kgc_eval import cq_q11_service as q11
    received = {}
    def fake_run(*args, **kwargs):
        received.update(kwargs)
        return {"status": "exact_match", "execution_backend": "fake"}
    monkeypatch.setattr(q11, "run", fake_run)
    result = cq_pipeline.run(
        cq_id="Q11", engine="provenance",
        annotations=tmp_path / "annotations.yaml",
        parameters={"query_date": "2017-12-08"},
        output=tmp_path / "result",
        execution_backend="sparql", sparql_timeout=35,
        check_indexed_parity=True)
    assert result["status"] == "exact_match"
    assert received["execution_backend"] == "sparql"
    assert received["sparql_timeout"] == 35
    assert received["check_indexed_parity"] is True


@pytest.mark.integration
def test_q11_rejects_bad_backend_before_loading_inputs(tmp_path):
    from kgc_eval import cq_q11_service as q11
    with pytest.raises(ValueError, match="execution backend"):
        q11.run(tmp_path / "none.yaml", tmp_path / "none.csv",
                tmp_path, tmp_path / "none.ttl", tmp_path / "none.ttl",
                tmp_path / "output", query_date="2017-12-08",
                execution_backend="unknown")


@pytest.mark.integration
@pytest.mark.parametrize("date,count", [
    ("2017-12-08", 16),
    ("2018-07-01", 0),
])
def test_q11_shared_sparql_real_graph_opt_in(date, count, tmp_path):
    result = cq_pipeline.run(
        cq_id="Q11", engine="provenance",
        annotations=Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"),
        parameters={"query_date": date},
        output=tmp_path / date, execution_backend="sparql",
        sparql_timeout=60, check_indexed_parity=True)
    assert result["status"] == "exact_match", result
    assert result["source_answer_count"] == result["candidate_answer_count"] == count
    assert result["indexed_regression"]["status"] == "exact_match"
