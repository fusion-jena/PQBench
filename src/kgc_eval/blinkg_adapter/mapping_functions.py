"""Explicit function declarations in BLINKG mapping rows.

Supported:
  Function Name = grel:toUpperCase
  Function Output = grel:valueParameter=source.csv column

No hidden per-predicate transformations are applied.
"""
from __future__ import annotations
import hashlib
from kgc_eval.blinkg_adapter.prefixes import expand_curie
from kgc_eval.blinkg_adapter.references import parse_source_field, parse_data_reference
from kgc_eval.blinkg_adapter.validation import MappingValidationError, clean_cell

GREL = "http://users.ugent.be/~bjdmeest/function/grel.ttl#"

def compile_function(row, prefixes, default_source, object_map):
    name = clean_cell(row.get("Function Name"))
    spec = clean_cell(row.get("Function Output"))
    if not name or not spec:
        raise MappingValidationError("Function Name and Function Output must both be declared")
    iri = expand_curie(name, prefixes, field_name="Function Name")
    if iri != GREL+"toUpperCase":
        raise MappingValidationError(f"Unsupported executable function: {name}")
    if spec.count("=")!=1:
        raise MappingValidationError(f"Expected parameter=source column, got {spec!r}")
    param, argument = map(str.strip, spec.split("=", 1))
    if expand_curie(param, prefixes, field_name="Function Output") != GREL+"valueParameter":
        raise MappingValidationError("Expected grel:valueParameter")
    field = parse_source_field(argument, default_source=default_source)
    ref = parse_data_reference(row["Data Reference"], default_source=default_source)
    if ref.kind!="reference" or (field.source,field.reference)!=(ref.source,ref.value):
        raise MappingValidationError("Function argument must match the mapping Data Reference")
    if object_map.get("term_type")!="literal" or "reference" not in object_map:
        raise MappingValidationError("Only literal reference functions are supported")
    key="|".join(map(str,(field.source,field.reference,iri,
                          row["Subject Generation"],row["Ontology Property"])))
    digest=hashlib.sha256(key.encode()).hexdigest()[:20]
    result={k:v for k,v in object_map.items() if k!="reference"}
    result["function_execution"]={
        "id":"http://example.org/function/execution/"+digest,
        "function_iri":iri,
        "inputs":[{"parameter":GREL+"valueParameter","reference":field.reference}],
    }
    return result
