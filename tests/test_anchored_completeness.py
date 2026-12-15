"""Distinct CM2: source ownership, deduplication and anchored evidence."""
import pytest
from rdflib import Graph, RDF
from kgc_eval.evaluation.assertion_trace import trace
from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.evaluation.combined_completeness import RelationshipPolicy
from kgc_eval.evaluation.anchored_completeness import evaluate_anchored, canonical_source


def test_numeric_normalization_is_exact():
    assert canonical_source("1.00",True)==canonical_source("1",True)
    assert canonical_source("0.000",True)==canonical_source("-0",True)
    assert canonical_source("1.1234567890123456789012345678901",True)!=canonical_source(
        "1.1234567890123456789012345678902",True)
    assert canonical_source("01",False)!=canonical_source("1",False)


def fixture(tmp_path):
    a=tmp_path/"a.csv"
    b=tmp_path/"b.csv"
    a.write_text("row,group,value,b_fk\n1,G,2.0,B\n2,G,2.00,B\n",encoding="utf-8")
    b.write_text("id\nB\n",encoding="utf-8")
    base=dict(schema_version="1.0",dataset_id="test",dataset_version="v1")
    spec=IdentitySpec.model_validate(dict(base,roles=[
        dict(id="record",tables=["a.csv"],key=["row"],cardinality="record"),
        dict(id="group",tables=["a.csv"],key=["group"],cardinality="group"),
        dict(id="b",tables=["b.csv"],key=["id"],cardinality="record")]))
    req=ReferenceRequirements.model_validate(dict(base,status="reviewed",basis_files=["a.csv"],
        references=[dict(source="a.csv",column=c,basis=["test"]) for c in ("value","b_fk")]))
    policy=RelationshipPolicy.model_validate(dict(base,
        relationships=[dict(source="a.csv",column="b_fk",owner="record",target="b")],
        value_owner_by_table={"a.csv":"record"},value_owner_overrides={"a.csv.value":"group"},
        numeric_value_fields=["a.csv.value"]))
    def tm(id,source,template,poms):
        return dict(id=id,logical_source=source,subject_map=dict(term_type="iri",template=template),
                    predicate_object_maps=poms)
    typ=dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))
    value=dict(predicate_constant="urn:value",object_map=dict(term_type="literal",reference="value"))
    link=dict(predicate_constant="urn:link",object_map=dict(term_type="iri",parent_triples_map="b",
              join_conditions=[dict(child="b_fk",parent="id")]))
    maps=[tm("record","a.csv","urn:record:{row}",[typ,link,value]),
          tm("group","a.csv","urn:group:{group}",[typ,value]),
          tm("b","b.csv","urn:b:{id}",[typ])]
    ir=dict(sources=[dict(id=p.name,format="csv",access=str(p)) for p in (a,b)],triples_maps=maps)
    edges={("urn:record:1",("record",("1",))),("urn:record:2",("record",("2",))),
           ("urn:group:G",("group",("G",))),("urn:b:B",("b",("B",)))}
    return spec,req,policy,[a,b],ir,edges


@pytest.mark.parametrize("mode,expected",[
    ("correct",3),("wrong_owner",2),("collision",2),("missing_relation",1)])
def test_distinct_anchored_coverage(tmp_path,mode,expected):
    spec,req,policy,sources,ir,edges=fixture(tmp_path)
    if mode=="wrong_owner":
        ir["triples_maps"][1]["predicate_object_maps"].pop()
    if mode=="collision":
        edges.add(("urn:group:G",("record",("1",))))
    if mode=="missing_relation":
        ir["triples_maps"][0]["predicate_object_maps"].pop(1)
    graph=Graph()
    for event in trace(ir):
        graph.add(event.triple)
    result=evaluate_anchored(spec,req,policy,sources,ir,graph,edges,population_complete=True)
    assert result["required_occurrences"]==4
    assert result["required_units"]==3
    assert result["witnessed_units"]==expected
    assert result["micro"]==pytest.approx(expected/3)
    assert result["unconfirmed_units"]==3-expected
    if mode=="correct":
        # The first recoverable witness is on the wrong record role. The
        # alternative on the correct grouped owner must still earn credit.
        hit=next(w for w in result["witnesses"] if w["unit"][3]=="value")
        assert hit["occurrence_count"]==2
        assert hit["value_witness"]["endpoint"]=="urn:group:G"


@pytest.mark.parametrize("mode,expected",[("inline",2),("supporting",2),("wrong",0)])
def test_attachment_value_owner_without_independent_entity(tmp_path,mode,expected):
    a,b=tmp_path/"codes.csv",tmp_path/"lots.csv"
    a.write_text("lot_fk,code\nL,X\nL,X\n",encoding="utf-8")
    b.write_text("id\nL\n",encoding="utf-8")
    base=dict(schema_version="1.0",dataset_id="test",dataset_version="v1")
    spec=IdentitySpec.model_validate(dict(base,roles=[
        dict(id="lot",tables=["lots.csv"],key=["id"],cardinality="record")]))
    req=ReferenceRequirements.model_validate(dict(base,status="reviewed",basis_files=["codes.csv"],
        references=[dict(source=a.name,column=c,basis=["test"]) for c in ("lot_fk","code")]))
    policy=RelationshipPolicy.model_validate(dict(base,
        relationships=[dict(source=a.name,column="lot_fk",target="lot",kind="attachment")],
        value_owner_by_table={b.name:"lot"}))
    typ=dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))
    code=dict(predicate_constant="urn:code",object_map=dict(term_type="literal",reference="code"))
    link=dict(predicate_constant="urn:link",object_map=dict(term_type="iri",parent_triples_map="lot",
              join_conditions=[dict(child="lot_fk",parent="id")]))
    template="urn:lot:{lot_fk}" if mode=="inline" else "urn:code:{lot_fk}/{code}"
    poms=[code,link] if mode=="supporting" else [code]
    ir=dict(sources=[dict(id=p.name,format="csv",access=str(p)) for p in (a,b)],
        triples_maps=[dict(id="codes",logical_source=a.name,subject_map=dict(term_type="iri",template=template),
                          predicate_object_maps=poms),
                      dict(id="lot",logical_source=b.name,subject_map=dict(term_type="iri",template="urn:lot:{id}"),
                          predicate_object_maps=[typ])])
    graph=Graph()
    for event in trace(ir):
        graph.add(event.triple)
    result=evaluate_anchored(spec,req,policy,[a,b],ir,graph,{("urn:lot:L",("lot",("L",)))},
        supporting={("urn:code:L/X",("lot",("L",)))} if mode=="supporting" else set(),population_complete=True)
    assert result["required_occurrences"]==4
    assert result["required_units"]==2
    assert result["witnessed_units"]==expected
