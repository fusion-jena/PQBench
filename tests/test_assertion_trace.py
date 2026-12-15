from pathlib import Path
import json

import pytest
from rdflib import Graph, Literal, RDF, XSD
from kgc_eval.evaluation.assertion_trace import trace, audit, cn4, cn5_exact, term_value
from kgc_eval.blinkg_adapter.reference_compile import compile_reference

ROOT = Path(__file__).resolve().parents[1]


def test_duplicate_events_and_join_multiplicity(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text("id,parent\n1,2\n1,2\n2,2\n", encoding="utf-8")
    ir = {"sources": [{"id":"a.csv","format":"csv","access":str(source)}],
          "triples_maps":[{"id":"a","logical_source":"a.csv",
              "subject_map":{"term_type":"iri","template":"https://example.org/{id}"},
              "predicate_object_maps":[
                  {"predicate_constant":str(RDF.type),"object_map":{"term_type":"iri","constant":"https://example.org/A"}},
                  {"predicate_constant":"https://example.org/parent","object_map":{"term_type":"iri","parent_triples_map":"a","join_conditions":[{"child":"parent","parent":"id"}]}}
              ]}]}
    events = trace(ir)
    assert len(events) == 6
    assert cn4(events)["duplicate_events"] == 2
    assert cn4(events)["score"] == pytest.approx(4/6)
    g = Graph()
    for event in events:
        g.add(event.triple)
    assert audit(events,g)["support_sets_equal"]
    assert cn5_exact(e.triple for e in events)["micro"] == .5
    assert cn5_exact(g)["micro"] == 1
    assert all(e.parent_row == 3 for e in events if e.parent_source)


@pytest.mark.integration
def test_integrated_candidate(compact_control):
    out, report = compact_control
    result = json.loads((out / "run/evaluation/E1/assertion_trace.json").read_text())
    assert result["audit"]["support_sets_equal"]
    assert result["cn4"]["events"] == 76
    assert result["cn4"]["distinct_assertions"] == 76
    assert result["cn4"]["score"] == 1
    assert next(m for m in report.metrics if m.metric_id=="CN4" and m.variant=="replay").value == 1
    default = next(m for m in report.metrics if m.metric_id=="CN4" and m.variant=="default")
    assert default.status == "computed" and default.value == 1


@pytest.mark.integration
def test_reference_trace_control(tmp_path):
    case = ROOT / "datasets/gtfs_compact"
    result = compile_reference(case, case / "reference_mapping.csv", tmp_path / "work",
                               materialize=True, retain_ir=True)
    ir = json.loads(Path(result["ir_path"]).read_text(encoding="utf-8"))
    graph = Graph().parse(result["graph_path"], format="turtle")
    events = trace(ir)
    check = audit(events, graph)
    assert check["materialized_assertions"] == 8483
    assert check["support_sets_equal"], check


def test_string_representation_matches_materializer():
    plain = {"term_type": "literal", "reference": "value"}
    typed = {**plain, "datatype": str(XSD.string)}
    row = {"value": "001"}
    assert term_value(typed, row) == Literal("001")
    assert term_value(plain, row) == Literal("001")
    assert term_value({**plain, "language": "en"}, row) == Literal("001", lang="en")
    assert term_value({**plain, "datatype": str(XSD.integer)}, row) == Literal(
        "001", datatype=XSD.integer)
    assert term_value({**plain, "datatype": str(XSD.integer)}, row) != Literal("001")
    assert term_value(typed, {"value": ""}) is None
    with pytest.raises(ValueError):
        term_value({**typed, "language": "en"}, row)


def test_audit_does_not_hide_actual_mismatches(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text("id,value\n1,Madrid\n", encoding="utf-8")
    ir = {"sources": [{"id":"a.csv","format":"csv","access":str(source)}],
          "triples_maps":[{"id":"a","logical_source":"a.csv",
              "subject_map":{"term_type":"iri","template":"https://example.org/{id}"},
              "predicate_object_maps":[
                  {"predicate_constant":"https://example.org/name",
                   "object_map":{"term_type":"literal","reference":"value","datatype":str(XSD.string)}}]}]}
    events = trace(ir)
    graph = Graph().parse(data='<https://example.org/1> <https://example.org/name> "Madrid" .',
                          format="turtle")
    assert audit(events, graph)["support_sets_equal"]
    graph = Graph().parse(data='<https://example.org/1> <https://example.org/name> "Barcelona" .',
                          format="turtle")
    check = audit(events, graph)
    assert not check["support_sets_equal"]
    assert check["trace_only_count"] == check["graph_only_count"] == 1


def test_named_graph_or_unknown_pom_feature_fails_closed(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text("id\n1\n", encoding="utf-8")
    ir = {"sources":[{"id":"a.csv","format":"csv","access":str(source)}],
          "triples_maps":[{"id":"a","logical_source":"a.csv",
              "subject_map":{"term_type":"iri","template":"urn:entity:{id}"},
              "predicate_object_maps":[{"predicate_constant":str(RDF.type),
                  "object_map":{"term_type":"iri","constant":"urn:Class"},
                  "graph_map":{"constant":"urn:graph"}}]}]}
    with pytest.raises(ValueError, match="Unsupported"):
        trace(ir)


def test_pom_and_parent_record_multiplicity(tmp_path):
    child = tmp_path / "child.csv"
    parent = tmp_path / "parent.csv"
    child.write_text("id,fk\n1,2\n1,2\n",encoding="utf-8")
    parent.write_text("id\n2\n2\n",encoding="utf-8")
    pom = {"predicate_constant":"urn:rel","object_map":{"term_type":"iri",
           "parent_triples_map":"p","join_conditions":[{"child":"fk","parent":"id"}]}}
    ir = {"sources":[{"id":x.name,"format":"csv","access":str(x)} for x in (child,parent)],
          "triples_maps":[{"id":"c","logical_source":child.name,
             "subject_map":{"term_type":"iri","template":"urn:c:{id}"},
             "predicate_object_maps":[pom,pom]},
             {"id":"p","logical_source":parent.name,
             "subject_map":{"term_type":"iri","template":"urn:p:{id}"},
             "predicate_object_maps":[]}]}
    events=trace(ir)
    assert len(events)==8
    assert len({(e.pom,e.row,e.parent_row) for e in events})==8
    assert cn4(events)["score"]==1/8
