"""Q16: source-grounded month-range exceptions through a composed Service path.

The annotated source-only oracle remains independent from the mapping.
For candidate execution, a source-backed CalendarDateRule identity is
projected as a *verification witness*, allowing transformed exception
codes to be checked against the actual RDF IRI for each (service,date).
The internal witness is removed before comparing the annotated answer.
"""
from __future__ import annotations

import argparse
import copy
from datetime import date, timedelta
import json
from pathlib import Path

from kgc_eval import cq_remaining_audit as remaining
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_frequency_windows as transforms
from kgc_eval.cq_sparql_executor import execute_query_ir


ANNOTATIONS = remaining.ANNOTATIONS
MAPPING = remaining.MAPPING
SOURCE = remaining.SOURCE
MANIFEST = remaining.MANIFEST
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedMonthExceptions(ValueError):
    pass


def require(ok: bool, message: str):
    if not ok:
        raise UnsupportedMonthExceptions(message)


def question(annotations: Path = ANNOTATIONS):
    import yaml
    data = yaml.safe_load(Path(annotations).read_text(encoding="utf-8"))
    matches = [q for q in data["questions"] if q["id"] == "Q16"]
    require(len(matches) == 1, "Expected unique month-exception CQ annotation")
    q = matches[0]
    require(q["answer"]["kind"] == "rows"
            and q["answer"]["distinct"] is True
            and q["answer"]["select"] == ["route", "service", "date", "change_type"]
            and q["parameters"].keys() == {"month"}
            and len(q["source"]["joins"]) == 1
            and q["source"]["joins"][0]["kind"] == "inner"
            and len(q["derivations"]) == 1
            and q["derivations"][0]["method"] == "date_in_month"
            and q["derivations"][0]["inputs"] == ["e.date", "month"]
            and q["derivations"][0]["name"] == "month_match"
            and q["conditions"] == [{
                "operator": "eq",
                "left": "month_match",
                "right": {"literal": True}
            }], "Unreviewed Q16 annotation shape changed")
    return q


def month_bounds(month: str) -> tuple[str, str]:
    require(isinstance(month, str) and len(month) == 7
            and month[4] == "-", "Month must have YYYY-MM shape")
    try:
        year = int(month[:4])
        m = int(month[5:])
        first = date(year, m, 1)
        end = date(year + int(m == 12), (m % 12) + 1, 1)
    except (ValueError, OverflowError) as exc:
        raise UnsupportedMonthExceptions("Month is outside valid Gregorian dates") from exc
    require(first.isoformat()[:7] == month,
            "Month must have exactly YYYY-MM form")
    return first.isoformat(), end.isoformat()


def source_oracle(q: dict, source_root: Path, month: str) -> tuple[list[tuple], dict]:
    bounds = month_bounds(month)
    answer, evidence = remaining._answers(q, source_root, {"month": month})
    return answer, {
        **evidence,
        "source_month_bounds": {
            "inclusive_start": bounds[0], "exclusive_end": bounds[1]
        },
        "source_gold_uses_candidate_mapping": False,
        "interpretation": "all exception additions and removals, distinct route/service/date/change",
    }


def candidate_question(q: dict) -> dict:
    """Remove only the validated month derivation and add one identity witness.

    The 'change' resource identity already exists in the source annotation.
    Project it internally so the executor verifies transformed exception-type
    IRIs against their specific source CalendarDateRule record, not a global
    codebook whose correct value might accidentally hide wrong RDF data.
    """
    adapted = copy.deepcopy(q)
    adapted["derivations"] = []
    adapted["conditions"] = []
    adapted["parameters"] = {}
    require("change" in adapted["source"]["entity_roles"],
            "Missing source-backed calendar change identity")
    require(adapted["source"]["entity_roles"]["change"]["identity_columns"] ==
            ["service_id", "date"],
            "Unexpected calendar exception composite identity")
    adapted["answer"]["select"] = list(q["answer"]["select"]) + ["change"]
    return adapted


def build_plan(q: dict, mapping: Path, prefixes: Path,
               manifest: Path, month: str, *, source_root: Path | None = None):
    start, end = month_bounds(month)
    adapted = candidate_question(q)
    plan = provenance.resolve(
        adapted, shared.mapping_rows(mapping), shared.rdf_prefixes(prefixes),
        provenance.load_lineage(manifest), {},
        source_manifest=manifest,
        allow_identity_verified_output_transforms=True,
        allow_composed_join_witnesses=True,
        allow_mixed_join_witnesses=True,
        allow_shared_parent_witnesses=True,
        fk_source_root=source_root,
    )
    require(len(plan["composed_join_proofs"]) + len(plan["mixed_join_proofs"])
            + len(plan["shared_parent_join_proofs"])
            + len(plan.get("cross_source_template_proofs", [])) == 1,
            "Q16 requires one documented composed, shared-parent, mixed or shared-template Service source join")
    require(plan["values"]["date"]["function"] == ""
            and not plan["values"]["date"]["related_class"],
            "Date must be represented as a direct RDF literal")
    code = plan["values"]["change_type"]
    direct = not code["function"] and not code["related_class"] and code["object_term_type"] in {"", "rr:Literal"}
    require(direct or code["function"] == "kgc:enumIRI", "Unsupported change-code representation")
    vocab = shared.rdf_prefixes(prefixes)
    date_type = plan["values"]["date"]["datatype"]
    date_type = shared.rdf_iri(date_type, vocab) if date_type else None
    xsd = "http://www.w3.org/2001/XMLSchema#"
    require(date_type in {None, xsd + "string", xsd + "date"} and not plan["values"]["date"]["language"],
            "Unsupported exception-date representation")
    date_expr = shared.var("date")
    if date_type != xsd + "date":
        date_expr = shared.ScalarCall("iso_midnight", (date_expr,))
        start, end = start + "T00:00:00", end + "T00:00:00"
    ir = provenance.build_query_ir(adapted, plan)
    if direct:
        dtype = shared.rdf_iri(code["datatype"], vocab) if code["datatype"] else None
        require(dtype in {None, xsd + "string", xsd + "integer", xsd + "nonNegativeInteger"},
                "Unsupported exception-code datatype")
        ir.comparisons.append(shared.literal_guard("change_type", dtype, code["language"]))
    if date_type != xsd + "date":
        ir.comparisons.append(shared.literal_guard("date", date_type))
    ir.comparisons.extend([
        shared.Comparison(
            date_expr, ">=",
            shared.literal(start, xsd + ("date" if date_type == xsd + "date" else "dateTime"))),
        shared.Comparison(
            date_expr, "<",
            shared.literal(end, xsd + ("date" if date_type == xsd + "date" else "dateTime"))),
    ])
    # Range filter only needs the actual projected date variable; the enum
    # mapping remains a normal RDF value triple, verified after execution.
    rewritten = shared.optimize_bound_type_constraints(ir)
    return adapted, plan, ir, {
        "start_inclusive": start,
        "end_exclusive": end,
        "verified_internal_subject_role": "change",
        "source_join_mode": ("shared_parent" if plan["shared_parent_join_proofs"]
                             else "mixed" if plan["mixed_join_proofs"]
                             else "shared_template" if plan.get("cross_source_template_proofs")
                             else "composed"),
        "rewritten_bound_type_constraints": rewritten,
    }


