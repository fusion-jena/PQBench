"""Combined CM2 controls: a literal foreign key is not a relationship."""
import pytest
from rdflib import Graph, RDF
from kgc_eval.evaluation.assertion_trace import trace
from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.evaluation.combined_completeness import RelationshipPolicy, evaluate_combined


@pytest.mark.parametrize("mode,expected", [
    ("direct", 1), ("composed", 1), ("literal_only", 0), ("contradictory", 0),
    ("wrong_column", 0)])
def test_combined_fk_occurrence(tmp_path, mode, expected):
    a = tmp_path / "a.csv"
    b = tmp_path / "b.csv"
    c = tmp_path / "c.csv"
    a.write_text("id,b_fk,c_fk,wrong\nA,B,C,D\n", encoding="utf-8")
    b.write_text("id,c_fk\nB," + ("D" if mode == "contradictory" else "C") + "\n", encoding="utf-8")
    c.write_text("id\nC\nD\n", encoding="utf-8")
    base = dict(schema_version="1.0", dataset_id="test", dataset_version="v1")
    spec = IdentitySpec.model_validate(dict(base, roles=[
        dict(id=x, tables=[x+".csv"], key=["id"], cardinality="record")
        for x in ("a","b","c")]))
    fields = [("a.csv","id"),("a.csv","b_fk"),("a.csv","c_fk"),("b.csv","c_fk")]
    requirements = ReferenceRequirements.model_validate(dict(base, status="reviewed",
        basis_files=["a.csv"], references=[dict(source=s,column=k,basis=["test"]) for s,k in fields]))
    policy = RelationshipPolicy.model_validate(dict(base, relationships=[
        dict(source="a.csv",column="b_fk",owner="a",target="b"),
        dict(source="a.csv",column="c_fk",owner="a",target="c"),
        dict(source="b.csv",column="c_fk",owner="b",target="c")]))
    def tm(x):
        return dict(id=x,logical_source=x+".csv",subject_map=dict(term_type="iri",template="urn:"+x+":{id}"),
            predicate_object_maps=[dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))])
    maps = {x:tm(x) for x in ("a","b","c")}
    def link(x,y,f):
        maps[x]["predicate_object_maps"].append(dict(predicate_constant="urn:link",
            object_map=dict(term_type="iri",parent_triples_map=y,join_conditions=[dict(child=f,parent="id")])))
    link("a","b","b_fk")
    if mode != "literal_only":
        link("b","c","c_fk")
    if mode == "direct":
        link("a","c","c_fk")
    if mode == "wrong_column":
        maps["a"]["predicate_object_maps"].pop()
        link("a","c","wrong")
    maps["a"]["predicate_object_maps"].append(dict(predicate_constant="urn:copied",
        object_map=dict(term_type="literal",reference="c_fk")))
    ir = dict(sources=[dict(id=p.name,format="csv",access=str(p)) for p in (a,b,c)],triples_maps=list(maps.values()))
    graph = Graph()
    for event in trace(ir):
        graph.add(event.triple)
    edges = {("urn:a:A",("a",("A",))),("urn:b:B",("b",("B",))),
        ("urn:c:C",("c",("C",))),("urn:c:D",("c",("D",)))}
    result = evaluate_combined(spec,requirements,policy,[a,b,c],ir,graph,edges)
    field = next(x for x in result["per_reference"] if x["source"]=="a.csv" and x["column"]=="c_fk")
    assert field["witnessed"] == expected
    assert result["required_units"] == 4
    if mode == "composed":
        witness = next(x for x in result["witnesses"] if x["source"]=="a.csv" and x["column"]=="c_fk")
        assert witness["method"] == "verified_composed_fk"
        assert len(witness["path"]) == 2
        assert result["micro"] == 1


@pytest.mark.parametrize("witnessed,population_complete,limited,status", [
    (4,True,False,"computed"),
    (2,True,False,"computed"),
    (0,True,False,"computed"),
    (2,False,False,"partial"),
    (2,True,True,"partial"),
])
def test_occurrence_reporting_not_conditioned_on_perfect_score(tmp_path,witnessed,population_complete,limited,status):
    from types import SimpleNamespace
    from kgc_eval.benchmark_cells import report_combined
    from kgc_eval.evaluation.combined_completeness import occurrence_coverage
    report=SimpleNamespace(metrics=[],modules={"E2":SimpleNamespace(artifacts=[])})
    combined={"micro":witnessed/4,"macro":witnessed/4,
              "required_units":4,"witnessed_units":witnessed,
              "unconfirmed_units":4-witnessed,
              "unconfirmed_reasons":{"search_limit" if limited else "no_supported_path":4-witnessed},
              "audit":{"support_sets_equal":True},
              "occurrence_coverage":occurrence_coverage(4,witnessed)}
    report_combined(report,tmp_path,combined,population_complete=population_complete)
    metrics={m.variant:m for m in report.metrics}
    assert metrics["combined_micro"].status==status
    assert metrics["combined_micro"].value==witnessed/4
    assert metrics["combined_macro"].status==status
    assert metrics["default"].status=="blocked" and metrics["default"].value is None
    assert combined["occurrence_coverage"]["unconfirmed"]==4-witnessed
    assert combined["manuscript_cm2_status"]=="blocked"


