from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from kgc_eval.blinkg_adapter.prefixes import (
    build_prefix_registry,
    expand_curie,
    expand_iri_template,
)
from kgc_eval.blinkg_adapter.references import DataReference, parse_data_reference
from kgc_eval.blinkg_adapter.parent_resolution import diagnose_parents
from kgc_eval.blinkg_adapter.source_preprocessing import prepare_source_expressions
from kgc_eval.blinkg_adapter.association_joins import lower_multisource_joins
from kgc_eval.blinkg_adapter.mapping_functions import compile_function
from kgc_eval.blinkg_adapter.enum_preprocessing import prepare_enum_sources
from kgc_eval.blinkg_adapter.validation import (
    MappingValidationError,
    build_source_registry,
    clean_cell,
    extract_template_variables,
    parse_source_join_conditions,
    validate_source_references,
)


REQUIRED_COLUMNS = [
    "Data Reference",
    "Ontology Property",
    "Entity Class",
    "Related Entity Class",
    "Subject Generation",
    "Join",
    "Datatype",
    "Language Annotations",
    "Function Name",
    "Function Output",
]

GroupKey = tuple[str, str, str | None]


def _clean(value: Any) -> str | None:
    return clean_cell(value)


def _safe_id(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    return text or "mapping"


def _guess_source_format(source_path: Path) -> str:
    suffix = source_path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".tsv":
        return "tsv"
    if suffix == ".json":
        return "json"
    if suffix == ".xml":
        return "xml"
    raise ValueError(f"Could not infer source format from: {source_path}")


def _read_mapping_table(mapping_path: Path) -> pd.DataFrame:
    if mapping_path.suffix.lower() in {".xlsx", ".xls"}:
        return pd.read_excel(mapping_path).fillna("")
    return pd.read_csv(mapping_path, sep=None, engine="python").fillna("")


def _normalize_sources(source_paths: Path | list[Path] | tuple[Path, ...]) -> list[Path]:
    if isinstance(source_paths, Path):
        return [source_paths]
    return [Path(path) for path in source_paths]


def _row_source(row: pd.Series, *, default_source: str | None = None) -> str:
    data_ref_raw = _clean(row.get("Data Reference"))
    if data_ref_raw:
        return parse_data_reference(data_ref_raw, default_source=default_source).source

    join_raw = _clean(row.get("Join"))
    if join_raw:
        joins = parse_source_join_conditions(join_raw, default_source=default_source)
        if joins:
            return joins[0]["child_source"]

    if default_source:
        return default_source

    raise MappingValidationError(
        "Cannot determine logical source for mapping row. Use a source-qualified Data Reference or Join."
    )


def _active_rows(df: pd.DataFrame) -> pd.DataFrame:
    mask = df.apply(
        lambda row: bool(
            _clean(row.get("Ontology Property"))
            or (_clean(row.get("Entity Class")) and _clean(row.get("Subject Generation")))
        ),
        axis=1,
    )
    return df.loc[mask].copy()


def _make_groups(df: pd.DataFrame, *, default_source: str | None) -> dict[GroupKey, list[pd.Series]]:
    grouped: dict[GroupKey, list[pd.Series]] = {}
    for _, row in df.iterrows():
        subject_generation = _clean(row["Subject Generation"])
        entity_class = _clean(row["Entity Class"])
        if not subject_generation:
            raise ValueError("Each active mapping row needs Subject Generation")
        source = _row_source(row, default_source=default_source)
        key = (source, subject_generation, entity_class)
        grouped.setdefault(key, []).append(row)
    return grouped


def _make_tm_ids(grouped: dict[GroupKey, list[pd.Series]]) -> dict[GroupKey, str]:
    tm_ids: dict[GroupKey, str] = {}
    for idx, key in enumerate(grouped.keys(), start=1):
        source, _, entity_class = key
        tm_ids[key] = f"TM_{idx}_{_safe_id(source)}_{_safe_id(entity_class or 'entity')}"
    return tm_ids


def _make_source_class_index(grouped: dict[GroupKey, list[pd.Series]]) -> dict[tuple[str, str], list[GroupKey]]:
    index: dict[tuple[str, str], list[GroupKey]] = {}
    for key in grouped:
        source, _, entity_class = key
        if entity_class:
            index.setdefault((source, entity_class), []).append(key)
    return index


def _data_reference(row: pd.Series, *, default_source: str | None = None) -> DataReference:
    raw = _clean(row["Data Reference"])
    if not raw:
        raise ValueError("Object mapping requires Data Reference")
    return parse_data_reference(raw, default_source=default_source)


def _apply_literal_metadata(
    object_map: dict[str, Any],
    row: pd.Series,
    *,
    prefixes: Mapping[str, str],
) -> dict[str, Any]:
    datatype = _clean(row["Datatype"])
    language = _clean(row["Language Annotations"])
    if datatype and language:
        if datatype in {"xsd:langString", "http://www.w3.org/1999/02/22-rdf-syntax-ns#langString"}:
            datatype = None  # Language-tagged literals imply rdf:langString.
        else:
            raise ValueError("Object map cannot have both datatype and language")
    if datatype:
        object_map["datatype"] = expand_curie(
            datatype, prefixes, field_name="Datatype"
        )
    if language:
        object_map["language"] = language
    return object_map


def _literal_object_map(
    row: pd.Series,
    *,
    default_source: str | None,
    prefixes: Mapping[str, str],
) -> dict[str, Any]:
    data_ref = _data_reference(row, default_source=default_source)
    if data_ref.kind == "constant_iri":
        if _clean(row["Datatype"]) or _clean(row["Language Annotations"]):
            raise ValueError("IRI constants cannot have datatype or language")
        return {"term_type": "iri", "constant": data_ref.value}
    if data_ref.kind == "constant_literal":
        return _apply_literal_metadata(
            {"term_type": "literal", "constant": data_ref.value},
            row,
            prefixes=prefixes,
        )
    return _apply_literal_metadata(
        {"term_type": "literal", "reference": data_ref.value},
        row,
        prefixes=prefixes,
    )


def _iri_reference_object_map(
    row: pd.Series,
    *,
    default_source: str | None,
) -> dict[str, Any]:
    data_ref = _data_reference(row, default_source=default_source)
    if data_ref.kind == "constant_iri":
        return {"term_type": "iri", "constant": data_ref.value}
    if data_ref.kind != "reference":
        raise ValueError("Entity-valued object mappings require a source reference or IRI constant")
    return {"term_type": "iri", "reference": data_ref.value}


def _parent_object_map(
    row: pd.Series,
    *,
    row_source: str,
    default_source: str | None,
    tm_ids: dict[GroupKey, str],
    source_class_index: dict[tuple[str, str], list[GroupKey]],
    parent_overrides: Mapping[int, GroupKey] | None = None,
) -> dict[str, Any]:
    related_class = _clean(row["Related Entity Class"])
    if not related_class:
        raise ValueError("Parent object map requires Related Entity Class")

    join_raw = _clean(row["Join"])
    join_conditions = parse_source_join_conditions(
        join_raw, default_source=row_source or default_source
    )
    if not join_conditions:
        return _iri_reference_object_map(row, default_source=default_source)

    parent_sources = {condition["parent_source"] for condition in join_conditions}
    if len(parent_sources) != 1:
        raise ValueError("All join conditions in one mapping row must target the same parent source")
    parent_source = next(iter(parent_sources))

    candidate_parent_keys = source_class_index.get((parent_source, related_class), [])
    if not candidate_parent_keys and parent_overrides and row.name in parent_overrides:
        candidate_parent_keys = [parent_overrides[row.name]]
    if not candidate_parent_keys:
        raise ValueError(
            f"Join targets {parent_source!r} and Related Entity Class {related_class!r}, "
            "but no matching parent TriplesMap exists."
        )
    if len(candidate_parent_keys) > 1:
        candidates = ", ".join(tm_ids[key] for key in candidate_parent_keys)
        raise ValueError(
            f"Join target {parent_source!r} / {related_class!r} is ambiguous. "
            f"Candidate TriplesMaps: {candidates}."
        )

    return {
        "term_type": "iri",
        "parent_triples_map": tm_ids[candidate_parent_keys[0]],
        "join_conditions": [
            {"child": condition["child"], "parent": condition["parent"]}
            for condition in join_conditions
        ],
    }


def _object_map_from_row(
    row: pd.Series,
    *,
    row_source: str,
    default_source: str | None,
    tm_ids: dict[GroupKey, str],
    source_class_index: dict[tuple[str, str], list[GroupKey]],
    prefixes: Mapping[str, str],
    parent_overrides: Mapping[int, GroupKey] | None = None,
) -> dict[str, Any]:
    # Explicit object term type, distinct from a literal's datatype.
    # Optional so the original BLINKG ten-column mapping remains valid.
    declared = _clean(row.get("Object Term Type"))
    if declared and declared not in ("rr:IRI", "rr:Literal"):
        raise MappingValidationError(
            f"Unsupported Object Term Type {declared!r}; use rr:IRI or rr:Literal"
        )
    if row.get("__kgc_enum_iri", False) is True:
        if declared and declared != "rr:IRI":
            raise MappingValidationError("Enum-generated objects must be IRIs")
        reference = _data_reference(row, default_source=default_source)
        if reference.kind != "reference":
            raise MappingValidationError("Enum object reference must be a source column")
        return {"term_type":"iri", "reference":reference.value}
    if _clean(row["Related Entity Class"]):
        if declared and declared != "rr:IRI":
            raise MappingValidationError("Related Entity Class requires IRI-valued objects")
        return _parent_object_map(
            row,
            row_source=row_source,
            default_source=default_source,
            tm_ids=tm_ids,
            source_class_index=source_class_index,
            parent_overrides=parent_overrides,
        )
    if declared == "rr:IRI":
        if any(_clean(row.get(key)) for key in (
            "Datatype", "Language Annotations", "Function Name", "Function Output", "Join"
        )):
            raise MappingValidationError(
                "IRI object references cannot declare datatype, language, function, or join"
            )
        return _iri_reference_object_map(row, default_source=default_source)
    literal = _literal_object_map(
        row,
        default_source=default_source,
        prefixes=prefixes,
    )
    if _clean(row.get("Function Name")):
        return compile_function(row, prefixes, default_source, literal)
    if _clean(row.get("Function Output")):
        raise MappingValidationError("Function Output without Function Name")
    if declared == "rr:Literal" and literal["term_type"] != "literal":
        raise MappingValidationError("rr:Literal cannot be used for an IRI constant")
    return literal


def _load_source_values(source_path: Path, column: str, *, limit: int = 50) -> list[str]:
    suffix = source_path.suffix.lower()
    if suffix == ".csv":
        df = pd.read_csv(source_path, usecols=[column], nrows=limit)
    elif suffix == ".tsv":
        df = pd.read_csv(source_path, sep="\t", usecols=[column], nrows=limit)
    else:
        return []
    return [str(v).strip() for v in df[column].dropna().tolist() if str(v).strip()]


def _subject_map(
    subject_generation: str,
    *,
    source_path: Path,
    prefixes: Mapping[str, str],
) -> dict[str, Any]:
    variables = extract_template_variables(subject_generation)
    if not variables:
        expanded = expand_iri_template(subject_generation, prefixes)
        if "{" in expanded or "}" in expanded:
            raise MappingValidationError("Malformed subject IRI template")
        return {"term_type": "iri", "constant": expand_curie(expanded, prefixes, field_name="Subject Generation")}
    if (
        len(variables) == 1
        and subject_generation.strip() == "{" + next(iter(variables)) + "}"
    ):
        column = next(iter(variables))
        values = _load_source_values(source_path, column)
        if values and all(value.startswith(("http://", "https://")) for value in values):
            return {"term_type": "iri", "reference": column}

    return {
        "term_type": "iri",
        "template": expand_iri_template(subject_generation, prefixes),
    }


def blinkg_table_to_triplesmap_ir(
    mapping_path: Path,
    source_paths: Path | list[Path] | tuple[Path, ...],
    *,
    base_prefix: str = "http://example.org/",
    extra_prefixes: Mapping[str, str] | None = None,
    working_dir: Path | None = None,
    repair_ontology=None,
    parent_audit: list | None = None,
) -> dict[str, Any]:
    sources = _normalize_sources(source_paths)
    registry = build_source_registry(sources)
    original_registry = dict(registry)
    default_source = next(iter(registry)) if len(registry) == 1 else None
    prefixes = build_prefix_registry(
        base_prefix=base_prefix,
        extra_prefixes=extra_prefixes,
    )

    df = _read_mapping_table(mapping_path)
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"Mapping table is missing required columns: {missing}")

    df = _active_rows(df)
    if df["Function Name"].isna().any():
        raise MappingValidationError("Missing Function Name cell")
    if any(_clean(row.get("Function Name")) and _clean(row.get("Join"))
           for _,row in df.iterrows()):
        raise MappingValidationError("Function and entity Join cannot coexist in one row")
    # Function declarations are validated and compiled directly from rows.
    # Unknown or under-specified functions fail closed at object-map creation.
    df, sources, enum_transformations = prepare_enum_sources(
        df, sources, working_dir=working_dir / 'enums' if working_dir is not None else None,
        default_source=default_source)
    df, sources, transformations = prepare_source_expressions(df, sources, working_dir=working_dir)
    df, sources, lowered_joins = lower_multisource_joins(
        df, sources, working_dir=working_dir / 'association' if working_dir is not None else None
    )
    registry = build_source_registry(sources)
    validate_source_references(df, sources)

    grouped = _make_groups(df, default_source=default_source)
    tm_ids = _make_tm_ids(grouped)
    source_class_index = _make_source_class_index(grouped)
    parent_overrides = {}
    if parent_audit is not None or repair_ontology is not None:
        audit = parent_audit if parent_audit is not None else []
        parent_overrides = diagnose_parents(grouped, original_registry, prefixes,
                                            repair_ontology, audit,
                                            repair=repair_ontology is not None)

    triples_maps: list[dict[str, Any]] = []
    for (source, subject_generation, entity_class), rows in grouped.items():
        predicate_object_maps: list[dict[str, Any]] = []
        # Join-only typed maps retain the class identity for join resolution
        # but may explicitly omit rdf:type statements in the maintained table.
        # Absent column defaults to true (backwards compatible).
        asserted_values = set()
        for row in rows:
            raw = _clean(row.get("Assert RDF Type"))
            if raw is None:
                asserted_values.add(True)
            elif raw.lower() in ("true", "1", "yes"):
                asserted_values.add(True)
            elif raw.lower() in ("false", "0", "no"):
                asserted_values.add(False)
            else:
                raise MappingValidationError(
                    f"Invalid Assert RDF Type value {raw!r} for {source!r}"
                )
        if len(asserted_values) != 1:
            raise MappingValidationError(
                f"Conflicting Assert RDF Type flags for {source!r}, "
                f"template {subject_generation!r}, class {entity_class!r}"
            )
        if entity_class and asserted_values.pop():
            predicate_object_maps.append(
                {
                    "predicate_constant": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
                    "object_map": {
                        "term_type": "iri",
                        "constant": expand_curie(
                            entity_class,
                            prefixes,
                            field_name="Entity Class",
                        ),
                    },
                }
            )

        for row in rows:
            predicate = _clean(row["Ontology Property"])
            if not predicate:
                continue
            predicate_object_maps.append(
                {
                    "predicate_constant": expand_curie(
                        predicate,
                        prefixes,
                        field_name="Ontology Property",
                    ),
                    "object_map": _object_map_from_row(
                        row,
                        row_source=source,
                        default_source=default_source,
                        tm_ids=tm_ids,
                        source_class_index=source_class_index,
                        prefixes=prefixes,
                        parent_overrides=parent_overrides,
                    ),
                }
            )

        triples_maps.append(
            {
                "id": tm_ids[(source, subject_generation, entity_class)],
                "logical_source": source,
                "subject_map": _subject_map(
                    subject_generation,
                    source_path=registry[source],
                    prefixes=prefixes,
                ),
                "predicate_object_maps": predicate_object_maps,
            }
        )

    return {
        "prefixes": prefixes,
        "source_transformations": enum_transformations + transformations + lowered_joins,
        "sources": [
            {
                "id": name,
                "access": str(path).replace("\\", "/"),
                "format": _guess_source_format(path),
            }
            for name, path in registry.items()
        ],
        "triples_maps": triples_maps,
    }
