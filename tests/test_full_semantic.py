"""Controls for full denominators and evidence-only entity equality."""
import pytest
from rdflib import Graph, Namespace, RDF, RDFS, OWL, SKOS, BNode, Literal

from kgc_eval.benchmark_contracts import ContractError
from kgc_eval.evaluation.full_semantic import full_graphs, score_full, full_values, source_iris

EX = Namespace("urn:test:")


def fixture():
    ont = Graph()
    ont.add((EX.Trip, RDF.type, RDFS.Class))
    ont.add((EX.concept, RDF.type, SKOS.Concept))
    ont.add((EX.individual, RDF.type, OWL.NamedIndividual))
    return ont


def test_denominators_and_grounded_objects():
    p, g, ont = Graph(), Graph(), fixture()
    for graph, subject in ((p, EX.c), (g, EX.r)):
        graph.add((subject, RDF.type, EX.Trip))
        graph.add((subject, EX.id, Literal("001")))
        graph.add((subject, EX.code, EX.concept))
        graph.add((subject, EX.code, EX.individual))
        graph.add((subject, EX.url, EX.urlvalue))
        graph.add((subject, EX.rel, EX.unknown))
        graph.add((EX.unknown, RDF.type, EX.Trip))
        graph.add((subject, EX.rel, EX.ungrounded))
    g.add((EX.missing, RDF.type, EX.Trip))
    a, b, scope = full_graphs(p, g, {str(EX.c): str(EX.r)}, ont, {str(EX.urlvalue)})
    assert len(a) == len(p) == 8
    assert len(b) == len(g) == 9
    assert len(a & b) == 5
    assert set(scope["shared_grounded_object_only_iris"]) == {
        str(EX.concept), str(EX.individual), str(EX.urlvalue)}
    assert scope["entity_tokens"]["candidate"][str(EX.unknown)] != (
        scope["entity_tokens"]["reference"][str(EX.unknown)])
    result = score_full("SA2", a, b, ont)
    assert result["modes"]["raw"]["micro"]["TP"] == 5
    assert full_values("SA2", result)["evidence_full_raw_micro"] == pytest.approx(10/17)
    for metric in ("SA3", "SA4"):
        assert all(v is not None for v in full_values(metric, score_full(metric, a, b, ont)).values())


def test_grounded_subject_cannot_bypass_identity():
    p, g, ont = Graph(), Graph(), fixture()
    for graph in (p, g):
        graph.add((EX.concept, RDF.type, EX.Trip))
    a, b, scope = full_graphs(p, g, {}, ont, {str(EX.concept)})
    assert not scope["shared_grounded_object_only_iris"]
    assert not a & b
    assert full_values("SA2", score_full("SA2", a, b, ont))["evidence_full_raw_micro"] == 0


def test_complete_renamed_graph_scores_one():
    p, g, ont = Graph(), Graph(), fixture()
    for graph, s in ((p, EX.c), (g, EX.r)):
        graph.add((s, RDF.type, EX.Trip))
        graph.add((s, EX.code, EX.concept))
    a, b, _ = full_graphs(p, g, {str(EX.c): str(EX.r)}, ont)
    for metric in ("SA2", "SA3", "SA4"):
        assert all(v == 1 for v in full_values(metric, score_full(metric, a, b, ont)).values())


def test_noninjective_and_unknown_projection():
    p, g, ont = Graph(), Graph(), fixture()
    for s in (EX.a, EX.b):
        p.add((s, RDF.type, EX.Trip))
    g.add((EX.r, RDF.type, EX.Trip))
    for mapping in ({str(EX.a): str(EX.r), str(EX.b): str(EX.r)},
                    {str(EX.a): str(EX.missing)}):
        with pytest.raises(ContractError):
            full_graphs(p, g, mapping, ont)


def test_source_uri_cells(tmp_path):
    csv = tmp_path / "source.csv"
    csv.write_text("id,url,text\n1,https://example.org/a,https://example.org/b with spaces\n",
                   encoding="utf-8")
    assert source_iris([csv]) == {"https://example.org/a"}


def test_blank_nodes_remain_graph_local():
    p, g, ont = Graph(), Graph(), fixture()
    for graph in (p, g):
        graph.add((BNode("same"), RDF.type, EX.Trip))
    a, b, _ = full_graphs(p, g, {}, ont)
    assert full_values("SA2", score_full("SA2", a, b, ont))["evidence_full_raw_micro"] == 0
