"""Check production CS2 invocation options, without Java or ontology I/O."""
from types import SimpleNamespace
from unittest.mock import Mock

from kgc_eval import benchmark_quality as quality


def test_all_graph_reasoning_runs_disable_output(tmp_path, monkeypatch):
    # Stub diagnostics unrelated to the reasoning invocation. Their own
    # regression tests cover data and profile semantics.
    monkeypatch.setattr(quality, "validate_rdf", Mock(return_value={"status": "computed", "SV2": 1}))
    monkeypatch.setattr(quality, "write_sv2_report", Mock())
    monkeypatch.setattr(quality, "ontology_context", Mock())
    monkeypatch.setattr(quality, "cn1", Mock())
    monkeypatch.setattr(quality, "build_ontology_closure", Mock())
    monkeypatch.setattr(quality, "assertion_consistency_report", Mock())
    monkeypatch.setattr(quality, "summarize_assertions", Mock(return_value={}))
    run = Mock()
    monkeypatch.setattr(quality, "run_robot_reasoner", run)
    monkeypatch.setattr(quality, "write_reasoner_run", Mock())
    monkeypatch.setattr(quality, "validate_profile", Mock())
    monkeypatch.setattr(quality, "covered_reasoning", Mock(return_value={
        "CS2": 1, "observed_consistent": True, "execution_status": "completed"}))
    candidate = tmp_path / "candidate.ttl"
    reference = tmp_path / "reference.ttl"
    candidate.write_text("", encoding="utf-8")
    reference.write_text("", encoding="utf-8")
    report = SimpleNamespace(scenario="target", metrics=[], modules={})
    quality.graph_quality(report=report, out=tmp_path, ontologies=[],
        graph_path=candidate, reference=SimpleNamespace(graph=str(reference), status="reviewed"),
        robot="robot", reasoner="HermiT", timeout=10,
        reference_graph_path=reference)
    assert run.call_count == 3
    assert [c.kwargs.get("data_graph") for c in run.call_args_list] == [None,candidate,reference]
    assert all(c.kwargs["save_output"] is False for c in run.call_args_list)
    assert any(m.metric_id == "CS2" and m.variant == "default" and m.value == 1
               for m in report.metrics)
