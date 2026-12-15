"""Reusable source-key-grounded COUNT(DISTINCT entity) / equality CQ fragment.

Supports an annotated scalar COUNT over a source entity role, with one equality
parameter mapped either to a direct literal predicate or to an object link
whose target IRI template is reconstructible from a declared source join.

No GTFS vocabulary, source table name, or agency-specific predicate is
hard-coded in the planner. The CQ annotation supplies source requirements.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
import json
from pathlib import Path

import yaml

from kgc_eval import cq_shared as shared
from kgc_eval import cq_provenance as provenance
from kgc_eval.cq_sparql_executor import execute_query_ir


DEFAULT_ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
DEFAULT_MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
DEFAULT_PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
DEFAULT_SOURCE_ROOT = Path("datasets/gtfs_compact/InputData")
DEFAULT_GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedScalarCount(ValueError):
    """CQ or mapping falls outside the explicitly supported scalar fragment."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise UnsupportedScalarCount(message)


def load_question(path: Path, cq_id: str = "Q06") -> dict:
    items = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
    matches = [item for item in items if item.get("id") == cq_id]
    require(len(matches) == 1, f"Exactly one annotation required for {cq_id}")
    q = matches[0]
    source = q["source"]
    roles = source["entity_roles"]
    answers = q["answer"]
    require(answers["kind"] == "scalar" and len(answers["select"]) == 1,
            "Scalar COUNT requires exactly one projected output")
    aggregations = answers.get("aggregate", [])
    require(len(aggregations) == 1 and
            aggregations[0]["name"] == answers["select"][0] and
            aggregations[0]["function"] == "count_distinct",
            "Only scalar count_distinct of an identity role is supported")
    entity_role = aggregations[0]["of"]
    require(entity_role in roles and len(roles[entity_role]["identity_columns"]) == 1,
            "Count operand requires a source-backed single-column identity")
    require(not source.get("joins") and not q.get("derivations"),
            "Scalar COUNT fragment cannot require joins or derivations")
    require(len(q.get("conditions", [])) == 1,
            "Scalar COUNT fragment currently supports one filter")
    condition = q["conditions"][0]
    require(condition["operator"] == "eq" and
            isinstance(condition["right"], dict) and
            set(condition["right"]) == {"parameter"},
            "Only equality to an annotated parameter is supported")
    require(condition["right"]["parameter"] in q["parameters"] and
            len(q["parameters"]) == 1,
            "Exactly one declared runtime parameter is required")
    source_alias, source_column = condition["left"].split(".", 1)
    require(source_alias in source["tables"], "Filter references unknown source alias")
    entity_alias = roles[entity_role]["source"]
    require(entity_alias == source_alias,
            "Filter and count identity must share the same source table")
    require(source_column in source["tables"][source_alias]["columns"],
            "Filter source column is not declared")
    require(roles[entity_role]["identity_columns"][0] in
            source["tables"][entity_alias]["columns"],
            "Identity column not declared in source")
    return q


def _binding(q: dict) -> tuple[str, str, str, str, str]:
    spec = q["answer"]["aggregate"][0]
    role = spec["of"]
    identity_alias = q["source"]["entity_roles"][role]["source"]
    file = q["source"]["tables"][identity_alias]["file"]
    key = q["source"]["entity_roles"][role]["identity_columns"][0]
    filter_column = q["conditions"][0]["left"].split(".", 1)[1]
    parameter_name = q["conditions"][0]["right"]["parameter"]
    return file, key, filter_column, role, parameter_name


def source_oracle(q: dict, source_root: Path, parameter: str) -> tuple[list[tuple], dict]:
    """Independent source truth, without RDF or any candidate mapping input."""
    file, key, filter_column, _, param_name = _binding(q)
    with (Path(source_root) / file).open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    require(all(key in row and filter_column in row for row in rows),
            "Original source does not contain required columns")
    matches = sorted({row[key] for row in rows if row[filter_column] == parameter
                      and row[key]})
    require(all(row[key] for row in rows),
            "Original source contains an empty entity identity")
    return [(len(matches),)], {
        "source": file,
        "source_identity_column": key,
        "source_filter_column": filter_column,
        "parameter": {param_name: parameter},
        "count_distinct": len(matches),
        "source_identifiers": matches,
        "input_row_count": len(rows),
        "independent_of_mapping_and_rdf": True,
    }


