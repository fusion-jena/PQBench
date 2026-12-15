from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import pandas as pd
from rdflib.namespace import RDF, RDFS, XSD

from kgc_eval.blinkg_adapter.enum_preprocessing import ENUM_NAME, ENUM_IRI
from kgc_eval.blinkg_adapter.mapping_validation import RDF_DATATYPES, XSD_DATATYPES
from kgc_eval.blinkg_adapter.ontology_closure import OntologyClosure
from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie, expand_iri_template
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.validation import (
    MappingValidationError,
    build_source_registry,
    clean_cell,
    parse_source_join_conditions,
)


CS1_REPORT_COLUMNS = [
    "Mapping Row",
    "Criterion ID",
    "Criterion",
    "Status",
    "Entity Class",
    "Ontology Property",
    "Related Entity Class",
    "Datatype",
    "Language",
    "Detail",
]

CRITERION_NAMES = {
    "CS-disjoint": "Type compatibility",
    "CS-domain": "Domain compatibility",
    "CS-range": "Object-range compatibility",
    "CS-dtype": "Datatype compatibility",
    "CS-pkind": "Property-kind compatibility",
    "CS-lang": "Language-tag compatibility",
}

STATUSES = ("compatible", "incompatible", "unknown")

XSD_NS = str(XSD)
RDF_NS = str(RDF)
RDFS_LITERAL = str(RDFS.Literal)
RDF_LANGSTRING = str(RDF.langString)

# Immediate datatype-supertype relations sufficient for the XML Schema datatypes
# recognized by SV1. The transitive closure is computed by _datatype_ancestors().
_DATATYPE_PARENTS: dict[str, str] = {
    str(XSD.normalizedString): str(XSD.string),
    str(XSD.token): str(XSD.normalizedString),
    str(XSD.language): str(XSD.token),
    str(XSD.Name): str(XSD.token),
    str(XSD.NCName): str(XSD.Name),
    str(XSD.ID): str(XSD.NCName),
    str(XSD.IDREF): str(XSD.NCName),
    str(XSD.ENTITY): str(XSD.NCName),
    str(XSD.integer): str(XSD.decimal),
    str(XSD.nonPositiveInteger): str(XSD.integer),
    str(XSD.negativeInteger): str(XSD.nonPositiveInteger),
    str(XSD.long): str(XSD.integer),
    str(XSD.int): str(XSD.long),
    str(XSD.short): str(XSD.int),
    str(XSD.byte): str(XSD.short),
    str(XSD.nonNegativeInteger): str(XSD.integer),
    str(XSD.unsignedLong): str(XSD.nonNegativeInteger),
    str(XSD.unsignedInt): str(XSD.unsignedLong),
    str(XSD.unsignedShort): str(XSD.unsignedInt),
    str(XSD.unsignedByte): str(XSD.unsignedShort),
    str(XSD.positiveInteger): str(XSD.nonNegativeInteger),
    str(XSD.dateTimeStamp): str(XSD.dateTime),
    str(XSD.dayTimeDuration): str(XSD.duration),
    str(XSD.yearMonthDuration): str(XSD.duration),
}

_STRING_LIKE_DATATYPES = {
    str(XSD.string),
    str(XSD.normalizedString),
    str(XSD.token),
    str(XSD.language),
    str(XSD.Name),
    str(XSD.NCName),
    str(XSD.ID),
    str(XSD.IDREF),
    str(XSD.ENTITY),
    RDF_LANGSTRING,
}


def _read_mapping(mapping_path: Path) -> pd.DataFrame:
    suffix = mapping_path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(mapping_path).fillna("")
    return pd.read_csv(mapping_path, sep=None, engine="python").fillna("")


def _infer_row_source(row: pd.Series, *, default_source: str | None) -> str | None:
    data_ref_raw = clean_cell(row.get("Data Reference"))
    if data_ref_raw:
        try:
            return parse_data_reference(data_ref_raw, default_source=default_source).source
        except ValueError:
            pass

    join_raw = clean_cell(row.get("Join"))
    if join_raw:
        try:
            joins = parse_source_join_conditions(join_raw, default_source=default_source)
            child_sources = {condition["child_source"] for condition in joins}
            if len(child_sources) == 1:
                return next(iter(child_sources))
        except MappingValidationError:
            pass

    return default_source


