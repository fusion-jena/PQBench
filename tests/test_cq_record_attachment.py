"""Positive and adversarial controls for record-attachment disambiguation."""
import json
from pathlib import Path

import pytest
from rdflib import Graph

from kgc_eval import cq_provenance as prov
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("mode,expected", [
    ("verified", True), ("shared_fk", True), ("duplicate_key", False),
    ("wrong_key", False), ("no_pointer", False), ("no_rows", False),
    ("different_fk", False), ("role_terminal", False), ("collision", False),
    ("three_plans", False),
])
def test_record_attachment(mode, expected):
    def node(file, key, name):
        return dict(source=file, physical_sources=[file], template_columns=[key],
                    template="urn:" + name + ":{" + key + "}")
    graph = {"nodes": {"value": node("a.csv", "group", "value"),
                       "record": node("a.csv", "id", "record"),
                       "other": node("b.csv", "id", "other")}}
    def edge(a,b,source,target,child,parent,line):
        return dict(**{"from":a,"to":b}, mapping_line=line, executed_parent_map="TM",
                    conditions=[dict(child_source=source,parent_source=target,
                                     physical_child_source=source,physical_parent_source=target,
                                     child=child,parent=parent)])
    edges = [edge("record","other","a.csv","b.csv","fk","id",1),
             edge("record","value","a.csv","a.csv","other" if mode=="wrong_key" else "id",
                  "other" if mode=="wrong_key" else "id",2),
             edge("value","other","a.csv","b.csv","wrong_fk" if mode=="different_fk" else "fk","id",3)]
    if mode == "no_pointer":
        del edges[1]["executed_parent_map"]
    if mode == "collision":
        graph["nodes"]["value"]["template"] = "urn:record:{group}"
    rows = [dict(id="A",group="A",fk="L",other="A")]
    if mode == "duplicate_key":
        rows.append(dict(id="A",group="B",fk="L",other="B"))
    if mode == "shared_fk":
        rows.append(dict(id="B",group="B",fk="L",other="B"))
    req = {"tables":{"a":{"file":"a.csv"}}}
    a,b = frozenset({0,1}),frozenset({0,2})
    solutions = [a,b]
    if mode == "three_plans":
        edges.append(edge("record","value","a.csv","a.csv","id","id",4))
        solutions.append(frozenset({0,3}))
    chosen = prov.prefer_record_attachment(solutions,edges,req,graph,
        {"value_role":"value"} if mode=="role_terminal" else {}, {"v":{"node":"value"}},
        {} if mode=="no_rows" else {"a":rows})
    assert chosen == (a if expected else None)


def test_ppds_q08_compiled_parent_pointer_control(tmp_path):
    case = ROOT / "datasets/ppds_curated_v2/reference"
    suite = ROOT / "datasets/ppds_curated_v2"
    source = suite / "InputData"
    mapping = case / "reference_mapping.csv"
    prefix_path = case / "prefixes.ttl"
    prefixes = {k:str(v) for k,v in Graph().parse(prefix_path,format="turtle").namespaces() if k}
    ir = blinkg_table_to_triplesmap_ir(mapping, sorted(source.glob("*.csv")),
                                       extra_prefixes=prefixes,working_dir=tmp_path/"compiler")
    ir_path = tmp_path / "ir.json"
    ir_path.write_text(json.dumps(ir),encoding="utf-8")
    params = {"start_date":"2020-12-01T00:00:00","end_date_exclusive":"2021-01-01T00:00:00"}
    result = prov.run(suite/"annotations.yaml","Q08",mapping,source,
        ROOT/"datasets/ppds_curated_v2/reference/materialized.ttl",prefix_path,tmp_path/"cq",
        parameters=params,executed_ir=ir_path,execution_backend="indexed")
    assert result["status"] == "exact_match", result
    assert result["candidate_answer_count"] == result["source_answer_count"] == 28
    plan = json.loads((tmp_path/"cq/02_provenance_graph.json").read_text(encoding="utf-8"))
    search = plan["path_search"]
    assert search["equally_minimal_valid_plans"] == 2
    assert search["attachment_tie_break"]["policy"] == "verified-same-record-triangle-v1"
    assert 14 in search["selected_mapping_lines"] and 16 not in search["selected_mapping_lines"]
