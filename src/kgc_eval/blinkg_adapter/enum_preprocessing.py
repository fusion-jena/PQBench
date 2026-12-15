"""Data-driven IRI enumeration lowering for BLINKG mapping references.

One table row declares the full code-to-IRI mapping:
    Function Name: kgc:enumIRI
    Function Output: {"0":"http://...","1":"http://..."}

The compiler creates one *derived column* in the original logical source
containing RDF object IRIs. It does not introduce SKOS Concept TriplesMaps,
lookup-CSV graph resources, or RDF type assertions for vocabulary objects.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd

from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import MappingValidationError, clean_cell

ENUM_NAME="kgc:enumIRI"
ENUM_NAMESPACE="https://example.org/kgc/function/"
ENUM_IRI=ENUM_NAMESPACE+"enumIRI"


def enum_spec(row, *, default_source=None):
    name=clean_cell(row.get("Function Name"))
    if name not in (ENUM_NAME, ENUM_IRI):
        return None
    if clean_cell(row.get("Join")):
        raise MappingValidationError("kgc:enumIRI cannot also declare a Join")
    if clean_cell(row.get("Datatype")) or clean_cell(row.get("Language Annotations")):
        raise MappingValidationError("kgc:enumIRI must generate an IRI, not a typed literal")
    value=clean_cell(row.get("Function Output"))
    try:
        table=json.loads(value or "")
    except json.JSONDecodeError as exc:
        raise MappingValidationError("kgc:enumIRI Function Output must be JSON code-to-IRI map") from exc
    if not isinstance(table,dict) or not table:
        raise MappingValidationError("kgc:enumIRI needs a nonempty JSON object")
    for code,iri in table.items():
        if not isinstance(code,str) or not isinstance(iri,str):
            raise MappingValidationError("kgc:enumIRI codes and IRIs must be strings")
        parts=urlsplit(iri)
        if not parts.scheme or parts.scheme not in ("https","http") or not parts.netloc or any(c.isspace() for c in iri):
            raise MappingValidationError(f"kgc:enumIRI invalid absolute IRI for {code!r}: {iri!r}")
    ref=parse_data_reference(str(row.get("Data Reference","")),default_source=default_source)
    if ref.kind!="reference":
        raise MappingValidationError("kgc:enumIRI must refer to a source column")
    return ref.source,ref.value,table


def prepare_enum_sources(mapping,paths,*,working_dir,default_source=None):
    """Lower declarations into derived CSV IRI columns, preserving source rows."""
    mapping=mapping.copy()
    # Explicit bool for every row: NaN is truthy and would turn non-enum
    # literals, joins, and FNML results into IRI-valued object maps.
    mapping["__kgc_enum_iri"] = False
    needs={}
    audit=[]
    for index,row in mapping.iterrows():
        spec=enum_spec(row,default_source=default_source)
        if spec is None:
            continue
        src,col,values=spec
        fingerprint=json.dumps([src,col,values],sort_keys=True,ensure_ascii=False,separators=(",",":"))
        field="__kgc_enum_"+hashlib.sha256(fingerprint.encode()).hexdigest()[:14]
        needs.setdefault(src,{})[field]=(col,values)
        mapping.at[index,"Data Reference"]=f"{src} {field}"
        mapping.at[index,"__kgc_enum_iri"]=True
        audit.append({"mapping_row":int(index)+2,"operation":"enum_iri_column",
                      "source":src,"input_column":col,"derived_column":field,
                      "codebook":dict(sorted(values.items()))})
    if not needs:
        return mapping,paths,audit
    if working_dir is None:
        raise MappingValidationError("kgc:enumIRI requires working_dir for derived sources")
    registry={p.name:Path(p) for p in paths}
    if set(needs)-set(registry):
        raise MappingValidationError(f"Missing enum sources: {sorted(set(needs)-set(registry))}")
    outdir=Path(working_dir)
    outdir.mkdir(parents=True,exist_ok=True)
    resulting=[]
    for p in paths:
        original=Path(p)
        if original.name not in needs:
            resulting.append(original)
            continue
        if original.suffix.lower()!=".csv":
            raise MappingValidationError("kgc:enumIRI only supports CSV sources")
        dest=outdir/original.name
        if dest.resolve()==original.resolve():
            raise MappingValidationError("Cannot overwrite original CSV source")
        transforms=needs[original.name]
        with original.open(newline="",encoding="utf-8-sig") as srcfile, \
             dest.open("w",newline="",encoding="utf-8") as outfile:
            reader=csv.DictReader(srcfile)
            columns=list(reader.fieldnames or [])
            newcols=list(transforms)
            if set(newcols)&set(columns):
                raise MappingValidationError("Enum derived column collides with original source")
            for col,_ in transforms.values():
                if col not in columns:
                    raise MappingValidationError(f"Missing enum source column: {original.name} {col}")
            writer=csv.DictWriter(outfile,fieldnames=columns+newcols)
            writer.writeheader()
            for source_row in reader:
                record=dict(source_row)
                for target,(column,values) in transforms.items():
                    key=source_row[column]
                    if key=="":
                        record[target]=""
                    elif key not in values:
                        raise MappingValidationError(
                            f"Unmapped enum value {key!r} in {original.name}.{column}")
                    else:
                        record[target]=values[key]
                writer.writerow(record)
        resulting.append(dest)
    return mapping,resulting,audit
