"""Q03 optional accessibility: source-grounded candidate-vocabulary reconstruction.

The source annotation selects Location identity plus OPTIONAL accessibility,
filtered by a source-code location type. Candidate predicates, classes and
source-code-to-RDF-IRI dictionaries are extracted from BLINKG mapping rows.
Neither predicate names nor enum IRI values are hard-coded.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import yaml

from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
SOURCE = Path("datasets/gtfs_compact/InputData")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedOptionalRows(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise UnsupportedOptionalRows(reason)


def load_question(path: Path = ANNOTATIONS, cq_id: str = "Q03") -> dict:
    matches = [
        q for q in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
        if q["id"] == cq_id
    ]
    require(len(matches) == 1, "Expected exactly one Q03 annotation")
    q = matches[0]
    require(q["answer"]["kind"] == "rows" and q["answer"]["distinct"],
            "Optional-row fragment requires distinct rows")
    require(len(q["answer"]["select"]) == 2 and
            len(q["answer"].get("optional", [])) == 1 and
            q["answer"]["optional"][0] in q["answer"]["select"],
            "Expected one nullable projected value")
    require(len(q["source"]["tables"]) == 1 and
            not q["source"]["joins"] and not q["derivations"],
            "Only source-local optional values are supported")
    roles = q["source"]["entity_roles"]
    projected_roles = [name for name in q["answer"]["select"] if name in roles]
    require(len(projected_roles) == 1, "Expected one projected entity role")
    role = projected_roles[0]
    require(len(roles[role]["identity_columns"]) == 1,
            "Composite source identity is not supported")
    require(len(q["conditions"]) == 1 and
            q["conditions"][0]["operator"] == "eq" and
            "parameter" in q["conditions"][0]["right"],
            "Expected one parameterized source-code equality")
    return q


def source_context(q: dict) -> dict:
    alias, source_spec = next(iter(q["source"]["tables"].items()))
    roles = q["source"]["entity_roles"]
    role = next(name for name in q["answer"]["select"] if name in roles)
    optional = q["answer"]["optional"][0]
    condition = q["conditions"][0]
    require(optional in q["source"]["value_bindings"],
            "Optional projected value must be source-grounded")
    require(condition["left"].startswith(alias + "."),
            "Filter must use annotated source table")
    col = condition["left"].split(".", 1)[1]
    parameter = condition["right"]["parameter"]
    require(parameter in q["parameters"], "Missing declared parameter")
    require(q["source"]["value_bindings"][optional]["source"] == alias,
            "Optional value must be on source identity table")
    return {
        "file": source_spec["file"],
        "role": role,
        "key": roles[role]["identity_columns"][0],
        "optional": optional,
        "value_column": q["source"]["value_bindings"][optional]["column"],
        "filter_column": col,
        "parameter": parameter,
    }


def records(source_root: Path, filename: str):
    with (Path(source_root) / filename).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def source_oracle(q: dict, source_root: Path, params: dict) -> tuple[list[tuple], dict]:
    ctx = source_context(q)
    require(set(params) == {ctx["parameter"]}, "Exactly one named location-type parameter required")
    parameter = str(params[ctx["parameter"]])
    rows = records(source_root, ctx["file"])
    gold = set()
    for record in rows:
        require(record[ctx["key"]], "Blank source identity")
        if record[ctx["filter_column"]] == parameter:
            raw = record[ctx["value_column"]]
            gold.add(((record[ctx["key"]],), raw if raw != "" else None))
    answer = sorted(gold, key=str)
    return answer, {
        "file": ctx["file"],
        "input_row_count": len(rows),
        "matching_source_rows": len(answer),
        "null_accessibility_rows": sum(row[1] is None for row in answer),
        "parameter": {ctx["parameter"]: parameter},
        "interpretation": "source code 0 is retained as 0, not silently converted to unknown/null",
        "independent_of_candidate_mapping_and_rdf": True,
    }


def mapping_plan(q: dict, mapping: Path, prefixes: Path, params: dict, source_records=()) -> dict:
    ctx = source_context(q)
    require(set(params) == {ctx["parameter"]}, "Missing/extra runtime parameter")
    rows = shared.mapping_rows(mapping)
    registry = shared.rdf_prefixes(prefixes)
    def direct(column):
        return [r for r in rows if shared.data_reference(r) ==
                (ctx["file"], column) and not r["Join"].strip() and
                r["Entity Class"].strip() and r["Subject Generation"].strip()]
    identities = [
        r for r in direct(ctx["key"])
        if not r["Function Name"].strip() and
        set(shared.TEMPLATE.findall(r["Subject Generation"])) == {ctx["key"]}
    ]
    carrier_ids = {(r["Entity Class"], r["Subject Generation"]) for r in identities}
    require(len(carrier_ids) == 1,
            "Missing/ambiguous source-backed identity carrier")
    cls, template = next(iter(carrier_ids))
    def one(column):
        eligible = [r for r in direct(column) if r["Entity Class"] == cls and
                    r["Subject Generation"] == template]
        require(len(eligible) == 1, "Missing/ambiguous mapped source column " + column)
        return eligible[0]
    filt, opt = one(ctx["filter_column"]), one(ctx["value_column"])
    shared_code_domains = set()

    def codebook(row, column):
        if (not row["Function Name"].strip() and not row["Function Output"].strip()
                and not row["Related Entity Class"].strip()
                and row.get("Object Term Type", "").strip() in {"", "rr:Literal"}
                and not row["Language Annotations"].strip()):
            dt = shared.rdf_iri(row["Datatype"], registry) if row["Datatype"] else shared.XSD_STRING
            require(dt in {shared.XSD_STRING, "http://www.w3.org/2001/XMLSchema#integer"},
                    "Unsupported literal code datatype")
            # A predicate may carry both zone identifiers and boarding codes.
            # Check for overlapping domains before filtering to the GTFS codes.
            for other in rows:
                if (not other["Ontology Property"] or other["Subject Generation"] != template or
                        shared.rdf_iri(other["Ontology Property"], registry) != shared.rdf_iri(row["Ontology Property"], registry)
                        or shared.data_reference(other) == shared.data_reference(row)):
                    continue
                if other["Join"] or shared.is_enum_function(other["Function Name"]) or other["Language Annotations"]:
                    continue
                other_dt = shared.rdf_iri(other["Datatype"], registry) if other["Datatype"] else shared.XSD_STRING
                if other_dt == dt:
                    ref = shared.data_reference(other)
                    require(ref is not None, "Missing source provenance for shared predicate")
                    file, field = ref
                    require(file == ctx["file"] and source_records and not other["Function Name"]
                            and all(field in r and r[field] not in {"0", "1", "2"} for r in source_records),
                            "Overlapping source fields on the same RDF predicate and datatype")
                    shared_code_domains.add(column)
            return {}
        try:
            return shared.enum_codebook(
                row["Function Name"].strip(), row["Function Output"],
                datatype=row["Datatype"].strip(),
                language=row["Language Annotations"].strip(),
                term_type=(row.get("Object Term Type") or "").strip(),
                join=row["Join"].strip())
        except shared.QueryPlanError as exc:
            raise UnsupportedOptionalRows(f"{column}: {exc}") from exc
    filter_codes = codebook(filt, ctx["filter_column"])
    value_codes = codebook(opt, ctx["value_column"])
    require(not filter_codes or str(params[ctx["parameter"]]) in filter_codes,
            "No mapped RDF code for requested filter value")
    return {
        "role": {"name": ctx["role"], "class": shared.rdf_iri(cls, registry),
                 "template": template, "source": ctx["file"],
                 "key": ctx["key"]},
        "filter": {
            "predicate": shared.rdf_iri(filt["Ontology Property"], registry),
            "code": filter_codes.get(str(params[ctx["parameter"]]), str(params[ctx["parameter"]])),
            "literal": not filter_codes,
            "datatype": shared.rdf_iri(filt["Datatype"], registry) if filt["Datatype"] else None,
            "source_column": ctx["filter_column"], "mapping_line": filt["_line"],
        },
        "optional": {
            "name": ctx["optional"],
            "predicate": shared.rdf_iri(opt["Ontology Property"], registry),
            "codebook": value_codes,
            "shared_code_domain": ctx["value_column"] in shared_code_domains,
            "datatype": shared.rdf_iri(opt["Datatype"], registry) if opt["Datatype"] else None,
            "source_column": ctx["value_column"], "mapping_line": opt["_line"],
        },
        "annotation_scope": "one projected entity and one optional source-code value",
    }


def query_ir(plan: dict) -> shared.QueryIR:
    role, value = plan["role"], plan["optional"]
    f = plan["filter"]
    filter_term = shared.var("locationCode") if f.get("literal") else shared.iri(f["code"])
    value_var = shared.var(value["name"])
    return shared.QueryIR(
        comparisons=([shared.literal_guard("locationCode", f["datatype"]),
                      shared.Comparison(shared.ScalarCall("str", (filter_term,)), "=", shared.literal(f["code"]))]
                     if f.get("literal") else []),
        select=[role["name"], value["name"]], distinct=True,
        triples=[
            shared.Triple(shared.var(role["name"]), shared.rdf_type(),
                          shared.iri(role["class"])),
            shared.Triple(shared.var(role["name"]),
                          shared.iri(plan["filter"]["predicate"]),
                          filter_term,
                          mapping_line=plan["filter"]["mapping_line"]),
        ],
        optional_patterns=[
            shared.GraphPattern(triples=(
                shared.Triple(shared.var(role["name"]),
                              shared.iri(value["predicate"]),
                              shared.var(value["name"]),
                              mapping_line=value["mapping_line"]),
            ), comparisons=() if value["codebook"] else (shared.literal_guard(value["name"], value["datatype"]),),
                regex_filters=() if not value.get("shared_code_domain") else (
                    shared.RegexFilter(shared.ScalarCall("str", (value_var,)), "^[012]$"),)),
        ],
        optional_select=[value["name"]],
    )


def run(*, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        prefixes: Path = PREFIXES, source_root: Path = SOURCE,
        graph: Path = GRAPH, params: dict | None = None,
        out_dir: Path = Path("reports/cq_unified/Q03"),
        timeout: int = 90) -> dict:
    q = load_question(annotations)
    ctx = source_context(q)
    params = params or {}
    require(set(params) == {ctx["parameter"]}, "Q03 requires exactly one parameter")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, evidence = source_oracle(q, source_root, params)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**evidence, "answer_rows": gold}, indent=2) + "\n",
        encoding="utf-8")
    try:
        source_records = records(source_root, ctx["file"])
        plan = mapping_plan(q, mapping, prefixes, params, source_records)
        tree = query_ir(plan)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(tree), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(tree, comment="Q03 optional source-grounded enum value"),
            encoding="utf-8")
        identity_lookup = shared.role_iri_lookup(
            source_records, plan["role"]["template"], [ctx["key"]])
        codebook = plan["optional"]["codebook"]
        inverse = {v: k for k, v in codebook.items()}
        executed = execute_query_ir(
            graph, tree, {ctx["role"]: identity_lookup},
            value_lookups={ctx["optional"]: inverse} if inverse else {},
            timeout_seconds=timeout)
        if executed["status"] != "ok":
            report = {
                "cq_id": "Q03", "status": executed["status"],
                "reason": executed["reason"],
                "source_count": len(gold), "execution_backend": executed["backend"],
            }
        else:
            if not codebook:
                for detail in executed["details"]:
                    term = detail["rdf_bindings"][ctx["optional"]]
                    if term["kind"] == "literal":
                        detail["normalized_row"] = (detail["normalized_row"][0], term["value"])
                executed["rows"] = [d["normalized_row"] for d in executed["details"]]
            comparison = shared.compare_rows(
                gold, executed["rows"], distinct=True)
            report = {
                "cq_id": "Q03", "status": comparison["status"],
                "source_count": len(gold),
                "candidate_count": len(executed["rows"]),
                "missing_count": len(comparison["missing"]),
                "extra_count": len(comparison["extra"]),
                "missing_examples": [str(x) for x in comparison["missing"][:15]],
                "extra_examples": [str(x) for x in comparison["extra"][:15]],
                "execution_backend": executed["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(executed["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(executed if executed["status"] != "ok"
                       else {"backend": executed["backend"],
                             "raw_count": executed["raw_count"],
                             "timeout_seconds": timeout},
                       indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedOptionalRows, shared.QueryPlanError) as exc:
        report = {
            "cq_id": "Q03", "status": "unsupported",
            "reason": str(exc), "source_count": len(gold),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--param", default="1",
                   help="Annotated location_type_code; defaults to 1=station")
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q03"))
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args()
    report = run(params={"location_type_code": args.param},
                 out_dir=args.out_dir, timeout=args.timeout)
    print(json.dumps(report, indent=2))
    if report["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