def _expand_term(
    raw_value: str,
    prefixes: Mapping[str, str],
    *,
    field_name: str,
) -> tuple[str | None, str | None]:
    try:
        return expand_curie(raw_value, prefixes, field_name=field_name), None
    except MappingValidationError as exc:
        return None, str(exc)


def _row_result(
    row_number: int,
    criterion_id: str,
    status: str,
    row: pd.Series,
    detail: str,
) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"Unsupported CS1 status: {status}")
    return {
        "Mapping Row": row_number,
        "Criterion ID": criterion_id,
        "Criterion": CRITERION_NAMES[criterion_id],
        "Status": status,
        "Entity Class": clean_cell(row.get("Entity Class")),
        "Ontology Property": clean_cell(row.get("Ontology Property")),
        "Related Entity Class": clean_cell(row.get("Related Entity Class")),
        "Datatype": clean_cell(row.get("Datatype")),
        "Language": clean_cell(row.get("Language Annotations")),
        "Detail": detail,
    }


def _classes_hierarchically_compatible(
    left: str,
    right: str,
    closure: OntologyClosure,
) -> bool:
    if left == right:
        return True
    return (
        right in closure.ancestors(left, include_self=False)
        or left in closure.ancestors(right, include_self=False)
    )


def _class_constraint_status(
    predicted_class: str,
    constraints: frozenset[str],
    closure: OntologyClosure,
) -> tuple[str, str]:
    """Compare one predicted class against conjunctive named domain/range constraints."""
    if predicted_class not in closure.classes:
        return "unknown", f"Predicted class {predicted_class} is not indexed as a named class."
    if not constraints:
        return "unknown", "No named domain/range constraint is declared for this property."

    satisfied: list[str] = []
    unresolved: list[str] = []
    conflicts: list[tuple[str, list[tuple[str, str]]]] = []

    predicted_ancestors = closure.ancestors(predicted_class)
    for constraint in sorted(constraints):
        if constraint in predicted_ancestors:
            satisfied.append(constraint)
            continue
        witnesses = sorted(closure.disjoint_witnesses(predicted_class, constraint))
        if witnesses:
            conflicts.append((constraint, witnesses))
        else:
            unresolved.append(constraint)

    if conflicts:
        rendered = "; ".join(
            f"{constraint} conflicts via {witnesses}"
            for constraint, witnesses in conflicts
        )
        return "incompatible", rendered
    if unresolved:
        return (
            "unknown",
            "Could not establish subclass compatibility or disjointness for: "
            + ", ".join(unresolved),
        )
    return "compatible", "Predicted class satisfies all named domain/range constraints: " + ", ".join(satisfied)


def _recognized_datatype_iri(iri: str) -> bool:
    if iri.startswith(XSD_NS):
        return iri[len(XSD_NS) :] in XSD_DATATYPES
    if iri.startswith(RDF_NS):
        return iri[len(RDF_NS) :] in RDF_DATATYPES
    return False


def _literal_ranges(constraints: frozenset[str]) -> list[str]:
    return sorted(c for c in constraints if c == RDFS_LITERAL or _recognized_datatype_iri(c))


def _entity_range_status(
    classes: set[str], constraints: frozenset[str], closure: OntologyClosure,
) -> tuple[str, str]:
    literal_ranges = _literal_ranges(constraints)
    if literal_ranges:
        return "incompatible", "Entity-valued object conflicts with literal range(s): " + ", ".join(literal_ranges)
    if not classes:
        return "unknown", "No named object type is available for range comparison."
    checks = [_class_constraint_status(c, constraints, closure) for c in sorted(classes)]
    for status in ("incompatible", "compatible", "unknown"):
        details = [detail for outcome, detail in checks if outcome == status]
        if details:
            return status, "; ".join(details)
    raise AssertionError("No class checks")


def _datatype_ancestors(datatype: str) -> frozenset[str]:
    values = {datatype}
    current = datatype
    while current in _DATATYPE_PARENTS:
        current = _DATATYPE_PARENTS[current]
        if current in values:
            break
        values.add(current)
    values.add(RDFS_LITERAL)
    return frozenset(values)


