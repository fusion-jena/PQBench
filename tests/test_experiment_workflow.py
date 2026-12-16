"""Candidate boundaries, prompt fidelity and response packaging on a real checkout."""
import csv
import json
from pathlib import Path
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from kgc_eval.benchmark_cli import app
from kgc_eval.benchmark_contracts import sha256_file

ROOT = Path(__file__).resolve().parents[1]
GTFS = "gtfs_madrid_compact"
BASELINE = "exp1-gtfs_madrid_compact-cqs"
ONTOLOGY = ROOT / "datasets/gtfs_compact/Ontologies/ontology_complete.ttl"


def run(*args, error=None):
    result = CliRunner().invoke(app, list(map(str, args)))
    if error is not None:
        assert result.exit_code == 1 and error in result.output, (result.output, result.exception)
    else:
        assert result.exit_code == 0, (result.output, result.exception)
        return json.loads(result.stdout)


def prompt(folder, selection, *options, error=None):
    return run("prompt", selection, "--root", ROOT, "--out", folder, *options, error=error)


def response(folder):
    answer = folder / "response.json"
    subprocess.run([sys.executable, str(ROOT / "docs/examples/route_count.py"),
                    str(folder / "task"), str(answer), "--json"], check=True)
    return answer


def test_catalog_is_candidate_safe():
    data = run("scenarios", "--root", ROOT)
    assert len(data["paper_tasks"]) == 5
    assert len(data["scenarios"]) == 5
    assert "gold.csv" not in json.dumps(data)
    tm = next(s for s in data["scenarios"] if s["ontology_set"] == "transmodel")
    assert not tm["reference"] and len(tm["ontology_files"]) == 5
    assert "ontology_documentation" not in tm["context"]


@pytest.mark.parametrize("task", [BASELINE, "exp2-gtfs_madrid_compact-transmodel-cqs"])
def test_prompt_reproduces_paper_bytes(tmp_path, task):
    folder = tmp_path / "prompt"
    result = prompt(folder, task)
    archived = json.loads((ROOT / "docs/prompts/fingerprints.json").read_bytes())[task]
    assert result["task_sha256"] == archived["task_sha256"]
    assert sha256_file(folder / "prompt.txt") == archived["prompt_sha256"]
    prompt(folder, task, error="fresh output")


@pytest.mark.parametrize(("args", "message"), [
    ([GTFS, "--arbitrary", "--ontology-set", "gtfs"], "Choose one"),
    ([BASELINE, "--no-cqs"], "presets are fixed"),
    ([GTFS, "--ontology-set", "transmodel", "--context", "ontology_documentation"], "Unavailable context"),
    ([GTFS, "--ontology-set", "gtfs", "--only-ontology", "other.ttl"], "Unknown ontology filename"),
    ([GTFS, "--arbitrary", "--context", "../source_gold/Q01.json"], "Unavailable context"),
    ([GTFS, "--ontology", ROOT / "datasets/gtfs_compact/reference_build/materialized.ttl"], "Invalid candidate"),
])
def test_bad_selection_creates_no_workspace(tmp_path, args, message):
    prompt(tmp_path / "experiment", *args, error=message)
    assert not (tmp_path / "experiment").exists()


def test_subset_and_extra_context(tmp_path):
    extra = tmp_path / "notes.md"
    extra.write_text("Trial background", encoding="utf-8")
    folder = tmp_path / "trial"
    info = prompt(folder, GTFS, "--ontology-set", "gtfs", "--only-ontology", ONTOLOGY.name,
                  "--context", "01_publisher.md", "--extra-context", extra, "--no-cqs")
    assert not info["reference"] and info["ontology_set"] == "gtfs-subset"
    text = (folder / "prompt.txt").read_text(encoding="utf-8")
    assert "Trial background" in text and "01_publisher.md" in text
    assert text.count("=== BEGIN TARGET_ONTOLOGY") == 1
    for private in ["source_gold", "questions.json", "CQ_INSTRUCTIONS", "COMPETENCY_QUESTIONS",
                    "02_source_documentation.md", "gold.csv", "skos_complete.ttl", "{{METADATA}}"]:
        assert private not in text
    assert not (folder / "task/questions.json").exists()
    assert not (folder / "evaluator/datasets/gtfs_compact/MappingTable/gold.csv").exists()


