"""Coverage gate controls; optional actual ROBOT/HermiT verification."""
from dataclasses import replace
import os
import subprocess

import pytest

from kgc_eval.evaluation.owl_profile import PASS, FAIL, parse_profile, validate_profile, covered_reasoning
from kgc_eval.reasoner import ReasonerRun, run_robot_reasoner


def record(**kwargs):
    return replace(ReasonerRun("ok", "HermiT", ["robot"], "ROBOT version 1.9.10", [],
        0, 1.0, "input.owl", "output.owl", [], None, [], "", ""), **kwargs)


@pytest.mark.parametrize("text,code,status,count", [
    (PASS, 0, "in_profile", 0),
    (PASS, 1, "undetermined", None),
    (FAIL + "\nViolation 1\nViolation 2\n", 1, "out_of_profile", None),
    ("", 0, "undetermined", None),
    ("Unexpected output", 0, "undetermined", None),
])
def test_profile_parser(text, code, status, count):
    result = parse_profile(text, code)
    assert result["status"] == status and result["violations"] == count


def test_multiline_profile_report():
    result = parse_profile(FAIL + '\nUse of undeclared annotation property: <urn:p> [Annotation("long\n'
                           'description over multiple lines")]\nCannot pun between properties: <urn:q>\n', 1)
    assert result["status"] == "out_of_profile"
    assert result["violations"] is None
    assert result["recognized_diagnostic_occurrences"] == 2
    assert result["report_nonempty_lines"] == 3


@pytest.mark.parametrize("changes,profile,expected", [
    ({}, "in_profile", 1),
    ({"status": "failed", "returncode": 1,
      "stdout": "ERROR org.obolibrary.robot.ReasonerHelper - The ontology is inconsistent."}, "in_profile", 0),
    ({}, "out_of_profile", None),
    ({"reasoner": "ELK"}, "in_profile", None),
    ({"stripped_imports": ["urn:remote"]}, "in_profile", None),
    ({"stdout": "Input ontology contains 2 triple(s) that could not be parsed"}, "in_profile", None),
    ({"stderr": "unsupported axiom"}, "in_profile", None),
    ({"status": "timeout"}, "in_profile", None),
    ({"robot_version": "ROBOT version 99"}, "in_profile", None),
])
def test_coverage_gate(changes, profile, expected):
    result = covered_reasoning(record(**changes), {"status": profile})
    assert result["CS2"] == expected
    assert bool(result["coverage_blockers"]) == (expected is None)


def test_profile_stale_report_not_reused(tmp_path, monkeypatch):
    path = tmp_path / "input.owl"
    path.touch()
    (tmp_path / "owl2dl_profile.txt").write_text(PASS)
    monkeypatch.setattr("kgc_eval.evaluation.owl_profile.subprocess.run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", ""))
    assert validate_profile(record(reasoning_input=str(path)))["status"] == "unavailable"


@pytest.mark.external
@pytest.mark.parametrize("inconsistent", [False, True])
def test_real_profile_and_hermit(tmp_path, inconsistent):
    robot = os.environ.get("KGC_TEST_ROBOT_JAR")
    if not robot:
        pytest.skip("Set KGC_TEST_ROBOT_JAR for real ROBOT tests")
    ontology = tmp_path / "ontology.ttl"
    ontology.write_text("""@prefix ex: <https://control.example/cs2/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
ex:A a owl:Class ; owl:disjointWith ex:B .
ex:B a owl:Class .
ex:x a owl:NamedIndividual, ex:A .
""" + ("ex:x a ex:B ." if inconsistent else ""), encoding="utf-8")
    run = run_robot_reasoner([ontology], work_dir=tmp_path / "work",
                             robot=robot, reasoner="HermiT")
    result = covered_reasoning(run, validate_profile(run))
    assert result["profile_validation"]["status"] == "in_profile", result
    assert result["CS2"] == int(not inconsistent), result
