"""Deterministic embedding backend tests using a fake encoder (no model download)."""
import numpy as np
import pytest
from rdflib import Graph, Namespace
from rdflib.namespace import RDF, OWL, RDFS
from kgc_eval.evaluation.embedding_similarity import EmbeddingTermResolver
from kgc_eval.evaluation.semantic import OntologyVocabulary, evaluate_semantic
from kgc_eval.evaluation.blinkg import micro_average


class FakeEncoder:
    def encode(self, texts, **kwargs):
        # Deterministic semantic representation: "vegetation" is nearer Plant,
        # while "fauna" is nearer Animal. Distinct labels remain discriminable.
        vec = []
        for s in texts:
            s = s.lower()
            if s in {"vegetation", "plant", "plant organism"}:
                vec.append([1., 0., 0.])
            elif s in {"fauna", "animal"}:
                vec.append([0., 1., 0.])
            elif s in {"tree", "woody plant"}:
                vec.append([0., 0., 1.])
            else:
                vec.append([0., 0., 0.1])
        return np.asarray(vec, dtype=float)


EX = Namespace("https://test.example/")


def ontology():
    g = Graph()
    for term in (EX.Plant, EX.Animal, EX.Tree):
        g.add((term, RDF.type, OWL.Class))
    g.add((EX.Tree, RDFS.subClassOf, EX.Plant))
    return g


def table(cls):
    import pandas as pd
    return pd.DataFrame([{
        "Data Reference": "x.csv col",
        "Ontology Property": "",
        "Entity Class": cls,
        "Related Entity Class": "",
        "Subject Generation": "{id}",
        "Join": "",
        "Datatype": "",
        "Language Annotations": "",
        "Function Name": "",
        "Function Output": "",
    }])


def test_embedding_unique_winner_and_wrong_gold_guard():
    g = ontology()
    vocab = OntologyVocabulary(g)
    resolver = EmbeddingTermResolver(vocab, encoder=FakeEncoder())
    assert resolver.closest_term("vegetation", "class")[0] == str(EX.Plant)
    assert vocab.guarded_score("vegetation", str(EX.Plant), "class", 0.8, resolver) == 1
    assert vocab.guarded_score("vegetation", str(EX.Animal), "class", 0.0, resolver) == 0
    assert vocab.guarded_score(str(EX.Animal), str(EX.Plant), "class", 0.0, resolver) == 0


def test_embedding_mode_uses_injected_encoder():
    result = evaluate_semantic(table("vegetation"), table(str(EX.Plant)),
                               ontology(), mode="sim", similarity_backend="embedding",
                               embedding_encoder=FakeEncoder())
    assert result["Entity Class"]["TP"] == 1


def test_hierarchy_micro_preserves_fractional_credit():
    value = 2/3
    metrics = {
        "Entity Class": {
            "TP": value, "FP": 1-value, "FN": 1-value
        }
    }
    assert micro_average(metrics)["TP"] == pytest.approx(value)
    assert micro_average(metrics)["f1"] == pytest.approx(value)


def test_embedding_missing_vocabulary_is_safe():
    vocab = OntologyVocabulary(Graph())
    resolver = EmbeddingTermResolver(vocab, encoder=FakeEncoder())
    assert resolver.closest_term("vegetation", "class") == (None, 0)

def test_embedding_diagnostics_prove_encoder_calls():
    diagnostics = {}
    result = evaluate_semantic(table("vegetation"), table(str(EX.Plant)),
                               ontology(), mode="sim", similarity_backend="embedding",
                               embedding_encoder=FakeEncoder(), diagnostics=diagnostics)
    assert result["Entity Class"]["TP"] == 1
    assert diagnostics["model_encode_called"] is True
    assert diagnostics["encode_calls"] >= 2
    assert diagnostics["texts_encoded"] >= 2
    assert diagnostics["fuzzy_queries_processed"] == 1


def test_exact_valid_iri_does_not_load_embedding_encoder():
    class MustNotRun:
        def encode(self, texts, **kwargs):
            raise AssertionError("Embeddings must not run for a valid wrong IRI")

    diagnostics = {}
    result = evaluate_semantic(table(str(EX.Animal)), table(str(EX.Plant)),
                               ontology(), mode="sim", similarity_backend="embedding",
                               embedding_encoder=MustNotRun(), diagnostics=diagnostics)
    assert result["Entity Class"]["TP"] == 0
    assert diagnostics["model_encode_called"] is False
    assert diagnostics["fuzzy_queries_processed"] == 0


def test_embedding_diagnostics_expose_independent_scores():
    vocabulary = OntologyVocabulary(ontology())
    resolver = EmbeddingTermResolver(vocabulary, encoder=FakeEncoder())
    resolver.closest_term("vegetation", "class")
    decision = resolver.diagnostics()["candidate_decisions"][0]
    assert decision["winner"] == str(EX.Plant)
    assert decision["embedding_score"] == pytest.approx(1.0)
    assert decision["embedding_score"] > decision["lexical_score"]
    assert decision["winning_signal"] == "embedding"
    # A lexical tie is a valid ambiguity, not a bug; require only that
    # the strongest lexical score stays below the acceptance threshold.
    assert decision["lexical_best_score"] < 0.8
    assert decision["embedding_best_score"] == pytest.approx(1.0)
    assert decision["embedding_best_candidate"] == str(EX.Plant)


def test_embedding_alters_acceptance_relative_to_lexical_only():
    pred, gold, graph = table("vegetation"), table(str(EX.Plant)), ontology()
    lexical = evaluate_semantic(pred, gold, graph, mode="sim",
                                similarity_backend="lexical", threshold=0.8)
    diagnostics = {}
    embedded = evaluate_semantic(pred, gold, graph, mode="sim",
                                 similarity_backend="embedding", threshold=0.8,
                                 embedding_encoder=FakeEncoder(),
                                 diagnostics=diagnostics)
    assert lexical["Entity Class"]["TP"] == 0
    assert embedded["Entity Class"]["TP"] == 1
    assert diagnostics["candidate_decisions"][0]["winning_signal"] == "embedding"
