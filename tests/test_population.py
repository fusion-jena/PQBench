"""Source-population regression controls without a reference KG."""
from pathlib import Path
import json

import pytest
from rdflib import Graph, URIRef, RDF

from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.population import extract_population, score_population

ROOT = Path(__file__).resolve().parents[1]
CLS = URIRef("urn:test:Thing")


def fixture(tmp_path):
    source = tmp_path / "trips.csv"
    source.write_text("trip_id,route_id\nT1,R1\nT2,R1\nT3,R2\n", encoding="utf-8")
    spec = IdentitySpec.model_validate({
        "schema_version": "1.0", "dataset_id": "test", "dataset_version": "v1",
        "roles": [{"id": "trip", "tables": ["trips.csv"],
                   "key": ["trip_id"], "cardinality": "record"}]})
    return source, spec


def tm(name, template):
    return {"id": name, "logical_source": "trips.csv",
            "subject_map": {"term_type": "iri", "template": template},
            "predicate_object_maps": [{"predicate_constant": str(RDF.type),
                                       "object_map": {"term_type": "iri", "constant": str(CLS)}}]}


def evaluate(source, spec, maps, emitted=None):
    ir = {"sources": [{"id": source.name, "access": str(source)}],
          "triples_maps": maps}
    graph = None
    if emitted is not None:
        graph = Graph()
        for iri in emitted:
            graph.add((URIRef(iri), RDF.type, CLS))
    keys, edges, evidence = extract_population(spec, source.parent, ir, graph=graph)
    return score_population(keys, edges, evidence)


def test_duplicate_and_collision_are_independent(tmp_path):
    source, spec = fixture(tmp_path)
    a = tm("a", "urn:a:{trip_id}")
    b = tm("b", "urn:b:{trip_id}")
    c = tm("c", "urn:c:{route_id}")
    for stage in ("E1", "E2"):
        def emissions(ids):
            return ids if stage == "E2" else None
        a_ids = ["urn:a:T1", "urn:a:T2", "urn:a:T3"]
        b_ids = ["urn:b:T1", "urn:b:T2", "urn:b:T3"]
        c_ids = ["urn:c:R1", "urn:c:R2"]
        normal = evaluate(source, spec, [a], emissions(a_ids))
        assert normal["CN2"]["score"] == normal["CN3"]["score"] == 1
        duplicate = evaluate(source, spec, [a, b], emissions(a_ids + b_ids))
        assert duplicate["CN2"]["score"] == .5
        assert duplicate["CN3"]["score"] == 1
        assert duplicate["CN2"]["excess_identifiers"] == 3
        collision = evaluate(source, spec, [c], emissions(c_ids))
        assert collision["CN2"]["score"] == 1
        assert collision["CN3"]["score"] == .5
        assert collision["CN3"]["excess_source_entities_merged"] == 1
        if stage == "E2":
            assert collision["CM3"]["score"] == 1
            missing = evaluate(source, spec, [a], ["urn:a:T1"])
            assert missing["CN2"]["score"] == missing["CN3"]["score"] == 1
            assert missing["CM3"]["score"] == pytest.approx(1/3)


def test_unresolved_role_does_not_give_perfect_conciseness(tmp_path):
    source, spec = fixture(tmp_path)
    spec = IdentitySpec.model_validate({**spec.model_dump(),
        "roles": [*spec.model_dump()["roles"], {"id": "other", "tables": [source.name],
                  "key": ["trip_id"], "cardinality": "record"}]})
    result = evaluate(source, spec, [tm("a", "urn:a:{trip_id}")], ["urn:a:T1"])
    assert result["CN2"]["score"] is None
    assert result["CN3"]["score"] is None
    assert result["CM3"]["score"] is None


@pytest.mark.integration
def test_real_candidate_control(compact_control):
    out, report = compact_control
    for stage in ("E1", "E2"):
        artifact = out / f"run/evaluation/{stage}/population.json"
        result = json.loads(artifact.read_text(encoding="utf-8"))
        assert len(result["evidence"]["observed_subjects"]) == 38
        assert len(result["evidence"]["unresolved_subjects"]) == 5
        assert result["metrics"]["CN2"]["evidence_score"] == pytest.approx(32/33)
        assert result["metrics"]["CN3"]["evidence_score"] == 1
        assert result["metrics"]["CN2"]["score"] is None
        assert result["metrics"]["CN3"]["score"] is None
        for metric in ("CN2", "CN3"):
            assert next(m for m in report.metrics if m.stage == stage and
                        m.metric_id == metric and m.variant == "default").status == "blocked"
    assert result["metrics"]["CM3"]["evidence_score"] == pytest.approx(32/1047)
    assert result["metrics"]["CM3"]["missing_entities"] is None


