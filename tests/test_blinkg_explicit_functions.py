"""Mapping-table function declarations must determine FNML without adapter injection."""

import pytest
from rdflib import Graph, URIRef

from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.validation import MappingValidationError
from kgc_eval.rml_compiler.render_rml import render_rml

HEADER=("Data Reference,Ontology Property,Entity Class,Related Entity Class,"
        "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n")
GREL="http://users.ugent.be/~bjdmeest/function/grel.ttl#"


def compile_table(tmp_path, function="grel:toUpperCase",
                  output="grel:valueParameter=people.csv name",
                  reference="people.csv name"):
    source=tmp_path/"people.csv"
    source.write_text("id,name\n1,alice\n",encoding="utf-8")
    table=tmp_path/"mapping.csv"
    table.write_text(
        HEADER+f"{reference},ex:name,ex:Person,,"
        f"http://example.org/p/{{id}},,xsd:string,,{function},{output}\n",
        encoding="utf-8"
    )
    return blinkg_table_to_triplesmap_ir(
        table,[source],extra_prefixes={"grel":GREL}
    )


def test_explicit_reference_compiles_function_without_postprocessing(tmp_path):
    ir=compile_table(tmp_path)
    objects=[p["object_map"] for tm in ir["triples_maps"]
             for p in tm["predicate_object_maps"]
             if p["predicate_constant"]=="http://example.org/name"]
    assert len(objects)==1
    obj=objects[0]
    assert "reference" not in obj
    assert obj["datatype"]=="http://www.w3.org/2001/XMLSchema#string"
    assert obj["function_execution"]["function_iri"]==GREL+"toUpperCase"
    assert obj["function_execution"]["inputs"]==[
        {"parameter":GREL+"valueParameter","reference":"name"}]
    rendered=render_rml(ir)
    graph=Graph().parse(data=rendered,format="turtle")
    assert (None,URIRef("http://w3id.org/rml/function"),
            URIRef(GREL+"toUpperCase")) in graph


@pytest.mark.parametrize("name,output,reference",[
    ("capitalize","Input string in capital format","people.csv name"),
    ("grel:toUpperCase","","people.csv name"),
    ("grel:toUpperCase","grel:wrongParameter=people.csv name","people.csv name"),
    ("grel:toUpperCase","grel:valueParameter=people.csv id","people.csv name"),
    ("grel:toLowerCase","grel:valueParameter=people.csv name","people.csv name"),
])
def test_reject_underspecified_or_unimplemented_functions(
        tmp_path,name,output,reference):
    with pytest.raises(MappingValidationError):
        compile_table(tmp_path,name,output,reference)


def test_plain_mapping_has_no_function_execution(tmp_path):
    ir=compile_table(tmp_path,function="",output="")
    objects=[p["object_map"] for tm in ir["triples_maps"]
             for p in tm["predicate_object_maps"]
             if p["predicate_constant"]=="http://example.org/name"]
    assert objects==[{"term_type":"literal","reference":"name",
                      "datatype":"http://www.w3.org/2001/XMLSchema#string"}]
