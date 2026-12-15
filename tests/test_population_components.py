"""Synthetic controls for primary/supporting correspondence, independent of vocabulary."""
import json
import pytest
from pydantic import ValidationError
from rdflib import Graph, RDF
from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.population_components import ComponentPolicy, extract_components
from kgc_eval.evaluation.population import score_population
from kgc_eval.evaluation.assertion_trace import trace


def fixture(tmp_path):
    path = tmp_path / "records.csv"
    path.write_text("row_id,group_id,label,amount\n1,A,alpha,10\n2,A,alpha,20\n3,B,beta,30\n", encoding="utf-8")
    base = dict(schema_version="1.0", dataset_id="test", dataset_version="v1")
    spec = IdentitySpec.model_validate(dict(base, roles=[
        dict(id="group", tables=[path.name], key=["group_id"], cardinality="group")]))
    policy = ComponentPolicy.model_validate(dict(base, rules=[
        dict(id="primary", source=path.name, kind="primary", role="group",
             fields=["group_id"], any_attributes=["label"]),
        dict(id="support", source=path.name, kind="supporting", role="group",
             fields=["group_id"], any_attributes=["amount"])]))
    return spec, policy, path


def tm(name, key, attr=None, parent=None):
    poms = [{"predicate_constant": str(RDF.type),
             "object_map": {"term_type": "iri", "constant": "urn:test:Class"}}]
    if attr:
        poms.append({"predicate_constant": "urn:test:" + attr,
                     "object_map": {"term_type": "literal", "reference": attr}})
    if parent:
        poms.append({"predicate_constant": "urn:test:link", "object_map": {
            "term_type": "iri", "parent_triples_map": parent,
            "join_conditions": [{"child": "group_id", "parent": "group_id"}]}})
    return {"id": name, "logical_source": "records.csv",
            "subject_map": {"term_type": "iri", "template": "urn:" + name + ":" + key},
            "predicate_object_maps": poms}


def evaluate(tmp_path, maps, stage):
    spec, policy, path = fixture(tmp_path)
    ir = {"sources": [{"id": path.name, "access": str(path), "format": "csv"}],
          "triples_maps": maps}
    graph = None
    if stage == "E2":
        graph = Graph()
        for event in trace(ir):
            graph.add(event.triple)
    keys, edges, evidence = extract_components(spec, policy, tmp_path, ir, graph=graph)
    return score_population(keys, edges, evidence), evidence


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_connected_support_not_duplicate(tmp_path, stage):
    result, evidence = evaluate(tmp_path, [
        tm("primary", "{group_id}", "label"),
        tm("support", "{row_id}", "amount", "primary")], stage)
    assert result["CN2"]["score"] == result["CN3"]["score"] == 1
    assert len(evidence["supporting_subjects"]) == 3
    assert not evidence["unresolved_subjects"]
    if stage == "E2":
        assert result["CM3"]["score"] == 1


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_overspecified_primary_key_retains_duplicate(tmp_path, stage):
    result, evidence = evaluate(tmp_path, [tm("primary", "{row_id}", "label")], stage)
    assert result["CN2"]["score"] == pytest.approx(2/3)
    assert result["CN2"]["excess_identifiers"] == 1
    assert result["CN3"]["score"] == 1
    if stage == "E2":
        assert result["CM3"]["score"] == 1


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_unconnected_support_withholds_full_scores(tmp_path, stage):
    result, evidence = evaluate(tmp_path, [
        tm("primary", "{group_id}", "label"),
        tm("support", "{row_id}", "amount")], stage)
    assert not evidence["supporting_subjects"]
    assert len(evidence["unresolved_subjects"]) == 3
    assert result["CN2"]["score"] is None
    assert result["CN2"]["evidence_score"] == 1


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_unknown_same_key_pattern_not_silently_excluded(tmp_path, stage):
    result, evidence = evaluate(tmp_path, [
        tm("primary", "{group_id}", "label"),
        tm("unknown", "{group_id}")], stage)
    assert len(evidence["unresolved_subjects"]) == 2
    assert result["CN2"]["score"] is None


@pytest.mark.parametrize("stage", ["E1", "E2"])
def test_inline_support_retains_primary(tmp_path, stage):
    primary = tm("primary", "{group_id}", "label")
    primary["predicate_object_maps"].append({
        "predicate_constant": "urn:test:amount",
        "object_map": {"term_type": "literal", "reference": "amount"}})
    result, evidence = evaluate(tmp_path, [primary], stage)
    assert not evidence["supporting_subjects"]
    assert not evidence["unresolved_subjects"]
    assert result["CN2"]["score"] == 1