def test_empty_occurrence_inventory_undefined(tmp_path):
    from types import SimpleNamespace
    from kgc_eval.benchmark_cells import report_combined
    from kgc_eval.evaluation.combined_completeness import occurrence_coverage
    report=SimpleNamespace(metrics=[],modules={"E2":SimpleNamespace(artifacts=[])})
    combined={"micro":None,"macro":None,"required_units":0,"witnessed_units":0,
              "unconfirmed_units":0,"unconfirmed_reasons":{},
              "audit":{"support_sets_equal":True},"occurrence_coverage":occurrence_coverage(0,0)}
    report_combined(report,tmp_path,combined,population_complete=True)
    assert next(m for m in report.metrics if m.variant=="combined_micro").status=="undefined"
    assert combined["occurrence_coverage"]["witness_fraction"] is None


def test_composed_search_limit_is_not_hidden():
    from types import SimpleNamespace
    from kgc_eval.evaluation.combined_completeness import entity_path
    roles={"a":SimpleNamespace(id="a",key=["id"],allow_blank=[])}
    rel=SimpleNamespace(owner="a",target="c",source="a.csv",column="c_fk")
    first=SimpleNamespace(source="a.csv",column="b_fk",target="b")
    second=SimpleNamespace(source="b.csv",column="c_fk")
    class Search:
        anchors={("b",("B",)):{"urn:b"}}
        def find(self,unit,**kwargs):
            if unit[1]=="c_fk" and unit[0]=="a.csv":
                return None,"no_supported_path"
            if unit[1]=="b_fk":
                return [{"event":1}],None
            return None,"search_limit"
    assert entity_path(Search(),rel,{"id":"A","b_fk":"B","c_fk":"C"},
                       roles,[(first,second,{})])==(None,"search_limit",None)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("mode,expected", [("equal",2),("hidden_difference",0),
                                           ("blank",0),("literal_only",0)])
def test_snapshot_equivalent_fk_completeness(tmp_path, reverse, mode, expected):
    from kgc_eval.evaluation.anchored_completeness import evaluate_anchored
    a,b=tmp_path/"a.csv",tmp_path/"b.csv"
    # Both owners have valid original target keys. A difference on the
    # second source row invalidates substitution even for the first row.
    substitute = {"hidden_difference":"X","blank":""}.get(mode,"B")
    a.write_text("id,fk,alias\n1,A,A\n2,B,"+substitute+"\n",encoding="utf-8")
    b.write_text("id\nA\nB\nX\n",encoding="utf-8")
    base=dict(schema_version="1.0",dataset_id="test",dataset_version="v1")
    spec=IdentitySpec.model_validate(dict(base,roles=[
        dict(id=x,tables=[x+".csv"],key=["id"],cardinality="record") for x in ("a","b")]))
    req=ReferenceRequirements.model_validate(dict(base,status="reviewed",basis_files=["a.csv"],
        references=[dict(source="a.csv",column="fk",basis=["test"])]))
    policy=RelationshipPolicy.model_validate(dict(base,relationships=[
        dict(source="a.csv",column="fk",owner="a",target="b")],
        value_owner_by_table={"a.csv":"a","b.csv":"b"}))
    def tm(x):
        return dict(id=x,logical_source=x+".csv",subject_map=dict(term_type="iri",template="urn:"+x+":{id}"),
          predicate_object_maps=[dict(predicate_constant=str(RDF.type),object_map=dict(term_type="iri",constant="urn:Class"))])
    maps={x:tm(x) for x in ("a","b")}
    child,parent=("b","a") if reverse else ("a","b")
    first,second=("id","alias") if reverse else ("alias","id")
    if mode!="literal_only":
        maps[child]["predicate_object_maps"].append(dict(predicate_constant="urn:link",
            object_map=dict(term_type="iri",parent_triples_map=parent,join_conditions=[dict(child=first,parent=second)])))
    maps["a"]["predicate_object_maps"].append(dict(predicate_constant="urn:copied",
          object_map=dict(term_type="literal",reference="fk")))
    ir=dict(sources=[dict(id=p.name,format="csv",access=str(p)) for p in (a,b)],triples_maps=list(maps.values()))
    graph=Graph()
    for event in trace(ir):
        graph.add(event.triple)
    edges={(f"urn:{x}:{i}",(x,(i,))) for x,ids in (("a",("1","2")),("b",("A","B","X"))) for i in ids}
    result=evaluate_combined(spec,req,policy,[a,b],ir,graph,edges)
    assert result["required_units"]==2 and result["witnessed_units"]==expected
    anchored=evaluate_anchored(spec,req,policy,[a,b],ir,graph,edges,population_complete=True)
    assert anchored["required_units"]==2 and anchored["witnessed_units"]==expected
    if expected:
        for w in result["witnesses"]:
            assert w["method"]=="snapshot_equivalent_fk"
            step,=w["path"]
            assert step["source_constraint"]=="snapshot_equivalent_foreign_key"
            proof=step["column_equivalence"]
            assert proof["checked_rows"]==2 and proof["mapped_column"]=="alias"
            assert proof["annotated_column"]=="fk"
