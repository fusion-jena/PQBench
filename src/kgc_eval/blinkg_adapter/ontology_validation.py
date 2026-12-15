from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import pandas as pd
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.blinkg_adapter.mapping_validation import SV1_REPORT_COLUMNS
from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie
from kgc_eval.blinkg_adapter.validation import MappingValidationError, clean_cell


CRITERION_NAMES = {
    "SV-class": "Ontology class existence",
    "SV-prop": "Ontology property existence",
}

RDF_FORMAT_BY_SUFFIX = {
    ".ttl": "turtle",
    ".rdf": "xml",
    ".owl": "xml",
    ".xml": "xml",
    ".nt": "nt",
    ".n3": "n3",
    ".jsonld": "json-ld",
}

CLASS_TYPES = {
    RDFS.Class,
    OWL.Class,
    OWL.DeprecatedClass,
}

PROPERTY_TYPES = {
    RDF.Property,
    OWL.ObjectProperty,
    OWL.DatatypeProperty,
    OWL.AnnotationProperty,
    OWL.FunctionalProperty,
    OWL.InverseFunctionalProperty,
    OWL.TransitiveProperty,
    OWL.SymmetricProperty,
    OWL.AsymmetricProperty,
    OWL.ReflexiveProperty,
    OWL.IrreflexiveProperty,
    OWL.DeprecatedProperty,
}

# Core RDF/RDFS/OWL terms are part of the evaluator's language environment and
# do not require a downloaded vocabulary file in each benchmark dataset.
BUILTIN_CLASSES = {
    RDFS.Resource,
    RDFS.Class,
    RDFS.Literal,
    RDF.Property,
    OWL.Thing,
    OWL.Nothing,
    OWL.Class,
    OWL.Restriction,
    OWL.ObjectProperty,
    OWL.DatatypeProperty,
    OWL.AnnotationProperty,
    OWL.Ontology,
}

BUILTIN_PROPERTIES = {
    RDF.type,
    RDF.value,
    RDF.subject,
    RDF.predicate,
    RDF.object,
    RDFS.label,
    RDFS.comment,
    RDFS.subClassOf,
    RDFS.subPropertyOf,
    RDFS.domain,
    RDFS.range,
    RDFS.seeAlso,
    RDFS.isDefinedBy,
    OWL.sameAs,
    OWL.equivalentClass,
    OWL.equivalentProperty,
    OWL.inverseOf,
    OWL.disjointWith,
    OWL.onProperty,
    OWL.someValuesFrom,
    OWL.allValuesFrom,
    OWL.hasValue,
}


@dataclass
class OntologyIndex:
    """Class/property declarations extracted from a frozen ontology set."""

    files: tuple[Path, ...]
    class_sources: dict[str, set[str]]
    property_sources: dict[str, set[str]]

    @property
    def classes(self) -> set[str]:
        return set(self.class_sources)

    @property
    def properties(self) -> set[str]:
        return set(self.property_sources)


def _record(mapping: dict[str, set[str]], term: URIRef, source: str) -> None:
    mapping.setdefault(str(term), set()).add(source)


def _rdf_format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in RDF_FORMAT_BY_SUFFIX:
        raise MappingValidationError(
            f"Unsupported ontology format {path.suffix!r} for {path}; "
            f"expected one of {sorted(RDF_FORMAT_BY_SUFFIX)}."
        )
    return RDF_FORMAT_BY_SUFFIX[suffix]


def discover_dataset_ontologies(input_dir: Path) -> list[Path]:
    """Discover local ontology snapshots in a benchmark dataset's Ontologies/."""
    root = input_dir.resolve()
    if root.name.lower() == "inputdata":
        root = root.parent

    ontology_dir = root / "Ontologies"
    if not ontology_dir.is_dir():
        return []

    return sorted(
        path
        for path in ontology_dir.iterdir()
        if path.is_file() and path.suffix.lower() in RDF_FORMAT_BY_SUFFIX
    )


