"""Constant emission must not poison unrelated verified identities."""
import pytest
from rdflib import Graph, RDF, URIRef

from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.mapping_provenance import catalog, match
from kgc_eval.evaluation.candidate_identity import extract
from kgc_eval.evaluation.population import extract_population, score_population

CLS = URIRef("urn:test:Class")


def fixture(tmp_path):
    a = tmp_path / "items.csv"
    b = tmp_path / "feed.csv"
    a.write_text("id,name\n1,one\n2,two\n", encoding="utf-8")
    b.write_text("id,name\nF,feed\n", encoding="utf-8")
    spec = IdentitySpec.model_validate({
        "schema_version": "1.0", "dataset_id": "test", "dataset_version": "v1",
        "roles": [{"id": role, "tables": [path.name], "key": ["id"], "cardinality": "record"}
                  for role, path in (("item", a), ("feed", b))]})
    sources = [{"id": p.name, "access": str(p)} for p in (a, b)]
    return spec, sources


def tm(name, source, **subject):
    return {"id": name, "logical_source": source,
            "subject_map": {"term_type": "iri", **subject},
            "predicate_object_maps": [
                {"predicate_constant": str(RDF.type),
                 "object_map": {"term_type": "iri", "constant": str(CLS)}}]}


def graph(*iris):
    g = Graph()
    for iri in iris:
        g.add((URIRef(iri), RDF.type, CLS))
    return g


def test_constant_is_local_in_both_identity_audits(tmp_path):
    spec, sources = fixture(tmp_path)
    base = tm("item", "items.csv", template="urn:c:{id}")
    constant = tm("feed", "feed.csv", constant="urn:c:feed")
    ir = {"sources": sources, "triples_maps": [base, constant]}
    g = graph("urn:c:1", "urn:c:2", "urn:c:feed")
    reference = catalog(tmp_path, {"sources": sources,
        "triples_maps": [tm("ref", "items.csv", template="urn:r:{id}")]},
        graph("urn:r:1", "urn:r:2"))
    result = match(catalog(tmp_path, ir, g), reference)
    assert result["pairs"] == {"urn:c:1": "urn:r:1", "urn:c:2": "urn:r:2"}
    assert result["unresolved_candidate_subjects"] == ["urn:c:feed"]
    assert not result["candidate_errors"]
    _, _, audit = extract(spec, tmp_path, ir, g)
    assert audit["unresolved_subjects"] == ["urn:c:feed"]
    assert not audit["unattributed_emission"]


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_population_constant_can_represent_one_record_or_merge_many(tmp_path, stage):
    spec, sources = fixture(tmp_path)
    ir = {"sources": sources, "triples_maps": [
        tm("item", "items.csv", constant="urn:c:merged"),
        tm("feed", "feed.csv", constant="urn:c:feed")]}
    g = graph("urn:c:merged", "urn:c:feed") if stage == "E2" else None
    keys, edges, evidence = extract_population(spec, tmp_path, ir, graph=g)
    assert evidence["coverage_complete_under_policy"]
    assert len(edges) == 3
    scores = score_population(keys, edges, evidence)
    assert scores["CN3"]["score"] == .5
    assert scores["CN2"]["score"] == 1
    if stage == "E2":
        assert scores["CM3"]["score"] == 1


def test_constant_overlapping_keyed_subject_is_excluded(tmp_path):
    _, sources = fixture(tmp_path)
    ir = {"sources": sources, "triples_maps": [
        tm("item", "items.csv", template="urn:c:{id}"),
        tm("feed", "feed.csv", constant="urn:c:1")]}
    ref = catalog(tmp_path, {"sources": sources, "triples_maps": [
        tm("ref", "items.csv", template="urn:r:{id}")]}, graph("urn:r:1", "urn:r:2"))
    result = match(catalog(tmp_path, ir, graph("urn:c:1", "urn:c:2")), ref)
    assert result["pairs"] == {"urn:c:2": "urn:r:2"}
    assert result["excluded_pairs"] == [("urn:c:1", "urn:r:1")]


def test_unknown_emission_still_fails_closed(tmp_path):
    _, sources = fixture(tmp_path)
    ir = {"sources": sources, "triples_maps": [
        tm("item", "items.csv", template="urn:c:{id}"),
        tm("unsupported", "feed.csv", function_execution={})]}
    candidate = catalog(tmp_path, ir, graph("urn:c:1", "urn:c:2"))
    assert candidate["errors"]
    assert candidate["unresolved"] == {"urn:c:1", "urn:c:2"}