def run(*, annotations: Path = ANNOTATIONS, source_root: Path = SOURCE,
        mapping: Path = MAPPING, prefixes: Path = PREFIXES,
        manifest: Path = MANIFEST, graph: Path = GRAPH,
        month: str = "2017-08",
        out_dir: Path = Path("reports/cq_unified/Q16"),
        timeout: int = 90) -> dict:
    q = question(annotations)
    gold, oracle = source_oracle(q, source_root, month)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**oracle, "rows": [
            [list(v) if isinstance(v, tuple) else str(v) for v in row]
            for row in gold
        ]}, indent=2) + "\n", encoding="utf-8")
    try:
        adapted, plan, ir, options = build_plan(
            q, mapping, prefixes, manifest, month, source_root=source_root)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n", encoding="utf-8")
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps(options, indent=2) + "\n", encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Source-mapped calendar month range"),
            encoding="utf-8")
        req = provenance.requirements(adapted, {})
        _, original_records, trace = provenance.source_oracle(
            adapted, req, source_root, {})
        role_lookups = {}
        for role in ("route", "service", "change"):
            spec = adapted["source"]["entity_roles"][role]
            template = plan["nodes"][plan["roles"][role]]["template"]
            require(set(shared.TEMPLATE.findall(template)) ==
                    set(spec["identity_columns"]),
                    "Cannot align " + role + " to its original composite source identity")
            role_lookups[role] = shared.role_iri_lookup(
                original_records[spec["source"]], template,
                spec["identity_columns"])
        value_checks, check_evidence = transforms.source_value_checks(
            adapted, plan, original_records)
        expected_checks = {"change_type"} if plan["values"]["change_type"]["function"] else set()
        require(set(value_checks) == expected_checks,
                "Exception code verification was not established")
        (out_dir / "03b_source_alignment.json").write_text(
            json.dumps({
                "role_identity_counts": {
                    role: len(lookup) for role, lookup in role_lookups.items()
                },
                "source_value_checks": check_evidence,
                "original_source_trace": trace,
            }, indent=2) + "\n", encoding="utf-8")
        execution = execute_query_ir(
            graph, ir, role_lookups,
            source_value_checks=value_checks,
            timeout_seconds=timeout)
        if execution["status"] != "ok":
            result = {
                "cq_id": "Q16",
                "status": execution["status"],
                "source_count": len(gold),
                "reason": execution["reason"],
                "execution_backend": execution["backend"],
            }
        else:
            # Remove only the additional source-proven identity witness.
            # It must not change the answer's distinct multiplicities.
            normalized = [
                tuple(row[:len(q["answer"]["select"])])
                for row in execution["rows"]
            ]
            # A candidate that returns multiple internal exceptions with one
            # identical external output is represented once in annotated DISTINCT.
            normalized = sorted(set(normalized), key=repr)
            compared = shared.compare_rows(gold, normalized, distinct=True)
            result = {
                "cq_id": "Q16",
                "status": compared["status"],
                "source_count": len(gold),
                "candidate_count": len(normalized),
                "internal_candidate_row_count": len(execution["rows"]),
                "missing_count": len(compared["missing"]),
                "extra_count": len(compared["extra"]),
                "missing_examples": [str(row) for row in compared["missing"][:15]],
                "extra_examples": [str(row) for row in compared["extra"][:15]],
                "comparison_policy": "source-aligned distinct rows after verified internal identity projection",
                "execution_backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok" else {
                "backend": execution["backend"],
                "raw_count": execution["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedMonthExceptions, provenance.MatchingFailure,
            shared.QueryPlanError) as exc:
        result = {
            "cq_id": "Q16",
            "status": exc.kind if isinstance(exc, provenance.MatchingFailure)
                      else "unsupported",
            "source_count": len(gold), "reason": str(exc),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--month", default="2017-08")
    p.add_argument("--out-dir", type=Path, default=Path("reports/cq_unified/Q16"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--graph", type=Path, default=GRAPH)
    a = p.parse_args()
    result = run(month=a.month, out_dir=a.out_dir, timeout=a.timeout,
                 mapping=a.mapping, graph=a.graph)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
