"""Guarded BLINKG MPNet retrieval for mapping ontology terms.

The resolver compares the unresolved prediction against every named ontology term
of the expected kind. It logs *independent* lexical and embedding components,
not merely their maximum, so an accepted match can be audited.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np


@lru_cache(maxsize=1)
def _blinkg_model():
    try:
        # Reuse the same pinned BLINKG model instead of loading a second copy.
        from blinkg.utils import model
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "Embedding SA1 requires pinned BLINKG and all-mpnet-base-v2. "
            "See the optional BLINKG instructions in README.md."
        ) from exc
    return model


def _unique_best(scores: dict[str, float], tolerance: float = 1e-6):
    if not scores:
        return None, 0.0
    top = max(scores.values())
    winners = [term for term, score in scores.items()
               if score > 0 and abs(score - top) <= tolerance]
    return (winners[0] if len(winners) == 1 else None), float(top)


class EmbeddingTermResolver:
    """Batch-encode ontology labels/comments and trace every fuzzy decision."""

    def __init__(self, vocabulary, *, encoder=None):
        self.vocabulary = vocabulary
        self.encoder = encoder
        self.tables: dict = {}
        self.queries: dict = {}
        self.query_details: dict = {}
        self.encode_calls = 0
        self.texts_encoded = 0

    def _encode(self, texts: list[str]) -> np.ndarray:
        encoder = self.encoder if self.encoder is not None else _blinkg_model()
        vectors = np.asarray(
            encoder.encode(texts, batch_size=64, convert_to_numpy=True,
                           normalize_embeddings=True, show_progress_bar=False),
            dtype=np.float32,
        )
        if vectors.ndim == 1:
            vectors = vectors.reshape(1, -1)
        if vectors.ndim != 2 or vectors.shape[0] != len(texts):
            raise RuntimeError("BLINKG embedding encoder returned unexpected shape")
        norm = np.linalg.norm(vectors, axis=1, keepdims=True)
        self.encode_calls += 1
        self.texts_encoded += len(texts)
        return vectors / np.maximum(norm, 1e-12)

    def _table(self, kind: str):
        if kind in self.tables:
            return self.tables[kind]
        terms = sorted(self.vocabulary.terms[kind])
        # Multiple terms may share labels: keep term IDs separate so a tie
        # remains ambiguous rather than silently choosing an arbitrary IRI.
        term_texts = [
            tuple(sorted(set(self.vocabulary.labels[term])
                         | set(self.vocabulary.verbalizations.get(term, ()))))
            for term in terms
        ]
        texts = sorted({text for choices in term_texts for text in choices})
        matrix = self._encode(texts) if texts else np.empty((0, 0), dtype=np.float32)
        indices = {value: i for i, value in enumerate(texts)}
        mapped = [[indices[value] for value in choices] for choices in term_texts]
        self.tables[kind] = terms, mapped, matrix
        return self.tables[kind]

    def closest_term(self, prediction: str, kind: str) -> tuple[str | None, float]:
        from kgc_eval.evaluation.semantic import _lexical_form, _similarity

        key = (prediction, kind)
        if key in self.queries:
            return self.queries[key]
        needle = _lexical_form(prediction)
        if not needle:
            self.queries[key] = (None, 0.0)
            return self.queries[key]

        terms, positions, vectors = self._table(kind)
        if not terms:
            self.queries[key] = (None, 0.0)
            return self.queries[key]

        query_vector = self._encode([needle])[0]
        cosine = np.clip(vectors @ query_vector, 0, 1)
        lexical: dict[str, float] = {}
        embedding: dict[str, float] = {}
        combined: dict[str, float] = {}
        for term, idxs in zip(terms, positions):
            lex = max((_similarity(needle, label)
                       for label in self.vocabulary.labels[term]), default=0.0)
            emb = max((float(cosine[i]) for i in idxs), default=0.0)
            lexical[term] = lex
            embedding[term] = emb
            combined[term] = max(lex, emb)

        winner, score = _unique_best(combined)
        lexical_winner, lexical_best = _unique_best(lexical)
        embedding_winner, embedding_best = _unique_best(embedding)
        winning_lexical = lexical.get(winner) if winner is not None else None
        winning_embedding = embedding.get(winner) if winner is not None else None

        if winner is None:
            winning_signal = "ambiguous"
        elif winning_embedding > winning_lexical + 1e-6:
            winning_signal = "embedding"
        elif winning_lexical > winning_embedding + 1e-6:
            winning_signal = "lexical"
        else:
            winning_signal = "both"

        detail = {
            "prediction": prediction,
            "kind": kind,
            "winner": winner,
            "score": score,  # Combined max of the two strategies
            "lexical_score": winning_lexical,
            "embedding_score": winning_embedding,
            "winning_signal": winning_signal,
            "lexical_best_candidate": lexical_winner,
            "lexical_best_score": lexical_best,
            "embedding_best_candidate": embedding_winner,
            "embedding_best_score": embedding_best,
            "candidate_count": len(terms),
        }
        self.queries[key] = (winner, score)
        self.query_details[key] = detail
        return self.queries[key]

    def diagnostics(self) -> dict:
        """Report what actually ran, preserving the individual scoring signals."""
        return {
            "model": ("BLINKG all-mpnet-base-v2" if self.encoder is None
                      else "injected encoder"),
            "model_encode_called": self.encode_calls > 0,
            "encode_calls": self.encode_calls,
            "texts_encoded": self.texts_encoded,
            "fuzzy_queries_processed": len(self.queries),
            "vocabulary_terms_by_kind": {
                kind: len(self.vocabulary.terms[kind])
                for kind in sorted(self.tables)
            },
            "candidate_decisions": [
                self.query_details[key] for key in sorted(self.query_details)[:10]
            ],
        }