def test_policy_json_round_trip_with_join_signatures(tmp_path):
    from kgc_eval.benchmark_contracts import load_manifest
    _, policy, _ = fixture(tmp_path)
    data = policy.model_dump(mode="json")
    signature = ["out", ["records.csv", "group_id"], ["records.csv", "group_id"]]
    data["rules"][1]["all_joins"] = [signature]
    data["rules"][0]["any_joins"] = [signature]
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    loaded = load_manifest(path, ComponentPolicy)
    expected = ("out", ("records.csv", "group_id"), ("records.csv", "group_id"))
    assert set(loaded.rules[1].all_joins) == {expected}
    assert set(loaded.rules[0].any_joins) == {expected}


@pytest.mark.parametrize("signature", [
    ["sideways", ["records.csv", "group_id"], ["records.csv", "group_id"]],
    ["out", ["records.csv"], ["records.csv", "group_id"]],
    ["out", ["records.csv", 123], ["records.csv", "group_id"]],
    ["out", ["records.csv", "group_id"], ["records.csv", "group_id"], "extra"],
    "out",
])
def test_malformed_join_signatures_still_rejected(tmp_path, signature):
    _, policy, _ = fixture(tmp_path)
    data = policy.model_dump(mode="json")
    data["rules"][1]["all_joins"] = [signature]
    with pytest.raises(ValidationError):
        ComponentPolicy.model_validate(data)


@pytest.mark.parametrize("stage", ["E1", "E2"])
@pytest.mark.parametrize("mode,complete", [
    ("chain", True), ("wrong_key", False), ("attribute", False),
    ("disconnected", False), ("one_direction", False),
])
def test_join_only_bridge_support_chain(tmp_path, stage, mode, complete):
    # The bridge must have positive bidirectional full-key source evidence,
    # no attributes, and an observed connection to an established anchor.
    spec, policy, path = fixture(tmp_path)
    data = policy.model_dump(mode="json")
    pair = [[path.name, "group_id"], [path.name, "group_id"]]
    data["rules"].append(dict(id="bridge", source=path.name, kind="supporting",
        role="group", fields=["group_id"], exact_key=["group_id"],
        no_attributes=True, all_joins=[["in", *pair], ["out", *pair]]))
    policy = ComponentPolicy.model_validate(data)
    primary = tm("primary", "{group_id}", "label")
    bridge = tm("bridge", "{row_id}" if mode == "wrong_key" else "{group_id}",
                "row_id" if mode == "attribute" else None,
                "support" if mode in {"chain", "wrong_key", "attribute", "disconnected"} else None)
    support = tm("support", "{group_id}", "amount")
    def link(source, target):
        source["predicate_object_maps"].append({
            "predicate_constant": "urn:test:bridge",
            "object_map": {"term_type":"iri", "parent_triples_map":target,
                "join_conditions":[{"child":"group_id","parent":"group_id"}]}})
    if mode == "disconnected":
        link(support, "bridge")
    else:
        link(primary, "bridge")
    ir = {"sources":[{"id":path.name,"access":str(path),"format":"csv"}],
          "triples_maps":[primary,bridge,support]}
    graph = None
    if stage == "E2":
        graph = Graph()
        for event in trace(ir):
            graph.add(event.triple)
    keys, edges, evidence = extract_components(spec, policy, tmp_path, ir, graph=graph)
    result = score_population(keys, edges, evidence)
    assert evidence["coverage_complete_under_policy"] == complete
    if complete:
        assert len(evidence["supporting_subjects"]) == 4
        assert result["CN2"]["score"] == result["CN3"]["score"] == 1
        if stage == "E2":
            assert result["CM3"]["score"] == 1
    else:
        assert evidence["unresolved_subjects"]
        assert result["CN2"]["score"] is None


