"""Source-grounded frequency-window multiset CQ using generic provenance QueryIR.

The original CSV oracle is independent from candidate mapping/RDF. Candidate
route attributes are verified against original source-key-scoped values before
inverse decoding; altered uppercase lexical values or enum IRIs remain answer
mismatches. Frequency IRI injectivity is checked before SPARQL execution,
because RDF sets cannot represent duplicate events collapsed into one IRI.
"""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path

import yaml

from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_shared as shared
from kgc_eval import cq_multihop_rows as multihop
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = multihop.ANNOTATIONS
MAPPING = multihop.MAPPING
PREFIXES = multihop.PREFIXES
SOURCE = multihop.SOURCE
MANIFEST = multihop.MANIFEST
GRAPH = multihop.GRAPH


class UnsupportedFrequencyRows(ValueError):
    pass


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise UnsupportedFrequencyRows(reason)


def question(path: Path = ANNOTATIONS, cq_id: str = "Q17") -> dict:
    matches = [
        q for q in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
        if q["id"] == cq_id
    ]
    require(len(matches) == 1, "Expected exactly one annotated source query")
    q = matches[0]
    require(q["answer"]["kind"] == "rows"
            and q["answer"]["distinct"] is False
            and not q.get("derivations")
            and not q.get("conditions")
            and not q.get("parameters")
            and not q["answer"].get("order_by"),
            "Frequency window fragment requires unfiltered multiset source rows")
    require(len(q["source"]["joins"]) == 2
            and all(j["kind"] == "inner" for j in q["source"]["joins"]),
            "Frequency window fragment requires two inner source joins")
    require(len(q["source"]["entity_roles"]) == 2,
            "Frequency fragment requires two source identity roles")
    return q


def oracle(q: dict, source_root: Path) -> tuple[list[tuple], dict, dict]:
    req = provenance.requirements(q, {})
    rows, records, trace = provenance.source_oracle(q, req, source_root, {})
    require(len(rows) > 0, "Missing independent source frequency windows")
    # Verify the independent source answer bag, not only its cardinality.
    # Multiple windows per trip are legitimate; each original row counts.
    return rows, records, {
        "answer_count": len(rows),
        "distinct_answer_count": len(set(rows)),
        "trace": trace,
        "independent_of_candidate_mapping_and_rdf": True,
        "frequency_windows_not_expanded_to_departures": True,
    }


def _source_table_for_value(q: dict, name: str) -> tuple[str, str]:
    spec = q["source"]["value_bindings"][name]
    return q["source"]["tables"][spec["source"]]["file"], spec["column"]


def frequency_identity_proof(q: dict, plan: dict, records: dict) -> dict:
    """Require the mapping-derived Frequency IRI to preserve row occurrences.

    No RDF vocabulary name is built into the proof; locate the value carrier
    by the annotation's frequency start/end source references.
    """
    a, b = ("frequency_start", "frequency_end")
    require(a in plan["values"] and b in plan["values"],
            "Frequency interval lacks mapped source values")
    first, second = plan["values"][a], plan["values"][b]
    require(first["node"] == second["node"],
            "Frequency start/end do not share a source record carrier")
    node = plan["nodes"][first["node"]]
    file, start_col = _source_table_for_value(q, a)
    _, end_col = _source_table_for_value(q, b)
    require(node["source"] == file,
            "Frequency source record carrier differs from annotated source")
    vars_ = set(shared.TEMPLATE.findall(node["template"]))
    require(start_col in vars_ and len(vars_) >= 2,
            "Frequency RDF identity must include its source window start")
    aliases = [
        alias for alias, spec in q["source"]["tables"].items()
        if spec["file"] == file
    ]
    require(len(aliases) == 1, "Ambiguous frequency source table alias")
    source_rows = records[aliases[0]]
    lookup = {}
    for row in source_rows:
        require(all(row.get(field) for field in vars_),
                "Frequency IRI template references missing source data")
        uri = shared.TEMPLATE.sub(lambda m: row[m.group(1)], node["template"])
        shared.iri(uri)
        require(uri not in lookup,
                "Two original frequency windows collapse into the same RDF resource IRI")
        lookup[uri] = (
            row[start_col], row[end_col],
        )
    return {
        "frequency_source_file": file,
        "frequency_subject_template": node["template"],
        "source_window_rows": len(source_rows),
        "unique_candidate_frequency_iris": len(lookup),
        "preserves_window_occurrences": True,
        "unmodelled_duplicate_frequency_windows": False,
    }