def load_ontology_index(ontology_paths: list[Path] | tuple[Path, ...]) -> OntologyIndex:
    """Load local ontology snapshots without following remote owl:imports."""
    paths = tuple(sorted({Path(path).resolve() for path in ontology_paths}, key=str))
    if not paths:
        raise MappingValidationError("No ontology files were supplied for ontology-aware validation.")

    class_sources: dict[str, set[str]] = {}
    property_sources: dict[str, set[str]] = {}
    builtin_source = "RDF/RDFS/OWL built-in"

    for term in BUILTIN_CLASSES:
        _record(class_sources, term, builtin_source)
    for term in BUILTIN_PROPERTIES:
        _record(property_sources, term, builtin_source)

    for path in paths:
        if not path.is_file():
            raise MappingValidationError(f"Ontology file does not exist: {path}")

        graph = Graph()
        try:
            graph.parse(path, format=_rdf_format(path))
        except Exception as exc:
            raise MappingValidationError(f"Could not parse ontology {path}: {exc}") from exc

        source = path.name

        for class_type in CLASS_TYPES:
            for subject in graph.subjects(RDF.type, class_type):
                if isinstance(subject, URIRef):
                    _record(class_sources, subject, source)

        for property_type in PROPERTY_TYPES:
            for subject in graph.subjects(RDF.type, property_type):
                if isinstance(subject, URIRef):
                    _record(property_sources, subject, source)

        # Terms used in schema axioms are semantically classes/properties even
        # when a vocabulary omits an explicit rdf:type declaration.
        for predicate in (RDFS.subClassOf, OWL.equivalentClass, OWL.disjointWith):
            for subject, obj in graph.subject_objects(predicate):
                if isinstance(subject, URIRef):
                    _record(class_sources, subject, source)
                if isinstance(obj, URIRef):
                    _record(class_sources, obj, source)

        for predicate in (RDFS.subPropertyOf, OWL.equivalentProperty, OWL.inverseOf):
            for subject, obj in graph.subject_objects(predicate):
                if isinstance(subject, URIRef):
                    _record(property_sources, subject, source)
                if isinstance(obj, URIRef):
                    _record(property_sources, obj, source)

        for predicate in (RDFS.domain, RDFS.range):
            for subject, obj in graph.subject_objects(predicate):
                if isinstance(subject, URIRef):
                    _record(property_sources, subject, source)
                if isinstance(obj, URIRef):
                    _record(class_sources, obj, source)

        for obj in graph.objects(None, OWL.onProperty):
            if isinstance(obj, URIRef):
                _record(property_sources, obj, source)

    return OntologyIndex(
        files=paths,
        class_sources=class_sources,
        property_sources=property_sources,
    )


def _read_mapping(mapping_path: Path) -> pd.DataFrame:
    suffix = mapping_path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(mapping_path).fillna("")
    return pd.read_csv(mapping_path, sep=None, engine="python").fillna("")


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


def _existence_result(
    *,
    row_number: int,
    criterion_id: str,
    raw_value: str,
    field_name: str,
    prefixes: Mapping[str, str],
    sources_by_iri: Mapping[str, set[str]],
) -> dict[str, Any]:
    try:
        iri = expand_curie(raw_value, prefixes, field_name=field_name)
    except MappingValidationError as exc:
        return _result(row_number, criterion_id, raw_value, False, str(exc))

    sources = sorted(sources_by_iri.get(iri, set()))
    if sources:
        return _result(
            row_number,
            criterion_id,
            raw_value,
            True,
            f"{field_name} resolves to {iri} and is declared in: {', '.join(sources)}.",
        )

    kind = "class" if criterion_id == "SV-class" else "property"
    return _result(
        row_number,
        criterion_id,
        raw_value,
        False,
        f"{field_name} resolves to {iri}, but that IRI is not declared as a {kind} "
        "in the supplied ontology set.",
    )


def mapping_ontology_existence_report(
    mapping_path: Path,
    ontology_index: OntologyIndex,
    *,
    base_prefix: str = "http://example.org/",
    extra_prefixes: Mapping[str, str] | None = None,
) -> pd.DataFrame:
    """Evaluate class/property existence for BLINKG ontology-term predictions."""
    prefixes = build_prefix_registry(
        base_prefix=base_prefix,
        extra_prefixes=extra_prefixes,
    )
    mapping_df = _read_mapping(mapping_path)
    results: list[dict[str, Any]] = []

    for row_index, row in mapping_df.iterrows():
        row_number = int(row_index) + 2

        ontology_property = clean_cell(row.get("Ontology Property"))
        if ontology_property:
            results.append(
                _existence_result(
                    row_number=row_number,
                    criterion_id="SV-prop",
                    raw_value=ontology_property,
                    field_name="Ontology Property",
                    prefixes=prefixes,
                    sources_by_iri=ontology_index.property_sources,
                )
            )

        for field_name in ("Entity Class", "Related Entity Class"):
            class_value = clean_cell(row.get(field_name))
            if class_value:
                results.append(
                    _existence_result(
                        row_number=row_number,
                        criterion_id="SV-class",
                        raw_value=class_value,
                        field_name=field_name,
                        prefixes=prefixes,
                        sources_by_iri=ontology_index.class_sources,
                    )
                )

    return pd.DataFrame(results, columns=SV1_REPORT_COLUMNS)
