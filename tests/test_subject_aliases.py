"""Foreign-key identity evidence must not fabricate relations."""
import pytest
from rdflib import Graph, RDF, URIRef

from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.subject_aliases import subject_aliases
from kgc_eval.evaluation.population import extract_population, score_population
from kgc_eval.evaluation.candidate_identity import extract
from kgc_eval.evaluation.mapping_provenance import catalog

STOP = URIRef("urn:Stop")
STATION = URIRef("urn:Station")
PARENT = URIRef("urn:parentStation")


def fixture(tmp_path):
    source = tmp_path / "stops.csv"
    source.write_text("stop_id,parent_station\nS,\nA,S\nB,S\n", encoding="utf-8")
    spec = IdentitySpec.model_validate({
        "schema_version": "1.0", "dataset_id": "test", "dataset_version": "v1",
        "roles": [{"id": "location", "tables": ["stops.csv"],
                   "key": ["stop_id"], "cardinality": "record"}]})
    def tm(name, field, cls):
        return {"id": name, "logical_source": source.name,
                "subject_map": {"term_type": "iri", "template": "urn:loc:{" + field + "}"},
                "predicate_object_maps": [{"predicate_constant": str(RDF.type),
                    "object_map": {"term_type": "iri", "constant": str(cls)}}]}
    ir = {"sources": [{"id": source.name, "access": str(source)}],
          "triples_maps": [tm("stop", "stop_id", STOP), tm("station", "parent_station", STATION)]}
    graph = Graph()
    for value in ("S", "A", "B"):
        graph.add((URIRef("urn:loc:" + value), RDF.type, STOP))
    graph.add((URIRef("urn:loc:S"), RDF.type, STATION))
    return spec, ir, graph


def test_alias_keeps_identity_and_types_without_inventing_relationship(tmp_path):
    spec, ir, graph = fixture(tmp_path)
    proof = subject_aliases(spec, tmp_path, ir, graph=graph)
    assert proof["station"]["values"] == {"S": "urn:loc:S"}
    for materialized in (None, graph):
        keys, edges, evidence = extract_population(spec, tmp_path, ir, graph=materialized)
        assert len(edges) == 3
        assert score_population(keys, edges, evidence)["CN3"]["score"] == 1
    _, edges, evidence = extract(spec, tmp_path, ir, graph)
    assert len(edges) == 3
    assert not evidence["colliding_subjects"]
    assert not evidence["unresolved_subjects"]
    cat = catalog(tmp_path, ir, graph, identity_spec=spec)
    assert len(cat["patterns"]) == 1
    assert cat["patterns"][0]["classes"] == {str(STOP), str(STATION)}
    assert not cat["unresolved"]
    assert not list(graph.triples((None, PARENT, None)))


@pytest.mark.parametrize("failure", ["wrong_template", "missing_type", "dangling", "non_type"])
def test_alias_fails_closed(tmp_path, failure):
    spec, ir, graph = fixture(tmp_path)
    alias = ir["triples_maps"][1]
    if failure == "wrong_template":
        alias["subject_map"]["template"] = "urn:other:{parent_station}"
    elif failure == "missing_type":
        graph.remove((URIRef("urn:loc:S"), RDF.type, STATION))
    elif failure == "dangling":
        (tmp_path / "stops.csv").write_text("stop_id,parent_station\nS,\nA,X\nB,S\n")
    else:
        alias["predicate_object_maps"].append({
            "predicate_constant": str(PARENT),
            "object_map": {"term_type": "iri", "constant": "urn:loc:S"}})
    assert not subject_aliases(spec, tmp_path, ir, graph=graph)


def test_undeclared_foreign_key_is_not_identity_proof(tmp_path):
    spec, ir, graph = fixture(tmp_path)
    assert not subject_aliases(spec, tmp_path, ir, graph=graph, foreign_keys={})


def with_identifier_literals(ir, graph):
    from rdflib import Literal
    from rdflib.namespace import XSD
    pred = URIRef("urn:identifier")
    for tm, field in zip(ir["triples_maps"], ("stop_id", "parent_station")):
        tm["predicate_object_maps"].append({
            "predicate_constant": str(pred),
            "object_map": {"term_type": "literal", "reference": field,
                           "datatype": str(XSD.string)}})
    for value in ("S", "A", "B"):
        graph.add((URIRef("urn:loc:" + value), pred, Literal(value, datatype=XSD.string)))
    return pred


def test_repeated_target_identifier_and_broken_join(tmp_path):
    spec, ir, graph = fixture(tmp_path)
    pred = with_identifier_literals(ir, graph)
    # Match the real candidate: this join looks up the station record,
    # whose parent_station is blank, so no parent edge is emitted.
    ir["triples_maps"][0]["predicate_object_maps"].append({
        "predicate_constant": str(PARENT),
        "object_map": {"term_type": "iri", "parent_triples_map": "station",
                       "join_conditions": [{"child": "parent_station", "parent": "stop_id"}]}})
    proof = subject_aliases(spec, tmp_path, ir, graph=graph)
    assert proof["station"]["repeated_identifier_literals"][0]["predicate"] == str(pred)
    for materialized in (None, graph):
        keys, edges, evidence = extract_population(spec, tmp_path, ir, graph=materialized)
        metrics = score_population(keys, edges, evidence)
        assert metrics["CN2"]["score"] == metrics["CN3"]["score"] == 1
        assert edges == {("urn:loc:" + v, ("location", (v,))) for v in ("S", "A", "B")}
    _, edges, evidence = extract(spec, tmp_path, ir, graph)
    assert len(edges) == 3 and not evidence["unresolved_subjects"]
    cat = catalog(tmp_path, ir, graph, identity_spec=spec)
    assert not cat["errors"] and not cat["unresolved"]
    pattern, = cat["patterns"]
    assert pattern["classes"] == {str(STOP), str(STATION)}
    assert (("stops.csv", "parent_station")) not in pattern["attributes"]
    assert not pattern["joins"]
    assert not list(graph.triples((None, PARENT, None)))


@pytest.mark.parametrize("failure", [
    "other_predicate", "child_key", "different_datatype", "missing_graph_literal",
    "no_anchor_identifier", "transformation", "language",
])
def test_identifier_alias_fails_closed(tmp_path, failure):
    spec, ir, graph = fixture(tmp_path)
    pred = with_identifier_literals(ir, graph)
    anchor, alias = ir["triples_maps"]
    pom = alias["predicate_object_maps"][-1]
    obj = pom["object_map"]
    if failure == "other_predicate":
        pom["predicate_constant"] = "urn:other"
    elif failure == "child_key":
        obj["reference"] = "stop_id"
    elif failure == "different_datatype":
        obj["datatype"] = "http://www.w3.org/2001/XMLSchema#integer"
    elif failure == "missing_graph_literal":
        graph.remove((URIRef("urn:loc:S"), pred, None))
    elif failure == "no_anchor_identifier":
        anchor["predicate_object_maps"].pop()
    elif failure == "transformation":
        obj["function_execution"] = {"function": "unsupported"}
    else:
        obj["language"] = "en"
    assert not subject_aliases(spec, tmp_path, ir, graph=graph)
