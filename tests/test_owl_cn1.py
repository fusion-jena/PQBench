import os
import pytest
from rdflib import Graph, Namespace, RDF, OWL
from kgc_eval.evaluation.owl_cn1 import schema_queries, score_from_queries, evaluate_owl_cn1
from kgc_eval.evaluation.owl_profile import covered_reasoning, validate_profile
from kgc_eval.reasoner import run_robot_reasoner

EX=Namespace("urn:cn1:test:")

def test_schema_queries_separate_property_kinds():
    o=Graph()
    o.add((EX.p,RDF.type,OWL.ObjectProperty))
    o.add((EX.q,RDF.type,OWL.DatatypeProperty))
    rows=schema_queries({"property":[str(EX.p),str(EX.q)]},o)
    assert len(rows)==2
    assert {r[0] for r in rows}=={"schema-object","schema-data"}
    assert score_from_queries({"property":[str(EX.p),str(EX.q)]},rows,[])["micro"]["score"]==1

def test_annotation_property_blocks_strict_cn1():
    o=Graph()
    o.add((EX.p,RDF.type,OWL.AnnotationProperty))
    with pytest.raises(ValueError,match="category"):
        schema_queries({"property":[str(EX.p)]},o)

def test_equivalence_partition_rejects_nontransitive_results():
    used={"class":[str(EX.A),str(EX.B),str(EX.C)]}
    rows=schema_queries(used,Graph())
    idx=next(i for i,r in enumerate(rows) if r[2:4]==(str(EX.A),str(EX.C)))
    with pytest.raises(ValueError,match="Inconsistent"):
        score_from_queries(used,rows,[idx])

@pytest.mark.external
@pytest.mark.skipif(not os.environ.get("KGC_ROBOT_JAR"),reason="Set KGC_ROBOT_JAR")
def test_real_hermit_inferred_schema_equivalence(tmp_path):
    # A and B have equivalent anonymous definitions, but there is no
    # named equivalence or mutual named-subsumption path.
    ontology=Graph().parse(data="""
        @prefix ex: <urn:cn1:test:> .
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        <urn:cn1:ontology> a owl:Ontology .
        ex:C a owl:Class .
        ex:p a owl:ObjectProperty .
        ex:A a owl:Class ; owl:equivalentClass
          [ a owl:Restriction ; owl:onProperty ex:p ; owl:someValuesFrom ex:C ] .
        ex:B a owl:Class ; owl:equivalentClass
          [ a owl:Restriction ; owl:onProperty ex:p ; owl:someValuesFrom ex:C ] .
    """,format="turtle")
    path=tmp_path/"ontology.ttl"
    ontology.serialize(destination=path,format="turtle")
    run=run_robot_reasoner([path],work_dir=tmp_path/"baseline",robot=os.environ["KGC_ROBOT_JAR"],
                           reasoner="HermiT",timeout=120,save_output=False)
    baseline=covered_reasoning(run,validate_profile(run,120))
    assert baseline["CS2"]==1, baseline
    result=evaluate_owl_cn1({"class":[str(EX.A),str(EX.B),str(EX.C)]},{},
                           baseline,run.robot_command,tmp_path/"cn1",120)
    assert result["micro"]["score"]==pytest.approx(2/3)
    assert result["criteria"]["class"]["redundant_equivalence_groups"]==[[str(EX.A),str(EX.B)]]
