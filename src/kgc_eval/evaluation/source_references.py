"""CM1: source-reference completeness, independent of materialization.

Count existing original source fields used in applicable mapping clauses.
Ontology correctness is deliberately not required. Unsupported source
expressions are exposed instead of guessed. This is a declaration-level
metric, not evidence that a value was successfully materialized.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from kgc_eval.benchmark_contracts import Versioned, ContractModel, Identifier, RelativePath
from kgc_eval.blinkg_adapter.references import parse_data_reference, parse_source_field
from kgc_eval.blinkg_adapter.validation import (
    extract_template_variables, parse_source_join_conditions, load_source_columns,
)
from kgc_eval.blinkg_adapter.mapping_functions import GREL
from kgc_eval.blinkg_adapter.enum_preprocessing import ENUM_NAME, ENUM_IRI
from kgc_eval.evaluation.blinkg import load_mapping_table
from kgc_eval.evaluation.source_identity import require


class RequiredReference(ContractModel):
    source: RelativePath
    column: str
    basis: list[str] = Field(min_length=1)


class ReferenceRequirements(Versioned):
    dataset_id: Identifier
    dataset_version: Identifier
    status: Literal["provisional", "reviewed"]
    basis_files: list[RelativePath] = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)
    references: list[RequiredReference] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_refs(self):
        keys = [(r.source, r.column) for r in self.references]
        if len(keys) != len(set(keys)) or any(not c or "/" in s for s, c in keys):
            raise ValueError("Invalid or duplicate source reference")
        return self


def source_headers(sources):
    headers = {}
    for p in sources:
        p = Path(p)
        require(p.name not in headers, "Duplicate source basename")
        headers[p.name] = load_source_columns(p)
    return headers


def preparation_lineage(headers, preparation):
    """Only the existing evaluator-authorized distinct_sorted interface."""
    result = {}
    if preparation:
        for op in preparation["operations"]:
            source, output, column = Path(op["input"]).name, op["output"], op["column"]
            require(op["operation"] == "distinct_sorted" and output not in headers
                    and output not in result and column in headers.get(source, set()),
                    "Invalid CM1 preparation declaration")
            result[output] = {column: (source, column)}
    return result


def extract_references(frame, headers, *, preparation=None):
    """Inspect declarations row-wise, without requiring the complete M1 IR.

    Inactive rows, constants, nonexistent columns and invalid join clauses
    do not earn field credit. A valid subject key can still count when its
    object clause is invalid. Source field use is not semantic accuracy.
    """
    lineage = preparation_lineage(headers, preparation)
    all_headers = {**headers, **{s: set(cols) for s, cols in lineage.items()}}
    default = next(iter(all_headers)) if len(all_headers) == 1 else None
    used = defaultdict(list)
    diagnostics = []

    def resolve(source, column):
        if column not in all_headers.get(source, set()):
            return None
        return lineage[source][column] if source in lineage else (source, column)

    for index, row in enumerate(frame.to_dict("records"), start=2):
        prop, cls, template = (row.get(k, "").strip() for k in
                               ("Ontology Property", "Entity Class", "Subject Generation"))
        if not (prop or (cls and template)):
            continue
        if not template:
            diagnostics.append({"row": index, "reason": "missing_subject_generation"})
            continue
        raw, join, function, output = (row.get(k, "").strip() for k in
                     ("Data Reference", "Join", "Function Name", "Function Output"))
        source, ref, concat, joins = default, None, [], []
        try:
            if raw:
                if raw.lower().startswith("concat("):
                    m = re.fullmatch(r"concat\s*\((.*)\)", raw, re.I | re.S)
                    require(m is not None, "Malformed concat expression")
                    concat = [parse_source_field(x.strip()) for x in m[1].split(",")]
                    require(len(concat) >= 2 and len({f.source for f in concat}) == 1,
                            "Unsupported concat inputs")
                    source = concat[0].source
                else:
                    ref = parse_data_reference(raw, default_source=default)
                    source = ref.source
            if join:
                joins = parse_source_join_conditions(join, default_source=source)
                if source is None:
                    source = joins[0]["child_source"]
        except ValueError as exc:
            diagnostics.append({"row": index, "reason": "unparsed_source_clause", "detail": str(exc)})
            continue
        if source not in all_headers:
            diagnostics.append({"row": index, "reason": "unknown_logical_source", "source": source})
            continue
        variables = extract_template_variables(template)
        if any(resolve(source, c) is None for c in variables):
            diagnostics.append({"row": index, "reason": "invalid_subject_reference"})
            continue

        def record(refs, clause):
            resolved = [resolve(s, c) for s, c in refs]
            if any(x is None for x in resolved):
                diagnostics.append({"row": index, "reason": "unknown_field", "clause": clause,
                                    "references": refs})
                return False
            for key in set(resolved):
                used[key].append({"row": index, "clause": clause})
            return True

        record([(source, c) for c in sorted(variables)], "subject_template")
        # A class-only row uses Data Reference to identify its logical
        # source; it does not necessarily emit that column's value.
        if not prop:
            continue
        if join:
            if (not row.get("Related Entity Class", "").strip() or function or
                    not joins or any(j["child_source"] != source for j in joins)):
                diagnostics.append({"row": index, "reason": "invalid_join_clause"})
                continue
            record([(j[f"{side}_source"], j[side]) for j in joins
                    for side in ("child", "parent")], "join")
            continue
        if function in {ENUM_NAME, ENUM_IRI}:
            # The enum codebook is output metadata, not source references.
            import json
            try:
                codebook = json.loads(output)
                require(isinstance(codebook, dict) and bool(codebook) and
                        ref is not None and ref.kind == "reference", "Invalid enum declaration")
                record([(ref.source, ref.value)], "enum_input")
            except ValueError as exc:
                diagnostics.append({"row": index, "reason": "invalid_enum", "detail": str(exc)})
            continue
        if function in {"grel:toUpperCase", GREL + "toUpperCase"}:
            try:
                parameter, argument = map(str.strip, output.split("=", 1))
                f = parse_source_field(argument, default_source=source)
                require(parameter in {"grel:valueParameter", GREL + "valueParameter"}
                        and ref is not None and ref.kind == "reference"
                        and (f.source, f.reference) == (ref.source, ref.value),
                        "Invalid uppercase input")
                record([(f.source, f.reference)], "function_input")
            except ValueError as exc:
                diagnostics.append({"row": index, "reason": "invalid_function", "detail": str(exc)})
            continue
        if function or output:
            diagnostics.append({"row": index, "reason": "unsupported_function", "function": function})
            continue
        if concat:
            record([(f.source, f.reference) for f in concat], "concat_inputs")
        elif ref is not None and ref.kind == "reference":
            record([(ref.source, ref.value)], "object_reference")
    return dict(used), diagnostics


def score_cm1(requirements, headers, used, diagnostics=()):
    required = {(r.source, r.column) for r in requirements.references}
    require(all(c in headers.get(s, set()) for s, c in required),
            "Required field missing from source snapshot")
    represented = required & used.keys()
    per_source = {}
    for source in sorted(headers):
        req = {c for s, c in required if s == source}
        hits = {c for s, c in represented if s == source}
        per_source[source] = {"required": len(req), "represented": len(hits),
                              "missing": sorted(req - hits),
                              "score": len(hits) / len(req) if req else None}
    included = [x["score"] for x in per_source.values() if x["score"] is not None]
    # Unsupported function use or an unparsed clause can hide field usage.
    # Explicit invalid/nonexistent references are simply not credited.
    partial = any(x["reason"] in {"unsupported_function", "unparsed_source_clause"}
                  for x in diagnostics)
    return {
        "status": "partial" if partial else "computed",
        "required_reference_status": requirements.status,
        "micro": {"score": len(represented) / len(required), "numerator": len(represented),
                  "denominator": len(required)},
        "macro": {"score": sum(included) / len(included), "applicable_sources": len(included)},
        "missing_reference_count": len(required - represented),
        "per_source": per_source,
        "covered": [{"source": s, "column": c, "evidence": used[(s, c)]}
                    for s, c in sorted(represented)],
        "missing": [{"source": s, "column": c} for s, c in sorted(required - represented)],
        "used_nonrequired": [{"source": s, "column": c} for s, c in sorted(used.keys() - required)],
        "diagnostics": list(diagnostics),
    }


def evaluate_cm1(mapping, sources, requirements, *, preparation=None):
    headers = source_headers(sources)
    used, diagnostics = extract_references(load_mapping_table(mapping), headers,
                                          preparation=preparation)
    return score_cm1(requirements, headers, used, diagnostics)
