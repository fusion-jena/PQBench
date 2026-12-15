"""Mixed calendar joins must use observed RDF keys, not source answer substitution."""
import csv
from datetime import date
from pathlib import Path
import pytest
from rdflib import Graph, URIRef, Literal, RDF, XSD
from kgc_eval import cq_q11_service as q11, cq_month_exceptions as month
from kgc_eval import cq_shared as shared, cq_provenance as prov
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOT = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"
BASE = "https://example.org/"
def u(s):
    return URIRef(BASE+s)

def fixture(tmp_path, missing=False):
    fields = ["Data Reference","Ontology Property","Entity Class","Related Entity Class",
              "Subject Generation","Join","Datatype","Language Annotations","Function Name",
              "Function Output","Object Term Type"]
    rows = []
    def add(file,col,cls,template,pred,dt="",related="",join=""):
        rows.append(dict(zip(fields,[file+" "+col,BASE+pred,BASE+cls,BASE+related if related else "",
          BASE+template,join,dt,"","","",""])))
    add("trips.csv","trip_id","Trip","trip/{trip_id}","id","xsd:string")
    add("trips.csv","service_id","Trip","trip/{trip_id}","service",related="Calendar",
        join="trips.csv service_id = calendar.csv service_id")
    add("trips.csv","route_id","Trip","trip/{trip_id}","route",related="Route",
        join="trips.csv route_id = routes.csv route_id")
    add("routes.csv","route_id","Route","route/{route_id}","id","xsd:string")
    add("calendar.csv","service_id","Calendar","calendar/{service_id}","key","xsd:string")
    for field in ("start_date","end_date"):
        add("calendar.csv",field,"Calendar","calendar/{service_id}",field,"xsd:date")
    for field in q11.WEEKDAYS:
        add("calendar.csv",field,"Calendar","calendar/{service_id}",field,"xsd:string")
    if not missing:
        add("calendar_dates.csv","service_id","Exception","exception/{service_id}_{date}","foreignKey","xsd:string")
    add("calendar_dates.csv","date","Exception","exception/{service_id}_{date}","date","xsd:date")
    add("calendar_dates.csv","exception_type","Exception","exception/{service_id}_{date}","flag")
    rows[-1]["Function Name"]="kgc:enumIRI"
    rows[-1]["Function Output"]='{"1":"https://example.org/add","2":"https://example.org/remove"}'
    rows[-1]["Object Term Type"]="rr:IRI"
    mapping=tmp_path/"mapping.csv"
    with mapping.open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    prefixes=tmp_path/"prefixes.ttl"
    prefixes.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n",encoding="utf-8")
    g=Graph()
    for key in ("A","B","C"):
        t,c=u("trip/"+key),u("calendar/"+key)
        g.add((t,RDF.type,u("Trip"))); g.add((c,RDF.type,u("Calendar")))
        g.add((t,u("service"),c)); g.add((t,u("route"),u("route/R")))
        g.add((c,u("key"),Literal(key,datatype=XSD.string)))
        g.add((c,u("start_date"),Literal("2017-01-01",datatype=XSD.date)))
        g.add((c,u("end_date"),Literal("2017-12-31",datatype=XSD.date)))
        g.add((c,u("tuesday"),Literal("0" if key=="A" else "1",datatype=XSD.string)))
    g.add((u("route/R"),RDF.type,u("Route")))
    for key,flag in (("A","add"),("B","remove"),("D","remove")):
        e=u("exception/"+key+"_2017-08-15")
        g.add((e,RDF.type,u("Exception")))
        g.add((e,u("foreignKey"),Literal(key,datatype=XSD.string)))
        g.add((e,u("date"),Literal("2017-08-15",datatype=XSD.date)))
        g.add((e,u("flag"),u(flag)))
    graph=tmp_path/"graph.ttl"; g.serialize(destination=graph,format="turtle")
    return mapping,prefixes,graph