def _datatype_constraint_status(
    datatype: str,
    constraints: frozenset[str],
) -> tuple[str, str]:
    if not _recognized_datatype_iri(datatype):
        return "unknown", f"Datatype {datatype} is not a recognized RDF/XML Schema datatype."
    if not constraints:
        return "unknown", "No named range is declared for this property."

    ancestors = _datatype_ancestors(datatype)
    satisfied: list[str] = []
    unresolved: list[str] = []
    incompatible: list[str] = []

    for constraint in sorted(constraints):
        if constraint in ancestors:
            satisfied.append(constraint)
            continue
        if constraint == RDF_LANGSTRING:
            incompatible.append(constraint)
            continue
        if _recognized_datatype_iri(constraint):
            incompatible.append(constraint)
        else:
            unresolved.append(constraint)

    if incompatible:
        return (
            "incompatible",
            f"Datatype {datatype} is not compatible with declared range(s): "
            + ", ".join(incompatible),
        )
    if unresolved:
        return (
            "unknown",
            "Range contains named terms that are not recognized datatypes: "
            + ", ".join(unresolved),
        )
    return "compatible", f"Datatype {datatype} satisfies declared range(s): " + ", ".join(satisfied)


def _object_mode(row: pd.Series) -> str | None:
    """Classify declared object kind, not the validity of the mapping itself."""
    declared = clean_cell(row.get("Object Term Type"))
    if declared not in (None, "rr:IRI", "rr:Literal"):
        return None
    if (clean_cell(row.get("Related Entity Class")) or clean_cell(row.get("Join"))
            or clean_cell(row.get("Function Name")) in (ENUM_NAME, ENUM_IRI)):
        return None if declared == "rr:Literal" else "entity"
    raw = clean_cell(row.get("Data Reference"))
    if raw:
        try:
            ref = parse_data_reference(raw, default_source="__unqualified__")
            if ref.kind == "constant_iri":
                return None if declared == "rr:Literal" else "entity"
            if ref.kind == "constant_literal" and declared == "rr:IRI":
                return None
        except ValueError:
            return None
    if declared == "rr:IRI":
        return "entity"
    if declared == "rr:Literal":
        return "literal"
    if any(
        clean_cell(row.get(field))
        for field in (
            "Data Reference",
            "Datatype",
            "Language Annotations",
            "Function Name",
            "Function Output",
        )
    ):
        return "literal"
    return None


def _property_kind_status(
    property_iri: str,
    object_mode: str | None,
    closure: OntologyClosure,
) -> tuple[str, str]:
    if object_mode is None:
        return "unknown", "Could not determine whether the mapping produces an entity or literal object."

    kinds = closure.property_kinds(property_iri)
    logical_kinds = kinds & {"object", "datatype"}
    if len(logical_kinds) != 1:
        if not logical_kinds:
            return (
                "unknown",
                "Ontology does not establish this property as owl:ObjectProperty or owl:DatatypeProperty.",
            )
        return "unknown", f"Property has ambiguous effective kinds: {sorted(logical_kinds)}."

    property_kind = next(iter(logical_kinds))
    expected_mode = "entity" if property_kind == "object" else "literal"
    if object_mode == expected_mode:
        return "compatible", f"{property_kind} property is used with a {object_mode} object."
    return (
        "incompatible",
        f"{property_kind} property requires a {expected_mode} object, but the mapping produces a {object_mode} object.",
    )


def _language_status(row: pd.Series, prefixes: Mapping[str, str]) -> tuple[str, str]:
    if _object_mode(row) == "entity":
        return "incompatible", "A language tag is attached to an entity-valued object mapping."

    datatype_raw = clean_cell(row.get("Datatype"))
    if not datatype_raw:
        return "compatible", "Language tag is used on a literal mapping without a conflicting datatype."

    datatype, error = _expand_term(datatype_raw, prefixes, field_name="Datatype")
    if error or datatype is None:
        return "unknown", error or "Could not resolve datatype."
    if datatype in _STRING_LIKE_DATATYPES:
        return "compatible", f"Language tag is used with string-like datatype {datatype}."
    if _recognized_datatype_iri(datatype):
        return "incompatible", f"Language tag is not compatible with non-string datatype {datatype}."
    return "unknown", f"Could not establish whether datatype {datatype} is string-like."


