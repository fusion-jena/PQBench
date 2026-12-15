from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import pandas as pd
import yaml

from kgc_eval.blinkg_adapter.prefixes import (
    build_prefix_registry,
    expand_curie,
    expand_iri_template,
)
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import (
    MappingValidationError,
    build_source_registry,
    clean_cell,
    extract_template_variables,
    load_source_columns,
    parse_source_join_conditions,
)


SV1_REPORT_COLUMNS = [
    "Mapping Row",
    "Criterion ID",
    "Criterion",
    "Value",
    "Status",
    "Detail",
]

CRITERION_NAMES = {
    "SV-src": "Source reference validity",
    "SV-join": "Join validity",
    "SV-iri": "IRI template validity",
    "SV-dtype": "Datatype validity",
    "SV-lang": "Language-tag validity",
    "SV-func": "Transformation function validity",
}

XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema#"
RDF_NAMESPACE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"

XSD_DATATYPES = {
    "anyURI",
    "base64Binary",
    "boolean",
    "byte",
    "date",
    "dateTime",
    "dateTimeStamp",
    "dayTimeDuration",
    "decimal",
    "double",
    "duration",
    "ENTITIES",
    "ENTITY",
    "float",
    "gDay",
    "gMonth",
    "gMonthDay",
    "gYear",
    "gYearMonth",
    "hexBinary",
    "ID",
    "IDREF",
    "IDREFS",
    "int",
    "integer",
    "language",
    "long",
    "Name",
    "NCName",
    "negativeInteger",
    "NMTOKEN",
    "NMTOKENS",
    "nonNegativeInteger",
    "nonPositiveInteger",
    "normalizedString",
    "NOTATION",
    "positiveInteger",
    "QName",
    "short",
    "string",
    "time",
    "token",
    "unsignedByte",
    "unsignedInt",
    "unsignedLong",
    "unsignedShort",
    "yearMonthDuration",
}

RDF_DATATYPES = {
    "HTML",
    "JSON",
    "XMLLiteral",
    "langString",
}

# RFC 5646 is more permissive than this main structural form because it also
# contains a small set of grandfathered tags. Those are accepted explicitly.
LANGUAGE_TAG_RE = re.compile(
    r"^(?:[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*|x(?:-[A-Za-z0-9]{1,8})+)$"
)
GRANDFATHERED_LANGUAGE_TAGS = {
    "art-lojban",
    "cel-gaulish",
    "en-gb-oed",
    "i-ami",
    "i-bnn",
    "i-default",
    "i-enochian",
    "i-hak",
    "i-klingon",
    "i-lux",
    "i-mingo",
    "i-navajo",
    "i-pwn",
    "i-tao",
    "i-tay",
    "i-tsu",
    "no-bok",
    "no-nyn",
    "sgn-be-fr",
    "sgn-be-nl",
    "sgn-ch-de",
    "zh-guoyu",
    "zh-hakka",
    "zh-min",
    "zh-min-nan",
    "zh-xiang",
}


def _read_mapping(mapping_path: Path) -> pd.DataFrame:
    suffix = mapping_path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(mapping_path).fillna("")
    return pd.read_csv(mapping_path, sep=None, engine="python").fillna("")


def _read_source_column(source_path: Path, column: str) -> list[str]:
    suffix = source_path.suffix.lower()
    kwargs: dict[str, Any] = {
        "usecols": [column],
        "dtype": str,
        "keep_default_na": False,
    }
    if suffix == ".csv":
        frame = pd.read_csv(source_path, **kwargs)
    elif suffix == ".tsv":
        frame = pd.read_csv(source_path, sep="\t", **kwargs)
    else:
        raise MappingValidationError(
            f"IRI-value validation currently supports CSV/TSV sources only: {source_path}"
        )
    return [str(value).strip() for value in frame[column].tolist() if str(value).strip()]


def _result(
    row_number: int,
    criterion_id: str,
    value: str,
    passed: bool,
    detail: str,
) -> dict[str, Any]:
    return {
        "Mapping Row": row_number,
        "Criterion ID": criterion_id,
        "Criterion": CRITERION_NAMES[criterion_id],
        "Value": value,
        "Status": "pass" if passed else "fail",
        "Detail": detail,
    }