@pytest.mark.integration
def test_q11_mixed_override_and_actual_key_change(tmp_path):
    mapping,prefixes,graph=fixture(tmp_path)
    requested=date(2017,8,15)
    plan=q11.build_provenance_plan(q11.annotation(ANNOT),mapping,prefixes,requested=requested)
    assert plan["mixed_exception_path"]
    tree=q11.build_query_ir(plan,requested)
    trips=[{"trip_id":k} for k in ("A","B","C")]
    lookup={str(u("trip/"+k)):(k,) for k in ("A","B","C")}
    def check(expected):
        result=execute_query_ir(graph,tree,{"trip":lookup},timeout_seconds=30)
        assert result["status"]=="ok",result
        assert set(result["rows"])==expected
        indexed,_=q11.evaluate_candidate(plan,graph,trips,requested)
        assert set(indexed)==expected
    check({(("A",),),(("C",),)})
    g=Graph().parse(graph,format="turtle")
    g.set((u("exception/B_2017-08-15"),u("foreignKey"),Literal("C",datatype=XSD.string)))
    g.serialize(destination=graph,format="turtle")
    check({(("A",),),(("B",),)})

@pytest.mark.integration
def test_q16_mixed_query_uses_two_graph_witnesses(tmp_path):
    mapping,prefixes,graph=fixture(tmp_path)
    adapted,plan,tree,info=month.build_plan(month.question(),mapping,prefixes,None,"2017-08")
    assert info["source_join_mode"]=="mixed"
    assert len(plan["mixed_join_proofs"])==1
    assert len(plan["mixed_join_proofs"][0]["required_mapping_lines"])==3
    lookups={"route":{str(u("route/R")):("R",)},
             "service":{str(u("calendar/"+k)):(k,) for k in ("A","B","C")},
             "change":{str(u("exception/"+k+"_2017-08-15")):(k,"2017-08-15") for k in ("A","B","D")}}
    def run():
        result=execute_query_ir(graph,tree,lookups,value_lookups={"change_type":{str(u("add")):"1",str(u("remove")):"2"}},timeout_seconds=30)
        assert result["status"]=="ok",result
        return {(r[1],r[3]) for r in result["rows"]}
    assert run()=={(("A",),"1"),(("B",),"2")}
    g=Graph().parse(graph,format="turtle")
    g.remove((u("calendar/B"),u("key"),None))
    g.serialize(destination=graph,format="turtle")
    assert run()=={(("A",),"1")}

@pytest.mark.integration
def test_missing_literal_mapping_blocks_both_planners(tmp_path):
    mapping,prefixes,_=fixture(tmp_path,missing=True)
    with pytest.raises(q11.UnsupportedQ11):
        q11.build_provenance_plan(q11.annotation(ANNOT),mapping,prefixes,requested=date(2017,8,15))
    with pytest.raises(prov.MatchingFailure):
        month.build_plan(month.question(),mapping,prefixes,None,"2017-08")


def shared_template_fixture(tmp_path, mutation=None):
    """Independent synthetic service representation, no candidate-derived gold."""
    mapping, prefixes, graph = fixture(tmp_path)
    with mapping.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    # Separate the service resource from its regular calendar rule, and
    # mint a second mapping for that very same service IRI from exceptions.
    service = BASE + "service/{service_id}"
    for row in rows:
        if row["Data Reference"] == "trips.csv service_id":
            row["Related Entity Class"] = BASE + "Service"
        if row["Data Reference"] == "calendar.csv service_id":
            row["Entity Class"] = BASE + "Service"
            row["Subject Generation"] = service
    def add(ref, target, template, pred, join, cls="Service"):
        rows.append({**dict.fromkeys(fields, ""), "Data Reference": ref,
                     "Ontology Property": BASE + pred, "Entity Class": BASE + cls,
                     "Related Entity Class": BASE + target, "Subject Generation": template,
                     "Join": join})
    add("calendar.csv service_id", "Calendar", service, "regularRule",
        "calendar.csv service_id = calendar.csv service_id")
    rows = [r for r in rows if r["Data Reference"] != "calendar_dates.csv service_id"]
    if mutation != "missing_edge":
        add("calendar_dates.csv service_id", "Exception",
            BASE + "other/{service_id}" if mutation == "different_template" else service,
            "exceptionRule",
            "calendar_dates.csv date = calendar_dates.csv date" if mutation == "wrong_key"
            else "calendar_dates.csv service_id = calendar_dates.csv service_id and calendar_dates.csv date = calendar_dates.csv date",
            cls="Other" if mutation == "different_class" else "Service")
    with mapping.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    g = Graph().parse(graph, format="turtle")
    for key in ("A", "B", "C"):
        trip, calendar, svc = u("trip/" + key), u("calendar/" + key), u("service/" + key)
        g.set((trip, u("service"), svc))
        g.add((svc, RDF.type, u("Service")))
        g.add((svc, u("key"), Literal(key, datatype=XSD.string)))
        g.add((svc, u("regularRule"), calendar))
        g.remove((calendar, u("key"), None))
    for key in ("A", "B", "D"):
        rule = u("exception/" + key + "_2017-08-15")
        g.remove((rule, u("foreignKey"), None))
        g.add((u("service/" + key), RDF.type, u("Service")))
        g.add((u("service/" + key), u("exceptionRule"), rule))
    g.serialize(destination=graph, format="turtle")
    return mapping, prefixes, graph