def mapping_consistency_report(
    mapping_path: Path,
    source_paths: Path | list[Path] | tuple[Path, ...],
    closure: OntologyClosure,
    *,
    base_prefix: str = "http://example.org/",
    extra_prefixes: Mapping[str, str] | None = None,
) -> pd.DataFrame:
    """Evaluate criterion-level mapping consistency (CS1).

    The evaluator is deliberately gold-independent. It assigns each applicable
    prediction one of ``compatible``, ``incompatible`` or ``unknown``. Missing
    ontology axioms therefore remain unknown rather than being interpreted as
    violations under a closed-world assumption.
    """
    if isinstance(source_paths, Path):
        sources = [source_paths]
    else:
        sources = [Path(path) for path in source_paths]

    source_registry = build_source_registry(sources)
    default_source = next(iter(source_registry)) if len(source_registry) == 1 else None
    prefixes = build_prefix_registry(base_prefix=base_prefix, extra_prefixes=extra_prefixes)
    mapping_df = _read_mapping(mapping_path)
    results: list[dict[str, Any]] = []

    # CS-disjoint is evaluated across class predictions that refer to the same
    # generated subject identity (logical source + normalized subject template).
    subject_groups: dict[tuple[str, str], list[tuple[int, pd.Series, str]]] = {}
    for row_index, row in mapping_df.iterrows():
        entity_class_raw = clean_cell(row.get("Entity Class"))
        subject_generation = clean_cell(row.get("Subject Generation"))
        if not entity_class_raw:
            continue

        entity_class, error = _expand_term(entity_class_raw, prefixes, field_name="Entity Class")
        if error or entity_class is None:
            continue
        row_source = _infer_row_source(row, default_source=default_source)
        try:
            normalized_subject = expand_iri_template(subject_generation, prefixes) if subject_generation else None
        except MappingValidationError:
            normalized_subject = None

        # An unresolved identity must not suppress the intrinsic class check or
        # accidentally combine unrelated subjects.
        key = (row_source, normalized_subject) if row_source and normalized_subject else ("row", str(row_index))
        subject_groups.setdefault(key, []).append((int(row_index) + 2, row, entity_class))

    for (_source, _subject), assignments in subject_groups.items():
        distinct_classes = {entity_class for _, _, entity_class in assignments}
        for row_number, row, entity_class in assignments:
            others = distinct_classes - {entity_class}
            conflicts = sorted(
                other
                for other in others
                if closure.are_disjoint(entity_class, other)
            )
            self_conflicts = sorted(closure.disjoint_witnesses(entity_class, entity_class))
            if self_conflicts:
                detail = f"Predicted class {entity_class} inherits disjoint ancestors: {self_conflicts}"
                status = "incompatible"
            elif conflicts:
                detail = (
                    f"Class {entity_class} is disjoint with other class assignment(s) for the same subject: "
                    + ", ".join(conflicts)
                )
                status = "incompatible"
            elif entity_class not in closure.classes:
                detail = f"Predicted class {entity_class} is not indexed as a named class."
                status = "unknown"
            elif all(
                _classes_hierarchically_compatible(entity_class, other, closure)
                for other in others
            ):
                detail = "No conflict in the named ancestor closure; subject types are identical or hierarchically compatible."
                status = "compatible"
            else:
                detail = (
                    "Multiple class assignments exist for the same subject, but neither hierarchical compatibility "
                    "nor disjointness can be established for all pairs."
                )
                status = "unknown"
            results.append(_row_result(row_number, "CS-disjoint", status, row, detail))

    for row_index, row in mapping_df.iterrows():
        row_number = int(row_index) + 2
        property_raw = clean_cell(row.get("Ontology Property"))
        entity_class_raw = clean_cell(row.get("Entity Class"))
        related_class_raw = clean_cell(row.get("Related Entity Class"))
        datatype_raw = clean_cell(row.get("Datatype"))
        language = clean_cell(row.get("Language Annotations"))

        property_iri: str | None = None
        property_error: str | None = None
        if property_raw:
            property_iri, property_error = _expand_term(
                property_raw,
                prefixes,
                field_name="Ontology Property",
            )

        if property_raw and entity_class_raw:
            entity_class, class_error = _expand_term(
                entity_class_raw,
                prefixes,
                field_name="Entity Class",
            )
            if property_error or property_iri is None:
                status, detail = "unknown", property_error or "Could not resolve property."
            elif class_error or entity_class is None:
                status, detail = "unknown", class_error or "Could not resolve entity class."
            else:
                status, detail = _class_constraint_status(
                    entity_class,
                    closure.domains(property_iri),
                    closure,
                )
            results.append(_row_result(row_number, "CS-domain", status, row, detail))

        if property_raw and _object_mode(row) == "entity":
            related_class, related_error = _expand_term(
                related_class_raw or "",
                prefixes,
                field_name="Related Entity Class",
            )
            if property_error or property_iri is None:
                status, detail = "unknown", property_error or "Could not resolve property."
            else:
                status, detail = _entity_range_status(
                    {related_class} if related_class and not related_error else set(),
                    closure.ranges(property_iri),
                    closure,
                )
            results.append(_row_result(row_number, "CS-range", status, row, detail))

        if property_raw and datatype_raw:
            datatype_iri, datatype_error = _expand_term(
                datatype_raw,
                prefixes,
                field_name="Datatype",
            )
            if property_error or property_iri is None:
                status, detail = "unknown", property_error or "Could not resolve property."
            elif datatype_error or datatype_iri is None:
                status, detail = "unknown", datatype_error or "Could not resolve datatype."
            else:
                status, detail = _datatype_constraint_status(
                    datatype_iri,
                    closure.ranges(property_iri),
                )
            results.append(_row_result(row_number, "CS-dtype", status, row, detail))

        if property_raw:
            if property_error or property_iri is None:
                status, detail = "unknown", property_error or "Could not resolve property."
            else:
                status, detail = _property_kind_status(
                    property_iri,
                    _object_mode(row),
                    closure,
                )
            results.append(_row_result(row_number, "CS-pkind", status, row, detail))

        if language:
            status, detail = _language_status(row, prefixes)
            results.append(_row_result(row_number, "CS-lang", status, row, detail))

    return pd.DataFrame(results, columns=CS1_REPORT_COLUMNS)


