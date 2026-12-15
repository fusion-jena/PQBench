"""Shared source-constrained bridge alignment controls, no ontology labels."""
from rdflib import Graph, RDF
import pytest
from kgc_eval.evaluation.assertion_trace import trace
from kgc_eval.evaluation.mapping_provenance import catalog, match
from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.combined_completeness import RelationshipPolicy
from kgc_eval.evaluation.supporting_alignment import bridge_catalog, extend_alignment


@pytest.mark.parametrize("mode,expected", [("bijective",1),("nonbijective",0),("wrong_join",0),("extra_neighbor",0)])
def test_cross_table_bridge(tmp_path, mode, expected):
    a,b=tmp_path/"a.csv",tmp_path/"b.csv"
    a.write_text("id,fk,wrong\nA,B,C\n"+("D,B,C\n" if mode=="nonbijective" else ""),encoding="utf-8")
    b.write_text("id\nB\n"+("C\n" if mode=="wrong_join" else ""),encoding="utf-8")
    base=dict(schema_version="1.0",dataset_id="test",dataset_version="v1")
    spec=IdentitySpec.model_validate(dict(base,roles=[
        dict(id=x,tables=[x+".csv"],key=["id"],cardinality="record") for x in ("a","b")]))
    policy=RelationshipPolicy.model_validate(dict(base,relationships=[
        dict(source="a.csv",column="fk",owner="a",target="b")]))
    def side(origin):
        def tm(name,source):
            return dict(id=name,logical_source=source+".csv",subject_map=dict(term_type="iri",template="urn:"+origin+":"+name+":{id}"),
                predicate_object_maps=[dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))])
        maps={x:tm(x,x) for x in ("a","b")}
        maps["bridge"]=tm("bridge",origin)
        def join(x,y,child,parent):
            maps[x]["predicate_object_maps"].append(dict(predicate_constant="urn:link",
                object_map=dict(term_type="iri",parent_triples_map=y,join_conditions=[dict(child=child,parent=parent)])))
        if origin=="a":
            join("a","bridge","id","id")
            join("bridge","b","fk","id")
        else:
            join("a","bridge","wrong" if mode=="wrong_join" else "fk","id")
            join("bridge","b","id","id")
        if mode=="extra_neighbor" and origin=="b":
            maps["bridge"]["predicate_object_maps"].append(dict(predicate_constant="urn:extra",
                object_map=dict(term_type="iri",constant="urn:extra")))
        ir=dict(sources=[dict(id=p.name,format="csv",access=str(p)) for p in (a,b)],triples_maps=list(maps.values()))
        graph=Graph()
        for event in trace(ir): graph.add(event.triple)
        cat=catalog(tmp_path,ir,graph)
        primary={(f"urn:{origin}:a:A",("a",("A",))),(f"urn:{origin}:b:B",("b",("B",)))}
        support={(f"urn:{origin}:bridge:"+("A" if origin=="a" else "B"),
                  (origin,("A" if origin=="a" else "B",)))}
        return cat,primary,bridge_catalog(spec,policy,tmp_path,ir,graph,primary,support,cat)
    c,cp,cb=side("b")
    r,rp,rb=side("a")
    result=extend_alignment(match(c,r,primary_edges=(cp,rp)),cb,rb,c,r)
    assert len(result["supporting_alignment"]["accepted_pairs"])==expected
    if expected:
        assert result["pairs"]["urn:b:bridge:B"]=="urn:a:bridge:A"


@pytest.mark.parametrize("mode,expected", [("chain",2),("duplicate",0),("wrong_join",0)])
def test_same_owner_chain_alignment(tmp_path, mode, expected):
    from kgc_eval.evaluation.supporting_alignment import same_owner_components, extend_same_owner_alignment
    path = tmp_path / "records.csv"
    path.write_text("id,other,label\nA,A,x\n", encoding="utf-8")
    spec = IdentitySpec.model_validate(dict(schema_version="1.0",dataset_id="test",dataset_version="v1",
        roles=[dict(id="record",tables=[path.name],key=["id"],cardinality="record")]))
    owner = ("record", ("A",))
    def side(prefix, candidate):
        def tm(name):
            return dict(id=name,logical_source=path.name,subject_map=dict(term_type="iri",template=f"urn:{prefix}:{name}:{{id}}"),
                predicate_object_maps=[dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))])
        names = ["primary","first","second"]
        if candidate and mode=="duplicate":
            names.append("duplicate")
        maps = {n:tm(n) for n in names}
        def join(a,b,key="id"):
            maps[a]["predicate_object_maps"].append(dict(predicate_constant="urn:link",
                object_map=dict(term_type="iri",parent_triples_map=b,join_conditions=[dict(child=key,parent="id")])))
        maps["primary"]["predicate_object_maps"].append(dict(predicate_constant="urn:label",
            object_map=dict(term_type="literal",reference="label")))
        join("primary","first","other" if candidate and mode=="wrong_join" else "id")
        join("first","second")
        if "duplicate" in maps:
            join("primary","duplicate")
        ir=dict(sources=[dict(id=path.name,format="csv",access=str(path))],triples_maps=list(maps.values()))
        graph=Graph()
        for event in trace(ir): graph.add(event.triple)
        cat=catalog(tmp_path,ir,graph)
        primary={(f"urn:{prefix}:primary:A",owner)}
        support={(f"urn:{prefix}:{n}:A",owner) for n in names if n!="primary"}
        components=same_owner_components(spec,tmp_path,ir,graph,primary,support,cat)
        return cat,primary,components
    c,cp,cc=side("candidate",True)
    r,rp,rc=side("reference",False)
    pair={next(iter(cp))[0]:next(iter(rp))[0]}
    result=dict(pairs=pair,proposed_pairs=list(pair.items()),
        unresolved_candidate_subjects=sorted(c["observed"]-pair.keys()),
        unresolved_reference_subjects=sorted(r["observed"]-set(pair.values())))
    result=extend_same_owner_alignment(result,cc,rc,c,r)
    assert len(result["same_owner_alignment"]["accepted_pairs"])==expected
    if expected:
        assert len(result["same_owner_alignment"]["rounds"])==2
        assert result["pairs"]["urn:candidate:second:A"]=="urn:reference:second:A"
