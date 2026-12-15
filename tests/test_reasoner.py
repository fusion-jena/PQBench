from pathlib import Path
import subprocess

import pytest

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

from kgc_eval.reasoner import prepare_reasoning_input, run_robot_reasoner


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_prepare_reasoning_input_strips_imports(tmp_path: Path):
    ontology = _write(
        tmp_path / "ontology.ttl",
        """
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        @prefix ex: <http://example.org/> .
        ex:ontology a owl:Ontology ;
            owl:imports <http://example.org/remote> .
        ex:Thing a owl:Class .
        """,
    )
    data = _write(
        tmp_path / "data.ttl",
        """
        @prefix ex: <http://example.org/> .
        ex:item a ex:Thing .
        """,
    )

    output = tmp_path / "closed.owl"
    metadata = prepare_reasoning_input([ontology], output, data_graph=data)

    graph = Graph()
    graph.parse(output, format="xml")

    assert list(graph.triples((None, OWL.imports, None))) == []
    assert (
        URIRef("http://example.org/item"),
        RDF.type,
        URIRef("http://example.org/Thing"),
    ) in graph
    assert metadata["stripped_imports"] == ["http://example.org/remote"]


def test_reasoner_reports_unavailable_robot_without_running(tmp_path: Path):
    ontology = _write(
        tmp_path / "ontology.ttl",
        """
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        <http://example.org/ontology> a owl:Ontology .
        """,
    )

    result = run_robot_reasoner(
        [ontology],
        work_dir=tmp_path / "work",
        robot=str(tmp_path / "missing-robot"),
    )

    assert result.status == "unavailable"
    assert result.command is None
    assert "Could not resolve ROBOT" in result.stderr


@pytest.mark.parametrize("selected", [None, "HermiT"])
def test_reasoner_selection_and_scope(tmp_path, monkeypatch, selected):
    ontology = _write(tmp_path / "ontology.ttl", "<http://example.org/C> a <http://www.w3.org/2002/07/owl#Class> .")
    monkeypatch.setattr("kgc_eval.reasoner._resolve_robot_command", lambda _: ["robot"])
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, "ROBOT test", "")
        Path(command[command.index("--output") + 1]).write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "test warning")

    monkeypatch.setattr("kgc_eval.reasoner.subprocess.run", run)
    options = {} if selected is None else {"reasoner": selected}
    result = run_robot_reasoner([ontology], work_dir=tmp_path / "work", **options)
    expected = selected or "ELK"
    assert result.status == "ok"
    assert result.reasoner == expected
    assert commands[-1][commands[-1].index("--reasoner") + 1] == expected
    assert result.to_dict()["stderr"] == "test warning"
    if expected == "ELK":
        assert "not a full OWL DL consistency verdict" in result.to_dict()["reasoning_scope"]
    else:
        assert "not a CS2 score" in result.to_dict()["reasoning_scope"]


def test_stale_output_cannot_make_a_new_run_successful(tmp_path, monkeypatch):
    ontology = _write(tmp_path / "o.ttl", "<http://example.org/C> a <http://www.w3.org/2002/07/owl#Class> .")
    work = tmp_path / "work"
    work.mkdir()
    (work / "reasoned_output.owl").write_text("stale", encoding="utf-8")
    monkeypatch.setattr("kgc_eval.reasoner._resolve_robot_command", lambda _: ["robot"])
    monkeypatch.setattr("kgc_eval.reasoner.subprocess.run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", ""))
    result = run_robot_reasoner([ontology], work_dir=work)
    assert result.status == "failed"
    assert result.reasoned_output is None


def test_timeout_preserves_captured_bytes(tmp_path, monkeypatch):
    ontology = _write(tmp_path / "o.ttl", "<http://example.org/C> a <http://www.w3.org/2002/07/owl#Class> .")
    monkeypatch.setattr("kgc_eval.reasoner._resolve_robot_command", lambda _: ["robot"])

    def run(command, **kwargs):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, "ROBOT version 1.9.10", "")
        raise subprocess.TimeoutExpired(command, 1, output=b"partial stdout", stderr=b"partial stderr")

    monkeypatch.setattr("kgc_eval.reasoner.subprocess.run", run)
    result = run_robot_reasoner([ontology], work_dir=tmp_path / "work")
    assert result.status == "timeout"
    assert result.stdout == "partial stdout"
    assert result.stderr == "partial stderr"
    assert result.to_dict()["logical_result"]["CS2"] is None


def test_consistency_only_run_does_not_require_serialized_output(tmp_path, monkeypatch):
    ontology = _write(tmp_path / "o.ttl", "<http://example.org/C> a <http://www.w3.org/2002/07/owl#Class> .")
    monkeypatch.setattr("kgc_eval.reasoner._resolve_robot_command", lambda _: ["robot"])
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0,
            "ROBOT version 1.9.10" if "--version" in command else "", "")
    monkeypatch.setattr("kgc_eval.reasoner.subprocess.run", run)
    result = run_robot_reasoner([ontology], work_dir=tmp_path / "work",
                                reasoner="HermiT", save_output=False)
    assert result.status == "ok"
    assert result.reasoned_output is None
    assert "--output" not in calls[-1]
    assert result.to_dict()["logical_result"]["observed_consistent"] is True


def test_local_imports_require_exact_declared_identity(tmp_path):
    a = _write(tmp_path / "a.ttl", """
      @prefix owl: <http://www.w3.org/2002/07/owl#> .
      <urn:a> a owl:Ontology ; owl:imports <urn:b:v1>, <urn:b:missing> .
    """)
    b = _write(tmp_path / "b.ttl", """
      @prefix owl: <http://www.w3.org/2002/07/owl#> .
      <urn:b> a owl:Ontology ; owl:versionIRI <urn:b:v1> .
    """)
    info = prepare_reasoning_input([a,b], tmp_path / "merged.owl")
    assert info["stripped_imports"] == ["urn:b:missing", "urn:b:v1"]
    assert info["unresolved_imports"] == ["urn:b:missing"]


def test_pinned_local_import_alias(tmp_path):
    import hashlib
    import json
    from kgc_eval.blinkg_adapter.validation import MappingValidationError
    a = _write(tmp_path / "a.ttl", '<urn:a> a <http://www.w3.org/2002/07/owl#Ontology> ; <http://www.w3.org/2002/07/owl#imports> <urn:b/> .')
    b = _write(tmp_path / "b.ttl", '<urn:b> a <http://www.w3.org/2002/07/owl#Ontology> .')
    raw = b.read_bytes()
    blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    registry = _write(tmp_path / "registry.json", json.dumps({"schema_version":"1.0","aliases":[{"import_iri":"urn:b/","git_blob_sha1":blob}]}))
    info = prepare_reasoning_input([a,b], tmp_path/"closed.owl", import_registry=registry)
    assert not info["unresolved_imports"]
    assert info["resolved_import_aliases"]["urn:b/"]["git_blob_sha1"] == blob
    b.write_text(b.read_text() + "\n<urn:C> a <http://www.w3.org/2002/07/owl#Class> .", encoding="utf-8")
    with pytest.raises(MappingValidationError):
        prepare_reasoning_input([a,b], tmp_path/"closed.owl", import_registry=registry)
