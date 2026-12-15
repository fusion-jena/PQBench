"""Regression controls for literal calendar flags and the retained Transmodel runs."""
import os
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD

from kgc_eval import cq_dataset, cq_pq_candidate, cq_pq_scoring, cq_q11_service


def test_boolean_calendar_flag_uses_the_mapped_rdf_term():
    graph = Graph()
    rule = URIRef("urn:calendar")
    prop = URIRef("urn:flag")
    graph.add((rule, prop, Literal(True)))
    graph.add((rule, prop, Literal("false", datatype=XSD.string)))
    attr = {"property": str(prop), "function": "", "datatype": "xsd:boolean"}
    flags = cq_q11_service._mapped_flag(graph, rule, attr, {"0": "false", "1": "true"})
    assert flags == {"1"}


@pytest.mark.external
@pytest.mark.parametrize(("model", "nonexact"), [
    ("glm52", {"Q08", "Q10", "Q14"}),
    ("qwen38-27b", {"Q08", "Q10", "Q14"}),
    ("qwen38-flash-next-125b", {"Q03", "Q07", "Q12", "Q13", "Q17"}),
    ("deepseek-v41-flash", {"Q08", "Q10", "Q14"}),
])
def test_transmodel_candidate_answers(tmp_path, model, nonexact):
    saved = os.environ.get("KGC_TRANSMODEL_EVALUATION")
    if not saved:
        pytest.skip("Set KGC_TRANSMODEL_EVALUATION to a local evaluation with M1 graphs")
    root = Path(__file__).resolve().parents[1]
    dataset = root / "datasets/gtfs_compact"
    contract = cq_dataset.load(dataset / "cq_contract.json", root=root)
    run = Path(saved).resolve() / model
    m1 = run / "processing/M1"
    m2 = run / "processing/M2"
    mapping = m2 / "executed_parent_view.csv"
    if not mapping.exists():
        mapping = run / "submission/mapping.csv"
    answers = cq_pq_candidate.execute(
        contract=contract, mapping=mapping, graph=m1 / "graph.ttl",
        prefixes=m2 / "prefixes.ttl", executed_ir=m1 / "triplesmap_ir.json",
        source_root=dataset / "InputData", gold_manifest=dataset / "source_preparation.json",
        allow_required_preparation=False, out_dir=tmp_path / "cqs",
    )
    score = cq_pq_scoring.score_dataset(contract, answers, tmp_path / "score.json")
    assert len(score["questions"]) == 17
    assert {q["id"] for q in score["questions"] if not q["exact"]} == nonexact