def test_arbitrary_and_custom_are_different(tmp_path):
    custom, own = tmp_path / "custom", tmp_path / "own"
    a = prompt(custom, GTFS, "--ontology", ONTOLOGY)
    b = prompt(own, GTFS, "--arbitrary", "--context", "publications")
    assert not a["reference"] and a["scenario"] == "target"
    assert not b["reference"] and b["scenario"] == "arbitrary"
    assert "TARGET_ONTOLOGY" not in (own / "prompt.txt").read_text(encoding="utf-8")
    mapping = ROOT / "replay/submissions" / BASELINE / "glm52/mapping.csv"
    args = ["submit", own, "--input", mapping, "--system-id", "trial"]
    run(*args, error="require --ontology")
    result = run(*args, "--ontology", ONTOLOGY)
    sub = Path(result["submission"])
    validated = run("validate", "--task", own / "task", "--submission", sub)
    assert validated["submission_sha256"] == result["submission_sha256"]
    assert sha256_file(sub / "mapping.csv") == sha256_file(mapping)
    run(*args, "--ontology", ONTOLOGY, error="fresh output")


def test_local_ontology_requires_stable_iris(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = Path("example.ttl")
    statement = "<#Route> a <http://www.w3.org/2002/07/owl#Class> .\n"
    source.write_text(statement, encoding="utf-8")
    folder = Path("study")
    prompt(folder, GTFS, "--ontology", source, error="absolute @base")
    assert not folder.exists()
    source.write_text("@base <https://example.org/transit> .\n" + statement, encoding="utf-8")
    info = prompt(folder, GTFS, "--ontology", source)
    assert Path(info["prompt"]) == tmp_path / "study/prompt.txt"
    assert "https://example.org/transit#Route" in Path(info["prompt"]).read_text(encoding="utf-8")


def test_response_validation_and_binding(tmp_path):
    folder = tmp_path / "trial"
    prompt(folder, GTFS, "--ontology-set", "gtfs")
    answer = response(folder)
    good = json.loads(answer.read_bytes())
    args = ["submit", folder, "--input", answer, "--system-id", "trial"]
    for bad, message in [('{"x":1,"x":2}', "Duplicate JSON"),
                         ('[{}]', "eleven fields"), ('[]', "non-empty"),
                         (json.dumps([{**good[0], "Join": None}]), "only strings")]:
        answer.write_text(bad, encoding="utf-8")
        run(*args, error=message)
        assert not (folder / "submissions/trial").exists()
    good[0]["Function Output"] = '{"a":"b, c"}'
    answer.write_text("```json\n" + json.dumps(good) + "\n```", encoding="utf-8")
    result = run(*args)
    with (Path(result["submission"]) / "mapping.csv").open(encoding="utf-8", newline="") as stream:
        assert list(csv.DictReader(stream)) == good
    assert {p.name for p in Path(result["submission"]).iterdir()} == {"mapping.csv", "submission.json"}
    (folder / "prompt.txt").write_text("edited", encoding="utf-8")
    run(*args, error="changed")


@pytest.mark.integration
def test_context_to_score_without_visible_questions(tmp_path):
    folder = tmp_path / "trial"
    prompt(folder, GTFS, "--ontology-set", "gtfs", "--context", "metadata", "--no-cqs")
    data = run("submit", folder, "--input", response(folder), "--system-id", "demo",
               "--evaluate", "--cq-id", "Q06")
    root = Path(data["report"]).parent
    assert data["modules"]["M1"] == "computed"
    comparison = json.loads((root / "processing/M2/cqs/Q06/06_comparison.json").read_bytes())
    assert comparison["status"] == "exact_match" and comparison["candidate_count"] == 13
    score = json.loads((root / "evaluation/E3/score.json").read_bytes())
    assert score["pipeline_answer_sets"]["denominators"]["attempted"] == 1