@pytest.mark.integration
def test_q11_shared_template_uses_actual_rdf_relationships(tmp_path):
    mapping, prefixes, graph = shared_template_fixture(tmp_path)
    requested = date(2017, 8, 15)
    plan = q11.build_provenance_plan(q11.annotation(ANNOT), mapping, prefixes, requested=requested)
    bridge, edge = plan["paths"]["service_to_exception"]
    assert bridge["kind"] == "cross_source_template_coreference"
    assert edge["predicate"] == BASE + "exceptionRule"
    tree = q11.build_query_ir(plan, requested)
    assert "?service <https://example.org/exceptionRule> ?exception" in shared.render_query(tree)
    trips = [{"trip_id": k} for k in ("A", "B", "C")]
    lookup = {str(u("trip/" + k)): (k,) for k in ("A", "B", "C")}
    def check(expected):
        result = execute_query_ir(graph, tree, {"trip": lookup}, timeout_seconds=30)
        assert result["status"] == "ok", result
        assert set(result["rows"]) == expected
        indexed, _ = q11.evaluate_candidate(plan, graph, trips, requested)
        assert set(indexed) == expected
    check({(("A",),), (("C",),)})
    g = Graph().parse(graph, format="turtle")
    g.remove((u("service/A"), u("exceptionRule"), None))
    g.serialize(destination=graph, format="turtle")
    check({(("C",),)})


@pytest.mark.integration
def test_q16_shared_template_joins_without_fictitious_rdf_edges(tmp_path):
    mapping, prefixes, graph = shared_template_fixture(tmp_path)
    adapted, plan, tree, info = month.build_plan(month.question(), mapping, prefixes, None, "2017-08")
    assert info["source_join_mode"] == "shared_template"
    proof, = plan["cross_source_template_proofs"]
    assert len(proof["required_mapping_lines"]) == 2
    assert any(e.get("kind") == "cross_source_template_coreference" for e in plan["edges"])
    query = shared.render_query(tree)
    assert "?trip <https://example.org/service> ?service" in query
    assert "?service <https://example.org/exceptionRule> ?change" in query
    lookups = {"route": {str(u("route/R")): ("R",)},
               "service": {str(u("service/" + k)): (k,) for k in ("A", "B", "C")},
               "change": {str(u("exception/" + k + "_2017-08-15")): (k, "2017-08-15")
                          for k in ("A", "B", "D")}}
    def run():
        result = execute_query_ir(graph, tree, lookups,
            value_lookups={"change_type": {str(u("add")): "1", str(u("remove")): "2"}},
            timeout_seconds=30)
        assert result["status"] == "ok", result
        return {(r[1], r[3]) for r in result["rows"]}
    assert run() == {(("A",), "1"), (("B",), "2")}
    g = Graph().parse(graph, format="turtle")
    g.remove((u("service/B"), u("exceptionRule"), None))
    g.serialize(destination=graph, format="turtle")
    assert run() == {(("A",), "1")}


@pytest.mark.integration
@pytest.mark.parametrize("mutation", ["different_template", "different_class", "wrong_key", "missing_edge"])
def test_shared_template_requires_same_constructor_class_and_real_key_edges(tmp_path, mutation):
    mapping, prefixes, _ = shared_template_fixture(tmp_path, mutation)
    with pytest.raises(q11.UnsupportedQ11):
        q11.build_provenance_plan(q11.annotation(ANNOT), mapping, prefixes,
                                  requested=date(2017, 8, 15))
    with pytest.raises(prov.MatchingFailure):
        month.build_plan(month.question(), mapping, prefixes, None, "2017-08")
