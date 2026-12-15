"""Compile a maintained BLINKG reference directly, without case-specific repair logic.

The reference CSV owns all enum and uppercase functions. A versioned
source-preparation manifest produces the declared derived CSV dependencies.
The compiler must not consult the original BLINKG gold to infer repairs.

Example:
  python -m kgc_eval.blinkg_adapter.reference_compile \
    --case datasets/gtfs_compact \
    --mapping datasets/gtfs_compact/reference_mapping.csv \
    --out-dir reports/blinkg_scenario2/complete_direct_reference
"""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path

from kgc_eval.blinkg_adapter.source_manifest import prepare_sources
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.validation import MappingValidationError
from kgc_eval.materialization.morph import materialize_rml, validate_turtle
from kgc_eval.rml_compiler.render_rml import render_rml, write_text

GTFS="http://vocab.gtfs.org/terms#"
GREL="http://users.ugent.be/~bjdmeest/function/grel.ttl#"
SKOS="http://www.w3.org/2004/02/skos/core#"


def compile_reference(case: Path, mapping: Path, work: Path, *,
                      materialize=False, retain_ir=False):
    case, mapping, work = Path(case), Path(mapping), Path(work)
    report = prepare_sources(case / "source_preparation.json", case, work)
    prepared = {name: Path(path) for name,path in report["outputs"].items()}
    with mapping.open(newline="",encoding="utf-8-sig") as source:
        reader=csv.DictReader(source)
        if reader.fieldnames is None:
            raise MappingValidationError("Missing reference mapping headers")
        rows=list(reader)
    # Identify source names from actual mapping declarations rather than
    # maintaining another case-specific file list.
    from kgc_eval.blinkg_adapter.references import parse_data_reference
    from kgc_eval.blinkg_adapter.validation import parse_source_join_conditions
    sources=set()
    for row in rows:
        value=(row.get("Data Reference") or "").strip()
        if value:
            sources.add(parse_data_reference(value).source)
        join=(row.get("Join") or "").strip()
        if join:
            for condition in parse_source_join_conditions(join):
                sources.add(condition["child_source"])
                sources.add(condition["parent_source"])
    paths=[]
    for source in sorted(sources):
        if source in prepared:
            paths.append(prepared[source])
        else:
            original=case / "InputData" / source
            if not original.is_file():
                raise MappingValidationError(f"Missing source for reference: {source}")
            paths.append(original)
    ir=blinkg_table_to_triplesmap_ir(
        mapping, paths, working_dir=work/"compiler_sources",
        extra_prefixes={"gtfs":GTFS,"skos":SKOS,"grel":GREL},
    )
    path=work/"mapping.rml.ttl"
    write_text(path,render_rml(ir))
    validate_turtle(path)
    summary={
        "status":"compiled_without_gtfs_adapter",
        "reference_mapping":str(mapping),"source_preparation_manifest":report["manifest"],
        "preparation_report":str(work/"source_preparation_report.json"),
        "rml_path":str(path),
        "triples_maps":len(ir["triples_maps"]),
        "sources":{p.name:str(p) for p in paths},
    }
    if retain_ir:
        ir_path = work / "triplesmap_ir.json"
        ir_path.write_text(json.dumps(ir, indent=2) + "\n", encoding="utf-8")
        summary["ir_path"] = str(ir_path)
    if materialize:
        output=work/"materialized.ttl"
        materialize_rml(path,output)
        summary["status"]="materialized_without_gtfs_adapter"
        summary["graph_path"]=str(output)
    (work/"report.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",type=Path,required=True)
    parser.add_argument("--mapping",type=Path,required=True)
    parser.add_argument("--out-dir",type=Path,required=True)
    parser.add_argument("--materialize",action="store_true")
    args=parser.parse_args()
    print(json.dumps(compile_reference(args.case,args.mapping,args.out_dir,
                                       materialize=args.materialize),indent=2))


if __name__=="__main__":
    main()
