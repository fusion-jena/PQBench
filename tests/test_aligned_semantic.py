from rdflib import Graph, Namespace, RDF, RDFS, Literal
from kgc_eval.evaluation.aligned_semantic import scope_graphs, score_scoped, values
from kgc_eval.benchmark_contracts import ContractError
import pytest

EX = Namespace("urn:ex:")


def test_renamed_identity_and_wrong_class():
    p, g, ont = Graph(), Graph(), Graph()
    ont.add((EX.Trip, RDF.type, RDFS.Class))
    ont.add((EX.Route, RDF.type, RDFS.Class))
    p.add((EX.c, RDF.type, EX.Route))
    g.add((EX.r, RDF.type, EX.Trip))
    p.add((EX.c, EX.id, Literal("001")))
    g.add((EX.r, EX.id, Literal("001")))
    pairs = {str(EX.c): str(EX.r)}
    a, b, scope = scope_graphs(p, g, pairs)
    assert scope["pairs"] == 1
    assert scope["candidate"]["assertion_coverage"] == 1
    result = score_scoped("SA2", a, b, ont, pairs)
    assert result["modes"]["raw"]["criteria"]["cinsttype"]["TP"] == 0
    assert result["modes"]["raw"]["criteria"]["cinstprop"]["TP"] == 1
    assert values("SA2", result)["aligned_raw_micro"] == .5
    for metric in ("SA3", "SA4"):
        assert all(v is not None for v in values(metric, score_scoped(metric, a, b, ont, pairs)).values())


def test_unresolved_same_iri_not_implicitly_matched():
    p, g, ont = Graph(), Graph(), Graph()
    ont.add((EX.Trip, RDF.type, RDFS.Class))
    for graph, node in ((p, EX.c), (g, EX.r)):
        graph.add((node, RDF.type, EX.Trip))
        graph.add((node, EX.rel, EX.unknown))
        graph.add((EX.unknown, RDF.type, EX.Trip))
    a, b, scope = scope_graphs(p, g, {str(EX.c): str(EX.r)})
    assert len(a) == len(b) == 1
    assert scope["candidate"]["excluded_assertions"] == 2
    assert scope["reference"]["assertion_coverage"] == 1/3


def test_projection_rejects_noninjective_and_unknown():
    p, g = Graph(), Graph()
    p.add((EX.a, RDF.type, EX.Trip))
    p.add((EX.b, RDF.type, EX.Trip))
    g.add((EX.r, RDF.type, EX.Trip))
    for pairs in ({str(EX.a): str(EX.r), str(EX.b): str(EX.r)},
                  {str(EX.a): str(EX.missing)}):
        with pytest.raises(ContractError):
            scope_graphs(p, g, pairs)