def build_plan(q: dict, mapping: Path, prefixes: Path, parameter: str) -> dict:
    """Find one identity carrier and one provenance-justified equality path."""
    require(bool(parameter), "Scalar COUNT parameter must be nonempty")
    file, key, filter_column, role, param_name = _binding(q)
    rows = shared.mapping_rows(mapping)
    vocab = shared.rdf_prefixes(prefixes)
    identity_rows = [
        row for row in rows
        if shared.data_reference(row) == (file, key) and
        not row["Join"].strip() and
        not row["Function Name"].strip() and
        row["Subject Generation"].strip() and row["Entity Class"].strip() and
        set(shared.TEMPLATE.findall(row["Subject Generation"])) == {key}
    ]
    identities = {
        (r["Entity Class"], r["Subject Generation"]) for r in identity_rows
    }
    if len(identities) > 1:
        filter_carriers = {(r["Entity Class"], r["Subject Generation"]) for r in rows
                           if shared.data_reference(r) == (file, filter_column)}
        identities &= filter_carriers
    require(len(identities) == 1,
            "Missing or ambiguous source-backed COUNT entity class/template")
    cls, template = next(iter(identities))
    require(set(shared.TEMPLATE.findall(template)) == {key},
            "COUNT identity requires IRI template keyed by source identity")
    filters = [
        row for row in rows
        if shared.data_reference(row) == (file, filter_column) and
        row["Entity Class"] == cls and
        row["Subject Generation"] == template
    ]
    require(len(filters) == 1,
            "Missing or ambiguous mapping of scalar equality source column")
    filter_row = filters[0]
    require(not filter_row["Function Name"].strip(),
            "Equality filter has unsupported mapping-side transformation")
    mapping_predicate = shared.rdf_iri(filter_row["Ontology Property"], vocab)
    if filter_row["Join"].strip():
        require(bool(filter_row["Related Entity Class"].strip()),
                "Object mapping has no target class")
        conditions = provenance.join_conditions(filter_row["Join"], {})
        require(len(conditions) == 1,
                "Scalar equality supports one source-foreign-key relationship")
        condition = conditions[0]
        require(condition["child_source"] == file and
                condition["child"] == filter_column and
                condition["parent"] and condition["parent_source"] != file,
                "Scalar equality relationship does not join the required source column")
        parents = [
            row for row in rows
            if shared.data_reference(row) ==
            (condition["parent_source"], condition["parent"]) and
            not row["Join"].strip() and
            row["Entity Class"] == filter_row["Related Entity Class"] and
            not row["Function Name"].strip() and row["Subject Generation"].strip()
        ]
        parent_templates = {r["Subject Generation"] for r in parents}
        require(len(parent_templates) == 1,
                "Missing or ambiguous source-key-backed relationship target IRI")
        parent_template = next(iter(parent_templates))
        require(set(shared.TEMPLATE.findall(parent_template)) ==
                {condition["parent"]},
                "Parameterized relationship target IRI requires additional source keys")
        target = shared.TEMPLATE.sub(lambda _: parameter, parent_template)
        shared.iri(target)
        value = {"kind": "iri", "term": target,
                 "target_template": parent_template,
                 "join": filter_row["Join"],
                 "source_parameter": param_name}
    else:
        require(not filter_row["Related Entity Class"].strip(),
                "Unjoined relation target cannot be interpreted as a literal")
        datatype = filter_row["Datatype"].strip()
        datatype_iri = shared.rdf_iri(datatype, vocab) if datatype else None
        require(
            datatype_iri in {None, "http://www.w3.org/2001/XMLSchema#string"},
            "Scalar equality source parameter currently requires a lexical string mapping"
        )
        require(not filter_row.get("Object Term Type", "").strip() or
                filter_row["Object Term Type"].strip() in {"rr:Literal"},
                "Scalar equality cannot treat source text as an IRI")
        value = {"kind": "literal", "term": parameter,
                 "datatype": datatype_iri,
                 "source_parameter": param_name}
    return {
        "operator": "count_distinct_with_source_parameter_equality",
        "identity": {"role": role, "class": shared.rdf_iri(cls, vocab),
                     "template": template, "source": file,
                     "source_key": key,
                     "mapping_lines": [r["_line"] for r in identity_rows]},
        "filter": {"predicate": mapping_predicate,
                   "source": file, "source_column": filter_column,
                   "mapping_line": filter_row["_line"],
                   "value": value},
        "result_variable": q["answer"]["select"][0],
        "scope": "single_table_source_role__direct_literal_or_fk_iri",
    }