def summarize_cs1(report: pd.DataFrame) -> dict[str, Any]:
    """Summarize CS1 status rates per criterion and macro-average them."""
    criteria: dict[str, Any] = {}
    if report.empty:
        return {
            "criteria": criteria,
            "macro": {status: None for status in STATUSES},
            "totals": {
                "applicable": 0,
                "compatible": 0,
                "incompatible": 0,
                "unknown": 0,
            },
        }

    for criterion_id, group in report.groupby("Criterion ID", sort=True):
        applicable = len(group)
        counts = {
            status: int((group["Status"] == status).sum())
            for status in STATUSES
        }
        criteria[str(criterion_id)] = {
            "name": str(group.iloc[0]["Criterion"]),
            "applicable": applicable,
            "counts": counts,
            "rates": {
                status: counts[status] / applicable if applicable else None
                for status in STATUSES
            },
        }

    macro: dict[str, float | None] = {}
    for status in STATUSES:
        rates = [
            criterion["rates"][status]
            for criterion in criteria.values()
            if criterion["rates"][status] is not None
        ]
        macro[status] = sum(rates) / len(rates) if rates else None

    totals = {
        "applicable": len(report),
        **{
            status: int((report["Status"] == status).sum())
            for status in STATUSES
        },
    }
    return {
        "criteria": criteria,
        "macro": macro,
        "totals": totals,
    }


def write_cs1_report(report: pd.DataFrame, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix == ".csv":
        report.to_csv(out_path, index=False)
    elif suffix in {".xlsx", ".xls"}:
        report.to_excel(out_path, index=False)
    else:
        raise MappingValidationError(f"CS1 report must be CSV or XLSX, got: {out_path}")


def write_cs1_summary(summary: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() != ".json":
        raise MappingValidationError(f"CS1 summary must be JSON, got: {out_path}")
    out_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