def attachment_fixture(tmp_path, *, key="row_id", mode="normal"):
    owners = tmp_path / "owners.csv"
    attach = tmp_path / "attachments.csv"
    owners.write_text("owner_id,label\nA,alpha\nB,beta\n", encoding="utf-8")
    attach.write_text("row_id,owner_fk,value\n1,A,x\n2,A,y\n3,B,x\n", encoding="utf-8")
    base = dict(schema_version="1.0", dataset_id="test", dataset_version="v1")
    spec = IdentitySpec.model_validate(dict(base, roles=[
        dict(id="owner", tables=[owners.name], key=["owner_id"], cardinality="record")]))
    policy = ComponentPolicy.model_validate(dict(base, rules=[
        dict(id="owner", source=owners.name, kind="primary", role="owner",
             fields=["owner_id"], any_attributes=["label"]),
        dict(id="attachment", source=attach.name, kind="supporting", role="owner",
             fields=["owner_fk"], exact_key=["owner_fk"], any_attributes=["value"],
             all_joins=[["in", [attach.name,"owner_fk"], [owners.name,"owner_id"]]])]))
    primary = tm("owner", "{owner_id}", "label")
    primary["logical_source"] = owners.name
    component = tm("attachment", "{" + key + "}", "value")
    component["logical_source"] = attach.name
    if mode != "disconnected":
        primary["predicate_object_maps"].append({
            "predicate_constant": "urn:test:link", "object_map": {
                "term_type": "iri", "parent_triples_map": "attachment",
                "join_conditions": [{"child": "owner_id", "parent": "owner_fk" if mode == "normal" else "row_id"}]}})
    ir = {"sources":[{"id": path.name,"access":str(path),"format":"csv"}
                     for path in (owners, attach)], "triples_maps":[primary,component]}
    graph = Graph()
    for event in trace(ir):
        graph.add(event.triple)
    return spec, policy, ir, graph


@pytest.mark.parametrize("stage", ["E1", "E2"])
@pytest.mark.parametrize("key,mode,complete,n", [
    ("row_id","normal",True,3), ("owner_fk","normal",True,2),
    ("value","normal",False,0), ("row_id","wrong_join",False,0),
    ("row_id","disconnected",False,0)])
def test_attachment_key_refinement_requires_full_source_owner_and_join(tmp_path, stage, key, mode, complete, n):
    spec, policy, ir, graph = attachment_fixture(tmp_path,key=key,mode=mode)
    keys, edges, evidence = extract_components(spec,policy,tmp_path,ir,
                                               graph=graph if stage == "E2" else None)
    assert evidence["coverage_complete_under_policy"] == complete
    assert len(evidence["supporting_subjects"]) == n
    assert (score_population(keys,edges,evidence)["CN2"]["score"] == 1) == complete
    if complete and key == "row_id":
        decision = next(d for d in evidence["map_diagnostics"] if d["source"] == ["attachments.csv"])
        proof = decision["attachment_key_proofs"]["attachment"]
        assert proof["distinct_component_keys"] == 3 and proof["distinct_owner_keys"] == 2


def test_attachment_semantic_alignment_preserves_granularity(tmp_path):
    from kgc_eval.evaluation.mapping_provenance import catalog, match
    from kgc_eval.evaluation.supporting_alignment import attachment_footprints, extend_attachment_alignment
    def side(key):
        spec, policy, ir, graph = attachment_fixture(tmp_path, key=key)
        _, primary, evidence = extract_components(spec, policy, tmp_path, ir, graph=graph)
        supporting = {(r["iri"], (r["source_id"][0], tuple(r["source_id"][1])))
                      for r in evidence["supporting_correspondence"]}
        cat = catalog(tmp_path, ir, graph)
        return cat, primary, attachment_footprints(spec,policy,cat,supporting)
    c, cp, cf = side("row_id")
    r, rp, rf = side("owner_fk")
    result = extend_attachment_alignment(match(c,r,primary_edges=(cp,rp)),cf,rf,c,r)
    assert result["pairs"]["urn:attachment:3"] == "urn:attachment:B"
    assert "urn:attachment:1" not in result["pairs"]
    assert "urn:attachment:2" not in result["pairs"]
    assert len(result["attachment_alignment"]["different_granularity"]) == 1
    assert result["attachment_alignment"]["different_granularity"][0]["owner"] == ("owner",("A",))
    # Original snapshot discrepancy must not be used as ordinal evidence.
    r["original_rows"]["attachments.csv"] = list(reversed(r["original_rows"]["attachments.csv"]))
    result = extend_attachment_alignment(match(c,r,primary_edges=(cp,rp)),cf,rf,c,r)
    assert not result["attachment_alignment"]["accepted_pairs"]
