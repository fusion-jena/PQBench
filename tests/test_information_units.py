from pathlib import Path
import json

import pytest
from rdflib import Literal, URIRef, XSD

from kgc_eval.evaluation.value_equivalence import score_equivalent
from kgc_eval.evaluation.information_units import obligations, original_lineage, normalized
from kgc_eval.evaluation.source_identity import IdentitySpec
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.benchmark_contracts import load_manifest

ROOT=Path(__file__).resolve().parents[1]
CASE=ROOT/"datasets/gtfs_compact"


def test_value_equivalence():
    s,p=URIRef("urn:s"),URIRef("urn:p")
    a,b=URIRef("urn:a"),URIRef("urn:b")
    key=("trip",("T1",))
    triples=[(s,p,a),(s,p,b),(s,p,Literal("1",datatype=XSD.integer)),
             (s,p,Literal("1.0",datatype=XSD.decimal)),(s,p,Literal("1"))]
    result=score_equivalent(triples,{(str(a),key),(str(b),key)})
    assert result["micro"]==0
    assert result["excess_values"]==2
    result=score_equivalent([(s,p,a),(s,p,b)],
                            {(str(a),key),(str(b),key),(str(b),("trip",("T2",)))})
    assert result["micro"]==1
    assert score_equivalent([(s,p,Literal("1")),(s,p,Literal("1",datatype=XSD.integer))],set())["micro"]==1


def test_original_lineage_not_row_order(tmp_path):
    p=tmp_path/"a.csv"
    p.write_text("id,value\n2,B\n1,A\n",encoding="utf-8")
    raw={"a.csv":(["id","value"],[{"id":"1","value":"A"},{"id":"2","value":"B"}])}
    ir={"sources":[{"id":"a.csv","access":str(p)}]}
    lineage=original_lineage(ir,raw,{})
    assert lineage["a.csv"][0][1][0][1]==2
    assert lineage["a.csv"][0][2][0][1]==1
    p.write_text("id,value\n2,C\n1,A\n",encoding="utf-8")
    with pytest.raises(ValueError):
        original_lineage(ir,raw,{})


def test_required_information_inventory():
    spec=load_manifest(CASE/"identity_roles.json",IdentitySpec)
    req=load_manifest(CASE/"required_source_references.json",ReferenceRequirements)
    units,raw,dangling=obligations(spec,req,CASE/"InputData")
    assert sum(u[:2]==("trips.csv","shape_id") for u in units)==18
    assert sum(u[:2]==("stop_times.csv","stop_sequence") for u in units)==389
    assert all(u[3]=="relation" for u in units if u[:2]==("trips.csv","shape_id"))
    assert normalized("stop_sequence","1.0")==normalized("stop_sequence","1")
    assert normalized("trip_id","001")!=normalized("trip_id","1")


@pytest.mark.integration
def test_integrated_direct_information_control(compact_control):
    out, report = compact_control
    result=json.loads((out/"run/evaluation/E2/cm2_direct.json").read_text(encoding="utf-8"))
    assert result["audit"]["support_sets_equal"]
    assert result["status"]=="partial"
    assert result["witnessed_units"]==32
    assert result["required_units"]>32
    assert result["unconfirmed_units"]==result["required_units"]-32
    for stage in ("E1","E2"):
        cn5=json.loads((out/f"run/evaluation/{stage}/cn5_equivalent.json").read_text(encoding="utf-8"))
        assert cn5["micro"]==cn5["macro"]==1