def build_query_ir(plan: dict) -> shared.QueryIR:
    entity = plan["identity"]
    filt = plan["filter"]
    value = filt["value"]
    if value["kind"] == "iri":
        term = shared.iri(value["term"])
    elif value["kind"] == "literal":
        term = shared.literal(value["term"], datatype=value["datatype"])
    else:
        raise UnsupportedScalarCount("Unrecognized mapping value encoding")
    return shared.QueryIR(
        select=[plan["result_variable"]],
        triples=[
            shared.Triple(shared.var(entity["role"]), shared.rdf_type(),
                          shared.iri(entity["class"])),
            shared.Triple(shared.var(entity["role"]),
                          shared.iri(filt["predicate"]), term,
                          mapping_line=filt["mapping_line"]),
        ],
        aggregate=shared.Aggregate(
            output=plan["result_variable"],
            function="count", operand=entity["role"], distinct=True),
    )


def run(*, annotations: Path = DEFAULT_ANNOTATIONS, cq_id: str = "Q06",
        mapping: Path = DEFAULT_MAPPING, source_root: Path = DEFAULT_SOURCE_ROOT,
        graph: Path = DEFAULT_GRAPH, prefixes: Path = DEFAULT_PREFIXES,
        out_dir: Path = Path("reports/cq_unified/Q06"),
        parameters: dict[str, str] | None = None,
        timeout: int = 60) -> dict:
    q = load_question(annotations, cq_id)
    _, _, _, _, name = _binding(q)
    parameters = parameters or {}
    if set(parameters) != {name} or not parameters[name]:
        raise ValueError(f"{cq_id} requires --param {name}=VALUE")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, source_report = source_oracle(q, source_root, parameters[name])
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps(source_report, indent=2) + "\n", encoding="utf-8")
    try:
        plan = build_plan(q, mapping, prefixes, parameters[name])
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        query_ir = build_query_ir(plan)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(query_ir), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(query_ir, comment=f"{cq_id} mapped source-key scalar COUNT"),
            encoding="utf-8")
        execution = execute_query_ir(graph, query_ir, {}, timeout_seconds=timeout)
        if execution["status"] != "ok":
            result = {
                "cq_id": cq_id, "status": execution["status"],
                "reason": execution["reason"], "source_count": gold[0][0],
                "execution_backend": execution["backend"],
            }
        else:
            require(len(execution["rows"]) == 1 and
                    len(execution["rows"][0]) == 1,
                    "Scalar COUNT requires exactly one result row")
            count = execution["rows"][0][0]
            comparison = shared.compare_rows(gold, execution["rows"], distinct=True)
            result = {
                "cq_id": cq_id,
                "status": comparison["status"],
                "source_count": gold[0][0],
                "candidate_count": int(count),
                "execution_backend": execution["backend"],
                "missing": [list(map(str, row)) for row in comparison["missing"]],
                "extra": [list(map(str, row)) for row in comparison["extra"]],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok"
                       else {"backend": execution["backend"],
                             "raw_count": execution["raw_count"],
                             "timeout_seconds": timeout}, indent=2,
                       default=str) + "\n", encoding="utf-8")
    except (UnsupportedScalarCount, shared.QueryPlanError,
            provenance.MatchingFailure) as exc:
        result = {"cq_id": cq_id, "status": "unsupported",
                  "reason": str(exc), "source_count": gold[0][0],
                  "note": "Missing reconstruction evidence is not a zero answer"}
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    p.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    p.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    p.add_argument("--graph", type=Path, default=DEFAULT_GRAPH)
    p.add_argument("--prefixes", type=Path, default=DEFAULT_PREFIXES)
    p.add_argument("--out-dir", type=Path, default=Path("reports/cq_unified/Q06"))
    p.add_argument("--param", action="append", default=[])
    p.add_argument("--timeout", type=int, default=60)
    args = p.parse_args()
    parameters = {}
    for item in args.param:
        if "=" not in item:
            p.error("--param requires NAME=VALUE")
        k, v = item.split("=", 1)
        if not k or not v or k in parameters:
            p.error("--param needs unique nonempty NAME=VALUE")
        parameters[k] = v
    result = run(annotations=args.annotations, mapping=args.mapping,
                 source_root=args.source_root, graph=args.graph,
                 prefixes=args.prefixes, out_dir=args.out_dir,
                 parameters=parameters, timeout=args.timeout)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
