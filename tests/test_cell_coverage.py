import json
import pytest
from pathlib import Path

from rdflib import Graph, RDF
from kgc_eval.evaluation.assertion_trace import trace
from kgc_eval.evaluation.cell_coverage import evaluate_cells, decoded_template

ROOT = Path(__file__).resolve().parents[1]


def test_occurrences_not_global_value_matches(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text("id,name,unused\n1,Madrid,Madrid\n2,Madrid,Madrid\n", encoding="utf-8")
    ir = {"sources":[{"id":"a.csv","format":"csv","access":str(source)}],
          "triples_maps":[{"id":"a","logical_source":"a.csv",
              "subject_map":{"term_type":"iri","template":"https://example.org/{id}"},
              "predicate_object_maps":[{"predicate_constant":"https://example.org/name",
                  "object_map":{"term_type":"literal","reference":"name"}}]}]}
    graph = Graph()
    for event in trace(ir):
        graph.add(event.triple)
    result = evaluate_cells([source], ir, graph, required_fields={("a.csv","name")})
    assert result["all_fields"]["required_cells"] == 6
    assert result["all_fields"]["witnessed_cells"] == 4
    assert result["required_fields"]["witnessed_cells"] == 2
    assert result["required_fields"]["micro"] == 1
    assert {x["column"] for x in result["unconfirmed"]} == {"unused"}


def test_template_inverse():
    assert decoded_template("urn:a:{id}", "urn:a:001") == {"id":"001"}
    assert decoded_template("urn:a:{id}/{key}", "urn:a:1/2") == {"id":"1","key":"2"}
    assert decoded_template("urn:a:{id}/{key}", "urn:a:1/2/3") is None
    assert decoded_template("urn:a:{id}{key}", "urn:a:123") is None


def test_join_requires_value_witness(tmp_path):
    a,b = tmp_path/"a.csv",tmp_path/"b.csv"
    a.write_text("id,fk\n1,X\n",encoding="utf-8")
    b.write_text("id,code\n2,X\n",encoding="utf-8")
    ir={"sources":[{"id":p.name,"format":"csv","access":str(p)} for p in (a,b)],
        "triples_maps":[{"id":"a","logical_source":a.name,
          "subject_map":{"term_type":"iri","template":"urn:a:{id}"},
          "predicate_object_maps":[{"predicate_constant":"urn:rel",
             "object_map":{"term_type":"iri","parent_triples_map":"b",
                           "join_conditions":[{"child":"fk","parent":"code"}]}}]},
          {"id":"b","logical_source":b.name,"subject_map":{"term_type":"iri","template":"urn:b:{id}"},
           "predicate_object_maps":[{"predicate_constant":str(RDF.type),
              "object_map":{"term_type":"iri","constant":"urn:Class"}}]}]}
    def evaluate():
        graph=Graph()
        for event in trace(ir):
            graph.add(event.triple)
        return evaluate_cells([a,b],ir,graph)["all_fields"]["witnessed_cells"]
    assert evaluate()==2
    ir["triples_maps"][1]["subject_map"]["template"]="urn:b:{code}"
    assert evaluate()==3


@pytest.mark.integration
def test_integrated_control(compact_control):
    out, report = compact_control
    result=json.loads((out/"run/evaluation/E2/cm2_cells.json").read_text(encoding="utf-8"))
    assert result["audit"]["support_sets_equal"]
    assert result["all_fields"]["witnessed_cells"]==37
    assert result["required_fields"]["witnessed_cells"]==37
    assert result["all_fields"]["required_cells"]>=result["required_fields"]["required_cells"]
    assert any(m.metric_id=="CM2" and m.variant=="cells_all_micro" for m in report.metrics)
    old=json.loads((out/"run/evaluation/E2/cm2_direct.json").read_text(encoding="utf-8"))
    assert old["relationships"]["witnessed_units"]==0


def test_join_key_witness_must_belong_to_actual_endpoint(tmp_path):
    a,b = tmp_path/"a.csv",tmp_path/"b.csv"
    a.write_text("id,fk\n1,X\n",encoding="utf-8")
    b.write_text("id,code\n2,X\n",encoding="utf-8")
    ir={"sources":[{"id":p.name,"format":"csv","access":str(p)} for p in (a,b)],
        "triples_maps":[{"id":"a","logical_source":a.name,
          "subject_map":{"term_type":"iri","template":"urn:a:{id}"},
          "predicate_object_maps":[{"predicate_constant":"urn:rel",
             "object_map":{"term_type":"iri","parent_triples_map":"b",
                           "join_conditions":[{"child":"fk","parent":"code"}]}}]},
          {"id":"b","logical_source":b.name,"subject_map":{"term_type":"iri","template":"urn:b:{id}"},
           "predicate_object_maps":[{"predicate_constant":str(RDF.type),
              "object_map":{"term_type":"iri","constant":"urn:Class"}}]},
          {"id":"unrelated","logical_source":b.name,
           "subject_map":{"term_type":"iri","template":"urn:other:{id}"},
           "predicate_object_maps":[{"predicate_constant":"urn:code",
              "object_map":{"term_type":"literal","reference":"code"}}]}]}
    def evaluate():
        graph=Graph()
        for event in trace(ir):
            graph.add(event.triple)
        return evaluate_cells([a,b],ir,graph)
    result=evaluate()
    assert result["all_fields"]["witnessed_cells"]==3
    assert [(x["source"],x["column"]) for x in result["unconfirmed"]]==[("a.csv","fk")]
    # The same value assertion on the actual joined endpoint is sufficient,
    # even if it comes from another TriplesMap sharing the subject IRI.
    ir["triples_maps"][2]["subject_map"]["template"]="urn:b:{id}"
    result=evaluate()
    assert result["all_fields"]["witnessed_cells"]==4
    fk=next(x for x in result["witnesses"] if x["source"]=="a.csv" and x["column"]=="fk")
    assert fk["kind"]=="join_to_recoverable_value"
    assert fk["key_event"]!=fk["event"]


def test_lossy_enum_does_not_count_original_codes(tmp_path):
    original=tmp_path/"a.csv"
    original.write_text("id,code\n1,A\n2,B\n",encoding="utf-8")
    derived=tmp_path/"derived"
    derived.mkdir()
    physical=derived/"a.csv"
    physical.write_text("id,code,encoded\n1,A,urn:v\n2,B,urn:v\n",encoding="utf-8")
    ir={"sources":[{"id":"a.csv","format":"csv","access":str(physical)}],
        "source_transformations":[{"operation":"enum_iri_column","source":"a.csv",
            "input_column":"code","derived_column":"encoded","codebook":{"A":"urn:v","B":"urn:v"}}],
        "triples_maps":[{"id":"a","logical_source":"a.csv",
            "subject_map":{"term_type":"iri","template":"urn:a:{id}"},
            "predicate_object_maps":[{"predicate_constant":"urn:code",
                "object_map":{"term_type":"iri","reference":"encoded"}}]}]}
    graph=Graph()
    for event in trace(ir):
        graph.add(event.triple)
    result=evaluate_cells([original],ir,graph)
    assert result["all_fields"]["witnessed_cells"]==2
    assert {x["column"] for x in result["unconfirmed"]}=={"code"}
    assert result["unconfirmed_attempts"]["noninjective_enum"]==2


