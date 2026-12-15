"""Bounded SELECT execution adapter shared by conjunctive and conditional QueryIR.

The SPARQL engine is isolated in a subprocess, so a timeout/error cannot be
mistaken for an empty result set. Identity lookups come from source provenance,
not ontology vocabulary. The worker itself is domain-agnostic.
"""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from kgc_eval import cq_shared as shared


XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"


def _literal_datatype_matches(term: dict, expected: str | None, *, comparison: str) -> bool:
    """Check RDF literal typing without conflating language and plain strings.

    RDF 1.1 plain language-neutral literals denote xsd:string. RDFLib's
    serializer/worker can represent those as datatype=None; that must not
    produce a false mismatch against a mapping declaring xsd:string.
    Language-tagged literals and other datatypes do NOT receive this exception.
    """
    if term.get("language") is not None:
        return False
    actual = term.get("datatype")
    return (
        actual == expected
        or (comparison == "lexical" and expected == XSD_STRING and actual is None)
    )


def execute_query_ir(
    graph: Path,
    ir: shared.QueryIR,
    role_lookups: dict[str, dict[str, tuple[str, ...]]],
    *,
    timeout_seconds: int = 60,
    value_lookups: dict[str, dict[str, str]] | None = None,
    source_value_checks: dict[str, dict] | None = None,
    lexical_identity_fields: set[str] | None = None,
) -> dict:
    """Return status, source-aligned rows, RDF bindings and execution diagnostics.

    Unknown candidate IRIs are retained as unmatched, rather than dropped.
    Non-identity answers must be RDF literals. Subprocess failure and timeout
    are distinct from a successfully executed query returning zero rows.
    """
    if timeout_seconds < 1:
        raise ValueError("SPARQL hard timeout must be positive")
    query = shared.render_query(ir)
    value_lookups = value_lookups or {}
    source_value_checks = source_value_checks or {}
    lexical_identity_fields = set(lexical_identity_fields or ())
    if (not lexical_identity_fields <= set(ir.select) or
            lexical_identity_fields & (set(role_lookups) | set(value_lookups) | set(source_value_checks))):
        raise ValueError("Lexical identity fields must be projected with a unique normalization policy")
    if set(source_value_checks) & set(value_lookups):
        raise ValueError("A projected value cannot use two normalization policies")
    for label, check in source_value_checks.items():
        if check.get("comparison", "numeric") not in {"numeric", "lexical", "iri"}:
            raise ValueError("Unsupported checked source-value comparison")
        if label not in ir.select or check["subject_role"] not in ir.select:
            raise ValueError("Value check must refer to projected value and subject role")
        if check["subject_role"] not in role_lookups:
            raise ValueError("Checked value must have a source-grounded entity identity")
    if set(value_lookups) & set(role_lookups):
        raise ValueError("Output cannot be both entity identity and value lookup")
    if not set(value_lookups) <= set(ir.select):
        raise ValueError("Value lookup must refer to projected output variables")
    with TemporaryDirectory(prefix="kgc-cq-") as temp:
        directory = Path(temp)
        query_file = directory / "query.rq"
        result_file = directory / "bindings.json"
        query_file.write_text(query, encoding="utf-8")
        command = [
            sys.executable, "-m", "kgc_eval.cq_sparql_worker",
            "--graph", str(Path(graph).resolve()),
            "--query", str(query_file),
            "--out", str(result_file),
            "--select", *ir.select,
        ]
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout", "reason": "SPARQL hard timeout exceeded",
                "backend": "rdflib_sparql_isolated_process",
                "timeout_seconds": timeout_seconds,
            }
        except OSError as exc:
            return {
                "status": "error", "reason": f"SPARQL worker startup: {exc}",
                "backend": "rdflib_sparql_isolated_process",
            }
        if completed.returncode != 0:
            return {
                "status": "error",
                "reason": (completed.stderr or completed.stdout)[-2500:],
                "backend": "rdflib_sparql_isolated_process",
            }
        try:
            raw = json.loads(result_file.read_text(encoding="utf-8"))
            if raw["columns"] != ir.select:
                raise ValueError("SPARQL worker returned an unexpected projection")
            normalized = []
            details = []
            for bindings in raw["rows"]:
                if len(bindings) != len(ir.select):
                    raise ValueError("SPARQL worker returned an incomplete binding")
                values = []
                source_lexical = {}
                bound_terms = dict(zip(ir.select, bindings))
                for name, term in zip(ir.select, bindings):
                    if term["kind"] == "unbound":
                        if name not in ir.optional_select:
                            raise ValueError(f"Required result variable {name} is unbound")
                        values.append(None)
                        continue
                    if name in lexical_identity_fields:
                        if (term["kind"] != "literal" or term.get("language") is not None
                                or term.get("datatype") not in (None, XSD_STRING)):
                            raise ValueError(f"Identity {name} is not a language-neutral string literal")
                        # A source-key value is an identity tuple, not a
                        # numeric value. Preserve leading zeros and spelling.
                        values.append((term["value"],))
                    elif name in role_lookups:
                        if term["kind"] != "iri":
                            raise ValueError(f"Identity {name} is not an RDF IRI")
                        values.append(role_lookups[name].get(
                            term["value"],
                            ("__unmatched_candidate_iri__", term["value"]),
                        ))
                    elif name in source_value_checks:
                        check = source_value_checks[name]
                        subject = bound_terms[check["subject_role"]]
                        comparison_type = check.get("comparison", "numeric")
                        if subject["kind"] != "iri" or (
                            term["kind"] != ("iri" if comparison_type == "iri" else "literal")
                        ):
                            raise ValueError("Checked source value requires a matching RDF term kind")
                        evidence = check["by_subject_iri"].get(subject["value"])
                        # A wrongly materialized RDF value is a candidate
                        # answer mismatch, NEVER replaced by the source value.
                        # Report it explicitly and retain the observed term.
                        if evidence is None:
                            values.append((
                                "__unmatched_prepared_value_subject__",
                                subject["value"], term["value"],
                            ))
                        elif (
                            (comparison_type != "iri"
                             and not _literal_datatype_matches(
                                 term, check["rdf_datatype"], comparison=comparison_type))
                            or (
                                term["value"] != evidence["prepared"]
                                if comparison_type in {"iri", "lexical"}
                                else shared.normalized_literal(term["value"]) !=
                                     shared.normalized_literal(evidence["prepared"])
                            )
                        ):
                            values.append((
                                "__mismatched_prepared_value__",
                                term["value"], term.get("datatype"),
                                evidence["prepared"], check["rdf_datatype"],
                            ))
                        else:
                            values.append(evidence["original"])
                            # Record the original lexical form separately for
                            # scorers with a field-specific answer contract.
                            if "original_lexical" in evidence:
                                source_lexical[name] = evidence["original_lexical"]
                    elif name in value_lookups:
                        if term["kind"] != "iri":
                            raise ValueError(f"Mapped code {name} is not an RDF IRI")
                        values.append(value_lookups[name].get(
                            term["value"],
                            ("__unmapped_candidate_code_iri__", term["value"]),
                        ))
                    else:
                        if term["kind"] != "literal":
                            raise ValueError(f"Value {name} is not an RDF literal")
                        values.append(shared.normalized_literal(term["value"]))
                normalized.append(tuple(values))
                detail = {
                    "rdf_bindings": dict(zip(ir.select, bindings)),
                    "normalized_row": tuple(values),
                }
                if source_lexical:
                    detail["source_lexical_values"] = source_lexical
                details.append(detail)
            if ir.distinct:
                seen = set()
                deduplicated = []
                deduplicated_details = []
                for row, detail in zip(normalized, details):
                    if row not in seen:
                        seen.add(row)
                        deduplicated.append(row)
                        deduplicated_details.append(detail)
                normalized, details = deduplicated, deduplicated_details
            return {
                "status": "ok", "rows": normalized, "details": details,
                "backend": "rdflib_sparql_isolated_process",
                "raw_count": len(raw["rows"]),
                "timeout_seconds": timeout_seconds,
            }
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {
                "status": "error", "reason": f"Invalid SPARQL worker output: {exc}",
                "error_stage": "candidate_normalization",
                "backend": "rdflib_sparql_isolated_process",
            }
