from pathlib import Path
import pytest
import json
from types import SimpleNamespace

from rdflib import Graph, RDF
from kgc_eval.evaluation.assertion_trace import trace
from kgc_eval.evaluation.relationship_paths import evaluate_paths
from kgc_eval.evaluation.source_identity import records

ROOT=Path(__file__).resolve().parents[1]


def test_source_constrained_paths(tmp_path):
    a,b=tmp_path/"trips.csv",tmp_path/"routes.csv"
    a.write_text("id,fk,wrong\nT1,R1,R2\nT2,R2,R1\n",encoding="utf-8")
    b.write_text("id\nR1\nR2\n",encoding="utf-8")
    roles={"trip":SimpleNamespace(tables=[a.name],key=["id"],cardinality="record"),
           "route":SimpleNamespace(tables=[b.name],key=["id"],cardinality="record")}
    units={(a.name,"fk",("trip",("T1",)),"relation",("route",("R1",))),
           (a.name,"fk",("trip",("T2",)),"relation",("route",("R2",)))}
    edges={(f"urn:trip:{t}",("trip",(t,))) for t in ("T1","T2")} | {
           (f"urn:route:{r}",("route",(r,))) for r in ("R1","R2")}
    def tm(name,source,template):
        return {"id":name,"logical_source":source,
                "subject_map":{"term_type":"iri","template":template},
                "predicate_object_maps":[{"predicate_constant":str(RDF.type),
                     "object_map":{"term_type":"iri","constant":"urn:Class"}}]}
    def join(m,parent,child,target="id"):
        m["predicate_object_maps"].append({"predicate_constant":"urn:link",
            "object_map":{"term_type":"iri","parent_triples_map":parent,
                          "join_conditions":[{"child":child,"parent":target}]}})
    def evaluate(mode):
        trip=tm("trip",a.name,"urn:trip:{id}")
        route=tm("route",b.name,"urn:route:{id}")
        assignment=tm("assignment",a.name,"urn:assignment:{id}")
        maps=[trip,route]
        if mode=="direct":
            join(trip,"route","fk")
        elif mode=="reverse":
            join(route,"trip","id","fk")
        elif mode=="indirect":
            join(trip,"assignment","id")
            join(assignment,"route","fk")
            maps.append(assignment)
        elif mode=="wrong":
            join(trip,"assignment","id")
            join(assignment,"route","wrong")
            maps.append(assignment)
        elif mode=="shortcut":
            # Wrong source column even when it happens to reach the
            # required target after a detour through another route.
            join(trip,"route","wrong")
            join(route,"trip","id","wrong")
        elif mode=="wrong_context":
            join(trip,"assignment","wrong","fk")
            join(assignment,"route","wrong")
            maps.append(assignment)
        ir={"sources":[{"id":p.name,"format":"csv","access":str(p)} for p in (a,b)],
            "triples_maps":maps}
        graph=Graph()
        for event in trace(ir):
            graph.add(event.triple)
        return evaluate_paths(units,{p.name:records(p) for p in (a,b)},roles,ir,graph,edges)
    for mode,length in (("direct",1),("reverse",1),("indirect",2)):
        result=evaluate(mode)
        assert result["micro"]==result["macro"]==1
        assert result["path_lengths"]=={length:2}
    for mode in ("wrong","shortcut","wrong_context"):
        assert evaluate(mode)["witnessed_units"]==0


@pytest.mark.integration
def test_integrated_relationship_control(compact_control):
    out, report = compact_control
    result=json.loads((out/"run/evaluation/E2/cm2_relationship_paths.json").read_text(encoding="utf-8"))
    assert result["audit"]["support_sets_equal"]
    assert result["required_units"]==1211
    assert result["unconfirmed_reasons"]=={"no_supported_path":31,"unresolved_endpoint":1180}
    assert result["witnessed_units"]==0
    assert any(m.metric_id=="CM2" and m.variant=="relationships_path_micro" for m in report.metrics)


    assert next(m for m in report.metrics if m.metric_id=="CM2" and
                m.stage=="E2" and m.variant=="default").status=="blocked"




def test_context_conflict_removes_primary_anchor():
    from kgc_eval.evaluation.relationship_paths import WitnessGraph
    a=("a",("1",))
    b=("b",("2",))
    wg=WitnessGraph([],{}, {}, {("urn:a",a),("urn:b",b)}, {},
                    context_edges={("urn:a",b)})
    assert wg.find(("a.csv","fk",a,"relation",b))==(None,"unresolved_endpoint")


def test_inverse_fk_subject_projection(tmp_path):
    """An actual inverse edge plus FK-derived subject is not a literal FK."""
    owner_path, target_path = tmp_path / "child.csv", tmp_path / "parent.csv"
    # The unrelated column deliberately has the same value as the true FK.
    owner_path.write_text("id,fk,other,wrong_key\nC,P,P,C\n", encoding="utf-8")
    target_path.write_text("id\nP\n", encoding="utf-8")
    roles = {
        "child": SimpleNamespace(tables=[owner_path.name], key=["id"], cardinality="record"),
        "parent": SimpleNamespace(tables=[target_path.name], key=["id"], cardinality="record"),
    }
    owner, target = ("child", ("C",)), ("parent", ("P",))
    unit = (owner_path.name, "fk", owner, "relation", target)
    raw = {p.name: records(p) for p in (owner_path, target_path)}

    def tm(name, source, template):
        return dict(id=name, logical_source=source,
                    subject_map=dict(term_type="iri", template=template),
                    predicate_object_maps=[dict(predicate_constant=str(RDF.type),
                        object_map=dict(term_type="iri", constant="urn:Class"))])

    def evaluate(projected="fk", join_field="id", parent_anchor=True, conflict=False):
        child = tm("child", owner_path.name, "urn:child:{id}")
        parent = tm("parent", target_path.name, "urn:parent:{id}")
        inverse = tm("inverse", owner_path.name, "urn:parent:{" + projected + "}")
        inverse["predicate_object_maps"].append(dict(predicate_constant="urn:link",
            object_map=dict(term_type="iri", parent_triples_map="child",
                            join_conditions=[dict(child=join_field, parent="id")])))
        ir = dict(sources=[dict(id=p.name, format="csv", access=str(p))
                           for p in (owner_path, target_path)],
                  triples_maps=[child, parent, inverse])
        events = trace(ir)
        graph = Graph()
        for event in events:
            graph.add(event.triple)
        correspondence = {("urn:child:C", owner)}
        if parent_anchor:
            correspondence.add(("urn:parent:P", target))
        if conflict:
            correspondence.add(("urn:parent:P", owner))
        result = evaluate_paths({unit}, raw, roles, ir, graph, correspondence)
        return result

    result = evaluate()
    assert result["witnessed_units"] == 1
    assert result["witnesses"][0]["path"][0]["source_constraint"] == "projected_foreign_key"
    assert result["witnesses"][0]["path"][0]["direction"] == "reverse"
    assert evaluate(projected="other")["witnessed_units"] == 0
    assert evaluate(join_field="wrong_key")["witnessed_units"] == 0
    assert evaluate(parent_anchor=False)["witnessed_units"] == 0
    assert evaluate(conflict=True)["witnessed_units"] == 0