def source_value_checks(
    q: dict, plan: dict, records: dict,
) -> tuple[dict, dict]:
    """Verify mapping's projected transforms against original row by role IRI."""
    checks = {}
    diag = {}
    for name in q["answer"]["select"]:
        if name not in q["source"]["value_bindings"]:
            continue
        entry = plan["values"][name]
        func = entry["function"]
        if not func:
            require(not entry["related_class"],
                    f"Untransformed object output {name} needs an inverse")
            continue
        matching = [
            (role, spec) for role, spec in q["source"]["entity_roles"].items()
            if plan["roles"][role] == entry["node"]
        ]
        require(len(matching) == 1,
                f"Mapped transform {name} needs a unique projected source identity owner")
        role, spec = matching[0]
        require(role in q["answer"]["select"],
                "Inverse transformation owner must be projected")
        alias = spec["source"]
        template = plan["nodes"][plan["roles"][role]]["template"]
        file, column = _source_table_for_value(q, name)
        require(q["source"]["tables"][alias]["file"] == file,
                "Transformed field does not share owner identity source")
        require(set(shared.TEMPLATE.findall(template)) ==
                set(spec["identity_columns"]),
                "Mapped owner requires unsupported identity construction")
        values = {}
        if func == "kgc:enumIRI":
            try:
                codes = shared.enum_codebook(
                    func, entry["function_output"], datatype=entry.get("datatype", ""),
                    language=entry.get("language", ""),
                    term_type=entry.get("object_term_type", ""))
            except shared.QueryPlanError as exc:
                raise UnsupportedFrequencyRows(str(exc)) from exc
            kind, datatype = "iri", None
        elif func == "grel:toUpperCase":
            require(not entry["related_class"]
                    and entry["function_output"] ==
                    f"grel:valueParameter={file} {column}",
                    "Uppercase function input is not the annotated source column")
            kind, datatype = "lexical", "http://www.w3.org/2001/XMLSchema#string"
        else:
            raise UnsupportedFrequencyRows(
                f"Source transformation {func!r} cannot be reversed")
        for record in records[alias]:
            uri = shared.TEMPLATE.sub(lambda m: record[m.group(1)], template)
            shared.iri(uri)
            raw = record[column]
            if kind == "iri":
                require(raw in codes,
                        f"Source value {raw!r} missing from mapped enum codebook")
                expected = codes[raw]
            else:
                expected = raw.upper()
            require(uri not in values or values[uri]["original"] ==
                    shared.normalized_literal(raw),
                    "Source owner IRI maps conflicting original values")
            values[uri] = {
                "prepared": expected,
                "original": shared.normalized_literal(raw),
                "original_lexical": raw,
            }
        checks[name] = {
            "comparison": kind, "rdf_datatype": datatype,
            "subject_role": role, "by_subject_iri": values,
        }
        diag[name] = {
            "function": func, "source_file": file,
            "source_column": column, "verified_iris": len(values),
            "inverse_policy": "verified_per_original_source_entity_key",
        }
    return checks, diag


def run(*, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        prefixes: Path = PREFIXES, source_root: Path = SOURCE,
        manifest: Path = MANIFEST, graph: Path = GRAPH,
        out_dir: Path = Path("reports/cq_unified/Q17"),
        timeout: int = 90, prepared_root: Path = multihop.PREPARED) -> dict:
    q = question(annotations)
    gold, records, src_trace = oracle(q, source_root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**src_trace, "answer_rows": [
            [list(v) if isinstance(v, tuple) else str(v) for v in row]
            for row in gold
        ]}, indent=2) + "\n", encoding="utf-8")
    try:
        plan = provenance.resolve(
            q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefixes),
            provenance.load_lineage(manifest), {},
            source_manifest=manifest,
            allow_identity_verified_output_transforms=True,
        )
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        freq = frequency_identity_proof(q, plan, records)
        ir = provenance.build_query_ir(q, plan)
        optimized = shared.optimize_bound_type_constraints(ir)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n", encoding="utf-8")
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps({
                "frequency_identity": freq,
                "rewritten_type_constraints": optimized,
                "preserves_non_distinct_answer_rows": True,
            }, indent=2) + "\n", encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Source-mapped frequency windows, bag semantics"),
            encoding="utf-8")
        lookups, evidence = multihop.role_lookups(
            q, plan, records, source_root,
            prepared_root,
            manifest,
        )
        transformed, transform_trace = source_value_checks(q, plan, records)
        (out_dir / "03b_source_alignment.json").write_text(
            json.dumps({
                "role_identity_alignment": evidence,
                "source_transformations": transform_trace,
            }, indent=2) + "\n", encoding="utf-8")
        result = execute_query_ir(
            graph, ir, lookups, timeout_seconds=timeout,
            source_value_checks=transformed,
        )
        if result["status"] != "ok":
            summary = {
                "cq_id": q["id"], "status": result["status"],
                "reason": result["reason"], "source_count": len(gold),
                "execution_backend": result["backend"],
            }
        else:
            comparison = shared.compare_rows(
                gold, result["rows"], distinct=False)
            summary = {
                "cq_id": q["id"], "status": comparison["status"],
                "source_count": len(gold),
                "candidate_count": len(result["rows"]),
                "missing_count": len(comparison["missing"]),
                "extra_count": len(comparison["extra"]),
                "comparison_policy": comparison["comparison_policy"],
                "missing_examples": [
                    [str(x) for x in row] for row in comparison["missing"][:15]
                ],
                "extra_examples": [
                    [str(x) for x in row] for row in comparison["extra"][:15]
                ],
                "execution_backend": result["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(result["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(result if result["status"] != "ok" else {
                "backend": result["backend"],
                "raw_count": result["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8")
    except (UnsupportedFrequencyRows, provenance.MatchingFailure,
            shared.QueryPlanError) as exc:
        summary = {
            "cq_id": q["id"],
            "status": exc.kind if isinstance(exc, provenance.MatchingFailure)
                      else "unsupported",
            "reason": str(exc), "source_count": len(gold),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q17"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--graph", type=Path, default=GRAPH)
    args = p.parse_args()
    report = run(out_dir=args.out_dir, timeout=args.timeout,
                 mapping=args.mapping, graph=args.graph)
    print(json.dumps(report, indent=2))
    if report["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