def group_fixture(tmp_path, *, alias=False, wrong_key=False, missing_context=False):
    from kgc_eval.evaluation.assertion_trace import trace
    for name, column in (("regular.csv", "weekday"), ("exception.csv", "date")):
        (tmp_path / name).write_text(f"key,{column}\nA,1\nB,2\n", encoding="utf-8")
    spec = IdentitySpec.model_validate({
        "schema_version": "1.0", "dataset_id": "test", "dataset_version": "v1",
        "roles": [
            {"id": "group", "tables": ["regular.csv", "exception.csv"],
             "key": ["key"], "cardinality": "group"},
            {"id": "regular", "tables": ["regular.csv"], "key": ["key"],
             "cardinality": "record", "context_columns": ["weekday"]},
            {"id": "exception", "tables": ["exception.csv"], "key": ["key", "date"],
             "cardinality": "record", "context_columns": ["date"]},
        ]})
    def mapping(mid, table, template, attrs):
        result = tm(mid, template)
        result["logical_source"] = table
        for attr in attrs:
            result["predicate_object_maps"].append({
                "predicate_constant": "urn:test:" + attr,
                "object_map": {"term_type": "literal", "reference": attr}})
        return result
    def link(child, parent, conditions):
        child["predicate_object_maps"].append({
            "predicate_constant": "urn:test:relation",
            "object_map": {"term_type": "iri", "parent_triples_map": parent["id"],
                           "join_conditions": conditions}})
    key = [{"child": "key", "parent": "key"}]
    group = mapping("g", "regular.csv", "urn:g:{key}", ["key"])
    regular = mapping("r", "regular.csv", "urn:r:{key}", [] if missing_context else ["weekday"])
    exception = mapping("e", "exception.csv", "urn:e:{key}:{date}", ["date"])
    link(group, regular, key)
    maps = [group, regular, exception]
    if alias:
        other = mapping("g2", "exception.csv", "urn:g:{key}", [])
        link(other, exception, key + [{"child": "date", "parent": "date"}])
        maps.append(other)
    else:
        link(exception, group, [{"child": "date", "parent": "key"}] if wrong_key else key)
    ir = {"sources": [{"id": name, "access": str(tmp_path / name), "format": "csv"}
                      for name in ("regular.csv", "exception.csv")], "triples_maps": maps}
    graph = Graph()
    for event in trace(ir):
        graph.add(event.triple)
    return spec, ir, graph


@pytest.mark.parametrize("alias", [False, True])
def test_cross_table_group_role_requires_distinct_record_context(tmp_path, alias):
    spec, ir, graph = group_fixture(tmp_path, alias=alias)
    for observed in (None, graph):
        keys, edges, evidence = extract_population(spec, tmp_path, ir, graph=observed)
        assert ("urn:g:A", ("group", ("A",))) in edges
        assert ("urn:r:A", ("regular", ("A",))) in edges
        assert ("urn:e:A:1", ("exception", ("A", "1"))) in edges
        assert len(edges) == 6 and evidence["coverage_complete_under_policy"]
        proof = evidence["group_role_proofs"]["g"]
        assert {w["record_table"] for w in proof["witnesses"]} == {"regular.csv", "exception.csv"}
        assert score_population(keys, edges, evidence)["CN2"]["score"] == 1
        assert score_population(keys, edges, evidence)["CN3"]["score"] == 1
    # Delete every actual cross-table relationship but keep mapping syntax and types.
    graph.remove((None, URIRef("urn:test:relation"), URIRef("urn:g:A")))
    graph.remove((None, URIRef("urn:test:relation"), URIRef("urn:g:B")))
    graph.remove((URIRef("urn:g:A"), URIRef("urn:test:relation"), URIRef("urn:e:A:1")))
    graph.remove((URIRef("urn:g:B"), URIRef("urn:test:relation"), URIRef("urn:e:B:2")))
    _, edges, evidence = extract_population(spec, tmp_path, ir, graph=graph)
    assert not evidence["group_role_proofs"]
    assert "urn:g:A" in evidence["unresolved_subjects"]
    assert not any(i == "urn:g:A" for i, _ in edges)


@pytest.mark.parametrize("kwargs", [{"wrong_key": True}, {"missing_context": True}])
def test_group_role_not_inferred_from_wrong_key_or_ambiguous_record(tmp_path, kwargs):
    spec, ir, graph = group_fixture(tmp_path, **kwargs)
    for observed in (None, graph):
        _, _, evidence = extract_population(spec, tmp_path, ir, graph=observed)
        assert not evidence["group_role_proofs"]
        assert "urn:g:A" in evidence["unresolved_subjects"]
