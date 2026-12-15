"""SA3 execution verification; real Java test is opt-in via KGC_ROBOT_JAR."""
import os

import pytest
from rdflib import Graph, Namespace, RDF, OWL
from kgc_eval.evaluation.full_semantic import full_graphs
from kgc_eval.evaluation.owl_entailment import query_rows, parse_results, evaluate_owl, sha
from kgc_eval.evaluation.owl_profile import covered_reasoning, validate_profile
from kgc_eval.reasoner import run_robot_reasoner

EX = Namespace("urn:sa3:test:")


def graphs():
    o, p, g = Graph(), Graph(), Graph()
    o.add((EX.ontology, RDF.type, OWL.Ontology))
    for cls in (EX.Trip, EX.Stop):
        o.add((cls, RDF.type, OWL.Class))
    for prop in (EX.visits, EX.visitedBy):
        o.add((prop, RDF.type, OWL.ObjectProperty))
    o.add((EX.visits, OWL.inverseOf, EX.visitedBy))
    o.add((EX.code, RDF.type, OWL.NamedIndividual))
    o.add((EX.code, RDF.type, EX.Stop))
    for graph, trip in ((p, EX.candidate), (g, EX.reference)):
        graph.add((trip, RDF.type, EX.Trip))
    p.add((EX.candidate, EX.visits, EX.code))
    g.add((EX.code, EX.visitedBy, EX.reference))
    # Code is an ontology-defined individual and is a subject on only one
    # side. Use a separate simple inverse-property case for executable test.
    return p,g,o


def test_query_translation_keeps_ontology_object_and_maps_generated_entity():
    p,g,o = graphs()
    g.remove((EX.code, EX.visitedBy, EX.reference))
    g.add((EX.reference, EX.visits, EX.code))
    _,_,scope = full_graphs(p,g,{str(EX.candidate):str(EX.reference)},o)
    rows = query_rows(p,g,o,scope,"candidate")
    obj = next(r for r in rows if r[0] == "object")
    assert obj[4:6] == (str(EX.reference),str(EX.code))


def test_unmatched_generated_identifier_is_fresh_even_if_spelling_matches():
    p,g,o = graphs()
    g = Graph()
    g.add((EX.candidate,RDF.type,EX.Trip))
    _,_,scope = full_graphs(p,g,{},o)
    rows = query_rows(p,g,o,scope,"candidate")
    assert all(r[4] != str(EX.candidate) for r in rows)


@pytest.mark.parametrize("output", [
    "KGC_SA3\tRESULT\t0\t1\n",
    "KGC_SA3\tRESULT\t0\t1\nKGC_SA3\tRESULT\t0\t0\nKGC_SA3\tDONE\t1\n",
    "KGC_SA3\tRESULT\t1\t1\nKGC_SA3\tDONE\t1\n",
])
def test_incomplete_or_duplicate_queries_fail_closed(output):
    with pytest.raises(ValueError):
        parse_results(output,1)


def test_complete_results():
    assert parse_results("KGC_SA3\tRESULT\t0\t1\nKGC_SA3\tRESULT\t1\t0\nKGC_SA3\tDONE\t2\n",2) == {0:1,1:0}


@pytest.mark.external
@pytest.mark.skipif(not os.environ.get("KGC_ROBOT_JAR"), reason="Set KGC_ROBOT_JAR for actual ROBOT/HermiT execution")
def test_real_hermit_directed_entailment(tmp_path):
    p,g,o = graphs()
    # Both graph endpoints have independently established correspondence.
    p.remove((EX.candidate,EX.visits,EX.code))
    g.remove((EX.code,EX.visitedBy,EX.reference))
    p.add((EX.candidateStop,RDF.type,EX.Stop))
    g.add((EX.referenceStop,RDF.type,EX.Stop))
    p.add((EX.candidate,EX.visits,EX.candidateStop))
    g.add((EX.referenceStop,EX.visitedBy,EX.reference))
    # Explicit declarations for named individuals in the ontology would
    # protect their IRIs from renaming. OWLAPI infers their declarations
    # from class assertions; test profile validation of actual input.
    files = {}
    for graph,name in ((o,"ontology"),(p,"candidate"),(g,"reference")):
        files[name] = tmp_path/(name+".ttl")
        graph.serialize(destination=files[name],format="turtle")
    _,_,scope = full_graphs(p,g,{str(EX.candidate):str(EX.reference),
                                str(EX.candidateStop):str(EX.referenceStop)},o)
    scope.update(candidate_graph_sha256=sha(files["candidate"]),
                 reference_graph_sha256=sha(files["reference"]))
    evidence = {}
    for name in ("baseline","candidate","reference"):
        run = run_robot_reasoner([files["ontology"]],work_dir=tmp_path/name,
              data_graph=files.get(name),robot=os.environ["KGC_ROBOT_JAR"],
              reasoner="HermiT",timeout=120,save_output=False)
        evidence[name] = covered_reasoning(run,validate_profile(run,120))
        assert evidence[name]["CS2"] == 1, evidence[name]
    result = evaluate_owl(p,g,o,scope,evidence,tmp_path/"entailment",run.robot_command,120)
    assert result["precision"] == result["recall"] == result["f1"] == 1.0
    assert result["predicted_assertions"] == result["reference_assertions"] == 3