def _infer_row_source(
    row: pd.Series,
    *,
    default_source: str | None,
) -> str | None:
    data_ref_raw = clean_cell(row.get("Data Reference"))
    if data_ref_raw:
        try:
            return parse_data_reference(
                data_ref_raw,
                default_source=default_source,
            ).source
        except ValueError:
            pass

    join_raw = clean_cell(row.get("Join"))
    if join_raw:
        try:
            joins = parse_source_join_conditions(
                join_raw,
                default_source=default_source,
            )
            if joins:
                child_sources = {condition["child_source"] for condition in joins}
                if len(child_sources) == 1:
                    return next(iter(child_sources))
        except MappingValidationError:
            pass

    return default_source


def _is_absolute_iri(value: str) -> bool:
    text = value.strip()
    if not text or any(char.isspace() for char in text):
        return False
    if any(ord(char) < 0x20 for char in text):
        return False
    parsed = urlsplit(text)
    return bool(parsed.scheme)


def _recognized_datatype(iri: str) -> bool:
    if iri.startswith(XSD_NAMESPACE):
        return iri[len(XSD_NAMESPACE) :] in XSD_DATATYPES
    if iri.startswith(RDF_NAMESPACE):
        return iri[len(RDF_NAMESPACE) :] in RDF_DATATYPES
    return False


def _valid_language_tag(tag: str) -> bool:
    lowered = tag.lower()
    return bool(LANGUAGE_TAG_RE.fullmatch(tag)) or lowered in GRANDFATHERED_LANGUAGE_TAGS


