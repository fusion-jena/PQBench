"""Q14 ordered multi-hop execution through generic source-provenance QueryIR.

Source answer order and raw blank values come from the independent CSV oracle.
Candidate RDF values are verified against declared preparation and their
source-aligned StopTime identities, rather than blindly rewritten to gold.
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_q14_readiness as readiness
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_prepared_identity as prepared_identity
from kgc_eval import cq_nullable
from kgc_eval import cq_shared as shared
from kgc_eval.cq_sparql_executor import execute_query_ir

ANNOTATIONS = multihop.ANNOTATIONS
MAPPING = multihop.MAPPING
SOURCE = multihop.SOURCE
PREPARED = multihop.PREPARED
PREFIXES = multihop.PREFIXES
MANIFEST = multihop.MANIFEST
GRAPH = multihop.GRAPH


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise prepared_identity.PreparationIdentityError(message)


def sequence_check(
    q: dict, plan: dict, original_root: Path,
    prepared_root: Path, manifest: Path,
) -> dict:
    """Verify original/prepared values and build subject-specific value checks.

    This is candidate decoding only; it never participates in source gold.
    Mapped source column, datatype, RDF subject and normalized field are
    recovered from plan and source-preparation provenance, not GTFS labels.
    """
    select = q["answer"]["select"]
    prepared_values = [
        (name, value["prepared_source_value"])
        for name, value in plan["values"].items()
        if name in select and value.get("prepared_source_value")
    ]
    _require(len(prepared_values) == 1,
             "Ordered-value fragment requires one prepared source projection")
    label, value = prepared_values[0]
    matches = [
        role for role, proof in plan["prepared_identity_roles"].items()
        if proof["source_file"] == value["source_file"]
        and proof["prepared_iri_column"] == value["iri_column"]
    ]
    _require(len(matches) == 1, "Ambiguous owner of prepared RDF source value")
    owner = matches[0]
    node = plan["nodes"][plan["roles"][owner]]
    original = Path(original_root) / value["source_file"]
    prepared = Path(prepared_root) / value["prepared_file"]
    identity_spec = q["source"]["entity_roles"][owner]
    lookup, proof = prepared_identity.original_to_prepared_identity_lookup(
        original, prepared, template=node["template"],
        identity_columns=identity_spec["identity_columns"], manifest=manifest,
    )
    _, original_rows = prepared_identity._csv(original)
    _, prepared_rows = prepared_identity._csv(prepared)
    source_identity = {
        tuple(row[col] for col in identity_spec["identity_columns"]): row
        for row in original_rows
    }
    _require(len(source_identity) == len(original_rows),
             "Original prepared-value source identity is not unique")
    checks = {}
    for row in prepared_rows:
        template = node["template"]
        uri = shared.TEMPLATE.sub(lambda match: row[match.group(1)], template)
        ident = lookup.get(uri)
        _require(ident in source_identity,
                 "Prepared source record has no original source identity")
        raw = source_identity[ident][value["original_column"]]
        num = shared.normalized_literal(row[value["prepared_column"]])
        _require(isinstance(num, Decimal) and num.is_finite()
                 and num >= 0 and num == num.to_integral_value(),
                 "Prepared sequence is not a finite nonnegative integer")
        if raw != "":
            raw_number = shared.normalized_literal(raw)
            _require(isinstance(raw_number, Decimal) and raw_number == num,
                     "Prepared value changed a nonblank original sequence")
        else:
            # A blank is only accepted when the source-side normalization
            # audit has independently validated the initial event rule.
            _require(num == 0,
                     "Blank original source event has unexpected prepared sequence")
        checks[uri] = {
            "prepared": str(num),
            "original": shared.normalized_literal(raw) if raw else "",
            "original_lexical": raw,
        }
    _require(len(checks) == len(lookup),
             "Some candidate identities lack source-prepared value validation")
    return {
        label: {
            "subject_role": owner,
            "rdf_datatype": value["datatype"],
            "by_subject_iri": checks,
        }
    }


def _source_key_order_equivalence(
    q: dict, plan: dict, role_lookups: dict,
) -> dict:
    """Refuse a candidate IRI ordering unless it preserves source key order."""
    order = q["answer"]["order_by"]
    if (order == [{"by": "sequence", "direction": "asc"}]
            and q["answer"].get("ties_unordered") is True):
        sequence = plan["values"]["sequence"]
        _require(
            sequence.get("prepared_source_value", {}).get("datatype") in {
                "http://www.w3.org/2001/XMLSchema#nonNegativeInteger",
                "http://www.w3.org/2001/XMLSchema#integer",
                "http://www.w3.org/2001/XMLSchema#decimal",
            },
            "Globally ordered source sequence needs a numeric mapping"
        )
        return {
            "order": "global_numeric_sequence_only",
            "ties_unordered": True,
            "candidate_order": [("sequence", "asc")],
            "source_identity_order_not_required": True,
            "numeric_order_value_validated": True,
        }
    _require(order == [
        {"by": "trip", "direction": "asc"},
        {"by": "sequence", "direction": "asc"},
    ], "This runner supports the reviewed global sequence order or legacy trip+sequence order")
    role = order[0]["by"]
    template = plan["nodes"][plan["roles"][role]]["template"]
    spec = q["source"]["entity_roles"][role]
    key = spec["identity_columns"][0]
    _require(template.count("{" + key + "}") == 1
             and template.endswith("{" + key + "}")
             and len(shared.TEMPLATE.findall(template)) == 1,
             "Trip IRI template is not demonstrably source-key-order-preserving")
    identity = role_lookups[role]
    keys = sorted(identity.items())
    _require([source[0] for _, source in keys] ==
             sorted(source[0] for source in identity.values()),
             "Candidate IRI lexical order differs from source trip key order")
    return {
        "source_role": role,
        "source_key_column": key,
        "candidate_template": template,
        "candidate_order": [(order[0]["by"], "asc"), (order[1]["by"], "asc")],
        "numeric_order_value_validated": True,
    }


def run(
    *, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
    source_root: Path = SOURCE, prepared_root: Path = PREPARED,
    prefixes: Path = PREFIXES, manifest: Path = MANIFEST,
    graph: Path = GRAPH,
    out_dir: Path = Path("reports/cq_unified/Q14"),
    timeout: int = 90, gold_manifest: Path | None = None,
) -> dict:
    q = multihop.get_annotation(annotations, "Q14")
    gold, source_evidence = readiness.ordered_source_answers(
        q, source_root, gold_manifest or manifest)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "01_source_answers.json").write_text(
        json.dumps([
            [list(v) if isinstance(v, tuple) else str(v) for v in row]
            for row in gold
        ], indent=2) + "\n", encoding="utf-8",
    )
    (out_dir / "01b_source_trace.json").write_text(
        json.dumps(source_evidence, indent=2) + "\n", encoding="utf-8",
    )
    try:
        mapping_rows = shared.mapping_rows(mapping)
        vocab = shared.rdf_prefixes(prefixes)
        req = provenance.requirements(q, {})
        _, records, _ = provenance.source_oracle(q, req, source_root, {})
        plan = provenance.resolve(
            q, mapping_rows, vocab,
            provenance.load_lineage(manifest), {}, source_manifest=manifest,
            source_records=records,
        )
        sequence = plan["values"]["sequence"]
        direct = not sequence.get("prepared_source_value")
        omission = None
        if direct:
            row = next(r for r in mapping_rows if r["_line"] == sequence["mapping_line"])
            source_alias = req["values"]["sequence"]["source"]
            omission = cq_nullable.blank_omission_evidence(
                row, mapping_rows, vocab, records[source_alias], graph)
            if omission:
                plan["blank_omission"] = omission
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8",
        )
        ir = provenance.build_query_ir(q, plan)
        if direct:
            dtype = shared.rdf_iri(sequence["datatype"], vocab) if sequence["datatype"] else ""
            _require(not sequence["function"] and not sequence["related_class"] and dtype in {
                "", "http://www.w3.org/2001/XMLSchema#string",
                "http://www.w3.org/2001/XMLSchema#integer",
                "http://www.w3.org/2001/XMLSchema#nonNegativeInteger",
                "http://www.w3.org/2001/XMLSchema#float", "http://www.w3.org/2001/XMLSchema#double",
                "http://www.w3.org/2001/XMLSchema#decimal"},
                "Direct sequence requires source-preserving lexical or numeric mapping")
            _require(q["answer"]["order_by"] == [{"by": "sequence", "direction": "asc"}],
                     "Direct sequence supports the reviewed global ordering only")
            if omission:
                triple = next(t for t in ir.triples if t.object == shared.var("sequence")
                              and t.mapping_line == sequence["mapping_line"])
                ir.triples.remove(triple)
                raw = shared.var("rawSequence")
                ir.optional_patterns.append(shared.GraphPattern((
                    shared.Triple(triple.subject, triple.predicate, raw, mapping_line=triple.mapping_line),)))
                ir.post_optional_calculations.append(shared.ComputedBinding(
                    "sequence", cq_nullable.blank_if_unbound(raw)))
            ir.regex_filters.append(shared.RegexFilter(
                shared.ScalarCall("str", (shared.var("sequence"),)), r"^(|[0-9]+([.]0+)?)$"))
            calculations = ir.post_optional_calculations if omission else ir.calculations
            calculations.append(shared.ComputedBinding("numericSequence",
                shared.ScalarCall("blank_as_zero_decimal", (shared.var("sequence"),))))
            ir.order_by = [("numericSequence", "asc")]
        optimized = shared.optimize_bound_type_constraints(ir)
        (out_dir / "02c_query_optimization.json").write_text(
            json.dumps({
                "type_constraints_rewritten": optimized,
                "semantic_policy": "correlated_EXISTS_for_mandatory_bound_type",
                "distinct": ir.distinct,
            }, indent=2) + "\n", encoding="utf-8",
        )
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(ir), indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(ir, comment="Source-aligned numeric ordered rows"),
            encoding="utf-8",
        )
        identities, evidence = multihop.role_lookups(
            q, plan, records, source_root, prepared_root, manifest,
        )
        checks = {} if direct else sequence_check(q, plan, source_root, prepared_root, manifest)
        order_evidence = ({"order": "global_numeric_sequence_only", "ties_unordered": True,
                           "candidate_order": ir.order_by, "source_values_not_substituted": True}
                          if direct else _source_key_order_equivalence(q, plan, identities))
        (out_dir / "03b_source_alignment.json").write_text(
            json.dumps({
                "identity_alignment": evidence,
                "verified_value_counts": {
                    name: len(data["by_subject_iri"])
                    for name, data in checks.items()
                },
                "order_evidence": order_evidence,
            }, indent=2) + "\n", encoding="utf-8",
        )
        execution = execute_query_ir(
            graph, ir, identities, timeout_seconds=timeout,
            source_value_checks=checks,
        )
        if execution["status"] != "ok":
            result = {
                "cq_id": "Q14", "status": execution["status"],
                "reason": execution["reason"], "source_count": len(gold),
                "execution_backend": execution["backend"],
            }
        else:
            if q["answer"].get("ties_unordered") is True:
                compare = shared.compare_ordered_ties(
                    gold, execution["rows"], distinct=False,
                    key_fn=lambda row: readiness.numeric_sequence_key(
                        row, q["answer"]["select"]),
                )
            else:
                compare = shared.compare_ordered_rows(
                    gold, execution["rows"], distinct=False)
            ordered_equal = compare["ordered_rows_equal"]
            result = {
                "cq_id": "Q14",
                "status": compare["status"],
                "source_count": len(gold),
                "candidate_count": len(execution["rows"]),
                "missing_count": len(compare["missing"]),
                "extra_count": len(compare["extra"]),
                "ordered_rows_exact": ordered_equal,
                "comparison_policy": compare["comparison_policy"],
                "missing_examples": [str(row) for row in compare["missing"][:15]],
                "extra_examples": [str(row) for row in compare["extra"][:15]],
                "first_order_mismatch": compare["first_order_mismatch"],
                "execution_backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok" else {
                "execution_backend": execution["backend"],
                "raw_count": execution["raw_count"],
                "timeout_seconds": timeout,
            }, indent=2, default=str) + "\n", encoding="utf-8",
        )
    except (provenance.MatchingFailure, shared.QueryPlanError,
            prepared_identity.PreparationIdentityError) as exc:
        result = {
            "cq_id": "Q14",
            "status": exc.kind if isinstance(exc, provenance.MatchingFailure)
                      else "unsupported",
            "reason": str(exc),
            **({"error_stage": "identity_alignment"}
               if isinstance(exc, prepared_identity.PreparationIdentityError) else {}),
            "source_count": len(gold),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8",
    )
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path,
                   default=Path("reports/cq_unified/Q14"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--graph", type=Path, default=GRAPH)
    args = p.parse_args()
    result = run(out_dir=args.out_dir, timeout=args.timeout,
                 mapping=args.mapping, graph=args.graph)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
