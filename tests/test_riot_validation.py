"""SV2 bridge protocol, failure isolation and opt-in real RIOT controls."""
import base64
import os
import subprocess

import pytest

from kgc_eval.riot_validation import parse_protocol, validate_rdf


def protocol(severity=None, done="complete"):
    data = "KGC_SV2\tJAVA\t25.0.1\n"
    if severity:
        message = base64.b64encode("test issue".encode()).decode()
        data += f"KGC_SV2\tDIAG\t{severity}\t1\t47\t{message}\n"
    return data + f"KGC_SV2\tDONE\t{done}\n"


@pytest.fixture
def fake_environment(tmp_path, monkeypatch):
    home = tmp_path / "jena"
    (home / "lib").mkdir(parents=True)
    (home / "lib" / "jena-arq-test.jar").touch()
    graph = tmp_path / "graph.ttl"
    graph.touch()
    monkeypatch.setattr("kgc_eval.riot_validation.shutil.which", lambda name: "java")
    return graph, home


@pytest.mark.parametrize("severity,done,score", [
    (None, "complete", 1), ("warning", "complete", 0),
    ("error", "aborted", 0), ("fatal", "aborted", 0),
])
def test_callback_scoring(fake_environment, monkeypatch, severity, done, score):
    graph, home = fake_environment
    monkeypatch.setattr("kgc_eval.riot_validation.subprocess.run",
                        lambda *a, **kw: subprocess.CompletedProcess(
                            a[0], 0, protocol(severity, done), "unrelated log warning"))
    result = validate_rdf(graph, jena_home=home)
    assert result["status"] == "computed"
    assert result["SV2"] == score
    assert result["Nissue"] == int(severity is not None)
    assert result["parse_completed"] == (done == "complete")
    for key, expected in [("Nwarn", "warning"), ("Nerr", "error"), ("Nfatal", "fatal")]:
        assert result[key] == int(severity == expected)
    if severity:
        assert result["diagnostics"] == [
            {"severity": severity, "line": 1, "column": 47, "message": "test issue"}]


@pytest.mark.parametrize("stdout", [
    "", "KGC_SV2\tJAVA\t25\n", protocol(None, "aborted"),
    protocol("fatal", "complete"), protocol() + "KGC_SV2\tDONE\tcomplete\n",
])
def test_invalid_protocol(stdout):
    with pytest.raises(ValueError):
        parse_protocol(stdout)


def test_missing_graph(tmp_path):
    result = validate_rdf(tmp_path / "absent.ttl")
    assert result["status"] == "blocked"
    assert result["SV2"] is None


def test_missing_jena(tmp_path, monkeypatch):
    monkeypatch.delenv("JENA_HOME", raising=False)
    graph = tmp_path / "graph.ttl"
    graph.touch()
    result = validate_rdf(graph)
    assert result["status"] == "blocked"
    assert result["SV2"] is None


@pytest.mark.parametrize("returncode,stdout", [(1, protocol()), (0, "unexpected")])
def test_process_failure(fake_environment, monkeypatch, returncode, stdout):
    graph, home = fake_environment
    monkeypatch.setattr("kgc_eval.riot_validation.subprocess.run",
                        lambda *a, **kw: subprocess.CompletedProcess(a[0], returncode, stdout, ""))
    result = validate_rdf(graph, jena_home=home)
    assert result["status"] == "error"
    assert result["SV2"] is None
    assert result["Nissue"] is None


def test_timeout(fake_environment, monkeypatch):
    graph, home = fake_environment

    def expire(*a, **kw):
        raise subprocess.TimeoutExpired(a[0], 1, output=b"partial")

    monkeypatch.setattr("kgc_eval.riot_validation.subprocess.run", expire)
    result = validate_rdf(graph, jena_home=home, timeout=1)
    assert result["status"] == "error"
    assert result["SV2"] is None
    assert result["stdout"] == "partial"


@pytest.mark.external
@pytest.mark.skipif(not os.environ.get("JENA_HOME"), reason="Set JENA_HOME to run real RIOT controls")
@pytest.mark.parametrize("name,ttl,score", [
    ("valid", '<http://example.org/s> <http://example.org/p> "test" .', 1),
    ("empty", "", 1),
    ("malformed", "<http://example.org/s> <http://example.org/p> .", 0),
    ("literal", '<http://example.org/s> <http://example.org/p> "abc"^^<http://www.w3.org/2001/XMLSchema#integer> .', 0),
    ("iri", '<http://example.org/s> <http://example.org/p> <http://example.org/%ZZ> .', 0),
    ("warning", '<http://example.org/s> <http://example.org/p> "abc"^^<http://www.w3.org/2001/XMLSchema#integer> .', 0),
    ("logical", "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<http://example.org/s> a owl:Nothing .", 1),
])
def test_real_riot(tmp_path, name, ttl, score):
    graph = tmp_path / (name + ".ttl")
    graph.write_text(ttl, encoding="utf-8")
    result = validate_rdf(graph)
    assert result["status"] == "computed", result
    assert result["SV2"] == score, result
    if name == "warning":
        assert result["Nwarn"] > 0, result
        assert result["Nerr"] == result["Nfatal"] == 0, result