def load_function_registry(path: Path) -> set[str]:
    """Load an allow-list of benchmark-supported transformation functions.

    Accepted forms are a JSON/YAML list, ``{"functions": [...]}``, or a mapping
    whose keys are function names/IRIs and whose values contain optional metadata.
    The registry validates existence only; it never executes arbitrary functions.
    """
    suffix = path.suffix.lower()
    try:
        with path.open("r", encoding="utf-8") as handle:
            if suffix == ".json":
                raw = json.load(handle)
            elif suffix in {".yaml", ".yml"}:
                raw = yaml.safe_load(handle)
            else:
                raise MappingValidationError(
                    f"Unsupported function registry format {path.suffix!r}; use JSON or YAML."
                )
    except (OSError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise MappingValidationError(f"Could not read function registry {path}: {exc}") from exc

    if isinstance(raw, dict) and "functions" in raw:
        raw = raw["functions"]

    if isinstance(raw, dict):
        names = [str(name).strip() for name in raw]
    elif isinstance(raw, list):
        names = [str(name).strip() for name in raw]
    else:
        raise MappingValidationError(
            f"Function registry {path} must be a list, mapping, or {{'functions': [...]}} object."
        )

    functions = {name for name in names if name}
    if not functions:
        raise MappingValidationError(f"Function registry {path} contains no function names.")
    return functions


def mapping_syntactic_validity_report(
    mapping_path: Path,
    source_paths: Path | list[Path] | tuple[Path, ...],
    *,
    base_prefix: str = "http://example.org/",
    extra_prefixes: Mapping[str, str] | None = None,
    function_registry: set[str] | None = None,
) -> pd.DataFrame:
    """Evaluate the non-ontology-dependent SV1 criteria for a BLINKG table.

    This evaluator records failures instead of rejecting the mapping. Join value
    coverage is deliberately excluded: whether source keys happen to match is a
    dataset characteristic and not the same criterion as syntactically valid join
    references.
    """
    if isinstance(source_paths, Path):
        sources = [source_paths]
    else:
        sources = [Path(path) for path in source_paths]

    registry = build_source_registry(sources)
    default_source = next(iter(registry)) if len(registry) == 1 else None
    columns_by_source = {
        name: load_source_columns(path)
        for name, path in registry.items()
    }
    prefixes = build_prefix_registry(
        base_prefix=base_prefix,
        extra_prefixes=extra_prefixes,
    )
    mapping_df = _read_mapping(mapping_path)

    function_rows = [
        index
        for index, row in mapping_df.iterrows()
        if clean_cell(row.get("Function Name"))
    ]
    if function_rows and function_registry is None:
        first_row = int(function_rows[0]) + 2
        raise MappingValidationError(
            "Mapping contains transformation functions but no function registry was supplied "
            f"(first occurrence at row {first_row}). Provide --functions <registry.json|yaml>."
        )

    results: list[dict[str, Any]] = []

    for row_index, row in mapping_df.iterrows():
        row_number = int(row_index) + 2
        row_source = _infer_row_source(row, default_source=default_source)

        data_ref_raw = clean_cell(row.get("Data Reference"))
        if data_ref_raw:
            try:
                data_ref = parse_data_reference(
                    data_ref_raw,
                    default_source=default_source,
                )
                if data_ref.source not in registry:
                    results.append(
                        _result(
                            row_number,
                            "SV-src",
                            data_ref_raw,
                            False,
                            f"Unknown source {data_ref.source!r}.",
                        )
                    )
                elif data_ref.kind == "reference":
                    exists = data_ref.value in columns_by_source[data_ref.source]
                    results.append(
                        _result(
                            row_number,
                            "SV-src",
                            data_ref_raw,
                            exists,
                            (
                                f"Column {data_ref.value!r} exists in {data_ref.source!r}."
                                if exists
                                else f"Column {data_ref.value!r} does not exist in {data_ref.source!r}."
                            ),
                        )
                    )
                else:
                    results.append(
                        _result(
                            row_number,
                            "SV-src",
                            data_ref_raw,
                            True,
                            (
                                f"Constant syntax is valid and logical source {data_ref.source!r} exists; "
                                "no source-column lookup applies."
                            ),
                        )
                    )
            except ValueError as exc:
                results.append(_result(row_number, "SV-src", data_ref_raw, False, str(exc)))

        join_raw = clean_cell(row.get("Join"))
        if join_raw:
            join_errors: list[str] = []
            if not clean_cell(row.get("Related Entity Class")):
                join_errors.append("Related Entity Class is empty")

            try:
                joins = parse_source_join_conditions(
                    join_raw,
                    default_source=row_source or default_source,
                )
                child_sources = {condition["child_source"] for condition in joins}
                parent_sources = {condition["parent_source"] for condition in joins}
                if len(child_sources) != 1:
                    join_errors.append("composite join uses more than one child source")
                if len(parent_sources) != 1:
                    join_errors.append("composite join uses more than one parent source")

                if row_source and len(child_sources) == 1 and next(iter(child_sources)) != row_source:
                    join_errors.append(
                        f"join child source {next(iter(child_sources))!r} differs from row logical source {row_source!r}"
                    )

                for condition in joins:
                    for side in ("child", "parent"):
                        source = condition[f"{side}_source"]
                        reference = condition[side]
                        if source not in registry:
                            join_errors.append(f"unknown {side} source {source!r}")
                        elif reference not in columns_by_source[source]:
                            join_errors.append(
                                f"{side} column {reference!r} does not exist in {source!r}"
                            )
            except MappingValidationError as exc:
                join_errors.append(str(exc))

            results.append(
                _result(
                    row_number,
                    "SV-join",
                    join_raw,
                    not join_errors,
                    "Join references are syntactically valid."
                    if not join_errors
                    else "; ".join(join_errors),
                )
            )

        subject_generation = clean_cell(row.get("Subject Generation"))
        if subject_generation:
            iri_errors: list[str] = []
            if row_source is None:
                iri_errors.append("cannot determine the logical source for Subject Generation")
            elif row_source not in registry:
                iri_errors.append(f"unknown logical source {row_source!r}")
            else:
                variables = extract_template_variables(subject_generation)
                missing_variables = sorted(
                    variable
                    for variable in variables
                    if variable not in columns_by_source[row_source]
                )
                if missing_variables:
                    iri_errors.append(
                        "template variable(s) missing from source: " + ", ".join(missing_variables)
                    )

                if not missing_variables:
                    try:
                        expanded = expand_iri_template(subject_generation, prefixes)
                    except MappingValidationError as exc:
                        iri_errors.append(str(exc))
                    else:
                        exact_reference = re.fullmatch(r"\{([^{}]+)\}", expanded)
                        if exact_reference:
                            column = exact_reference.group(1).strip()
                            if column in columns_by_source[row_source]:
                                values = _read_source_column(registry[row_source], column)
                                invalid_values = [value for value in values if not _is_absolute_iri(value)]
                                if invalid_values:
                                    sample = invalid_values[:5]
                                    iri_errors.append(
                                        f"direct IRI reference contains {len(invalid_values)} non-absolute value(s); "
                                        f"sample={sample!r}"
                                    )
                        else:
                            probe = re.sub(r"\{[^{}]+\}", "x", expanded)
                            if "{" in probe or "}" in probe:
                                iri_errors.append("template contains unmatched or empty braces")
                            elif not _is_absolute_iri(probe):
                                iri_errors.append(
                                    f"expanded template does not form an absolute IRI: {expanded!r}"
                                )

            results.append(
                _result(
                    row_number,
                    "SV-iri",
                    subject_generation,
                    not iri_errors,
                    "Template variables exist and the IRI form is structurally valid."
                    if not iri_errors
                    else "; ".join(iri_errors),
                )
            )

        datatype = clean_cell(row.get("Datatype"))
        if datatype:
            try:
                datatype_iri = expand_curie(
                    datatype,
                    prefixes,
                    field_name="Datatype",
                )
                recognized = _recognized_datatype(datatype_iri)
                detail = (
                    f"Recognized datatype {datatype_iri}."
                    if recognized
                    else f"Datatype {datatype_iri!r} is not a recognized RDF/XML Schema datatype."
                )
                results.append(
                    _result(row_number, "SV-dtype", datatype, recognized, detail)
                )
            except MappingValidationError as exc:
                results.append(_result(row_number, "SV-dtype", datatype, False, str(exc)))

        language = clean_cell(row.get("Language Annotations"))
        if language:
            valid = _valid_language_tag(language)
            results.append(
                _result(
                    row_number,
                    "SV-lang",
                    language,
                    valid,
                    "Language tag is structurally valid BCP47 syntax."
                    if valid
                    else "Language tag is not structurally valid BCP47 syntax.",
                )
            )

        function_name = clean_cell(row.get("Function Name"))
        if function_name:
            assert function_registry is not None
            exists = function_name in function_registry
            results.append(
                _result(
                    row_number,
                    "SV-func",
                    function_name,
                    exists,
                    "Function exists in the supplied registry."
                    if exists
                    else "Function does not exist in the supplied registry.",
                )
            )

    return pd.DataFrame(results, columns=SV1_REPORT_COLUMNS)


def summarize_sv1(report: pd.DataFrame) -> dict[str, Any]:
    """Summarize criterion-level SV1 results with macro and overall micro scores."""
    criteria: dict[str, Any] = {}
    if report.empty:
        return {
            "criteria": criteria,
            "micro": {"passed": 0, "failed": 0, "applicable": 0, "score": None},
            "macro": {"criteria": 0, "score": None},
        }

    for criterion_id, group in report.groupby("Criterion ID", sort=True):
        applicable = len(group)
        passed = int((group["Status"] == "pass").sum())
        failed = applicable - passed
        criteria[str(criterion_id)] = {
            "name": str(group.iloc[0]["Criterion"]),
            "passed": passed,
            "failed": failed,
            "applicable": applicable,
            "score": passed / applicable if applicable else None,
        }

    total_applicable = len(report)
    total_passed = int((report["Status"] == "pass").sum())
    scores = [
        criterion["score"]
        for criterion in criteria.values()
        if criterion["score"] is not None
    ]

    return {
        "criteria": criteria,
        "micro": {
            "passed": total_passed,
            "failed": total_applicable - total_passed,
            "applicable": total_applicable,
            "score": total_passed / total_applicable if total_applicable else None,
        },
        "macro": {
            "criteria": len(scores),
            "score": sum(scores) / len(scores) if scores else None,
        },
    }


def write_sv1_report(report: pd.DataFrame, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix == ".csv":
        report.to_csv(out_path, index=False)
    elif suffix in {".xlsx", ".xls"}:
        report.to_excel(out_path, index=False)
    else:
        raise MappingValidationError(f"SV1 report must be CSV or XLSX, got: {out_path}")


def write_sv1_summary(summary: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() != ".json":
        raise MappingValidationError(f"SV1 summary must be JSON, got: {out_path}")
    out_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
