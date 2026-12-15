from __future__ import annotations

from pathlib import Path

import pandas as pd

from kgc_eval.blinkg_adapter.mapping_consistency import (
    mapping_consistency_report,
    summarize_cs1,
)
from kgc_eval.blinkg_adapter.ontology_closure import build_ontology_closure


MAPPING_COLUMNS = [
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


def write_ttl(path: Path, body: str) -> Path:
    path.write_text(
        "@prefix ex: <http://example.org/> .\n"
        "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
        + body,
        encoding="utf-8",
    )
    return path


def write_source(path: Path) -> Path:
    path.write_text("id,value\n1,alpha\n2,beta\n", encoding="utf-8")
    return path


def write_mapping(path: Path, rows: list[dict[str, str]]) -> Path:
    frame = pd.DataFrame(rows, columns=MAPPING_COLUMNS).fillna("")
    frame.to_csv(path, index=False)
    return path


def result_statuses(report: pd.DataFrame, criterion: str) -> list[str]:
    return report.loc[report["Criterion ID"] == criterion, "Status"].tolist()


def test_domain_range_and_property_kind_statuses(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:Mammal a owl:Class .
ex:Dog a owl:Class ; rdfs:subClassOf ex:Mammal .
ex:Plant a owl:Class ; owl:disjointWith ex:Mammal .
ex:Oak a owl:Class ; rdfs:subClassOf ex:Plant .
ex:livesWith a owl:ObjectProperty ; rdfs:domain ex:Mammal ; rdfs:range ex:Plant .
""",
    )
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(
        tmp_path / "mapping.csv",
        [
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:livesWith",
                "Entity Class": "ex:Dog",
                "Related Entity Class": "ex:Oak",
                "Subject Generation": "ex:dog/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:livesWith",
                "Entity Class": "ex:Plant",
                "Related Entity Class": "ex:Dog",
                "Subject Generation": "ex:plant/{id}",
            },
        ],
    )

    closure = build_ontology_closure([ontology])
    report = mapping_consistency_report(mapping, source, closure)

    assert result_statuses(report, "CS-domain") == ["compatible", "incompatible"]
    assert result_statuses(report, "CS-range") == ["compatible", "incompatible"]
    assert result_statuses(report, "CS-pkind") == ["compatible", "compatible"]


def test_missing_axioms_are_unknown_not_incompatible(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:Thing a owl:Class .
ex:plain a rdf:Property .
""",
    )
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(
        tmp_path / "mapping.csv",
        [
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:plain",
                "Entity Class": "ex:Thing",
                "Subject Generation": "ex:thing/{id}",
                "Datatype": "xsd:string",
            }
        ],
    )

    closure = build_ontology_closure([ontology])
    report = mapping_consistency_report(mapping, source, closure)

    assert result_statuses(report, "CS-domain") == ["unknown"]
    assert result_statuses(report, "CS-dtype") == ["unknown"]
    assert result_statuses(report, "CS-pkind") == ["unknown"]


def test_datatype_property_kind_and_language_compatibility(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:Person a owl:Class .
ex:age a owl:DatatypeProperty ; rdfs:range xsd:integer .
ex:name a owl:DatatypeProperty ; rdfs:range xsd:string .
ex:friend a owl:ObjectProperty ; rdfs:range ex:Person .
""",
    )
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(
        tmp_path / "mapping.csv",
        [
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:age",
                "Entity Class": "ex:Person",
                "Subject Generation": "ex:person/{id}",
                "Datatype": "xsd:int",
            },
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:name",
                "Entity Class": "ex:Person",
                "Subject Generation": "ex:person/{id}",
                "Datatype": "xsd:string",
                "Language Annotations": "en",
            },
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:age",
                "Entity Class": "ex:Person",
                "Subject Generation": "ex:person/{id}",
                "Datatype": "xsd:int",
                "Language Annotations": "en",
            },
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:friend",
                "Entity Class": "ex:Person",
                "Subject Generation": "ex:person/{id}",
                "Datatype": "xsd:string",
            },
        ],
    )

    closure = build_ontology_closure([ontology])
    report = mapping_consistency_report(mapping, source, closure)

    assert result_statuses(report, "CS-dtype") == [
        "compatible",
        "compatible",
        "compatible",
        "unknown",
    ]
    assert result_statuses(report, "CS-pkind") == [
        "compatible",
        "compatible",
        "compatible",
        "incompatible",
    ]
    assert result_statuses(report, "CS-lang") == ["compatible", "incompatible"]


def test_disjoint_subject_type_assignments_use_subject_identity(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:Mammal a owl:Class ; owl:disjointWith ex:Plant .
ex:Dog a owl:Class ; rdfs:subClassOf ex:Mammal .
ex:Plant a owl:Class .
ex:Agent a owl:Class .
ex:Person a owl:Class .
""",
    )
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(
        tmp_path / "mapping.csv",
        [
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Dog",
                "Subject Generation": "ex:a/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Plant",
                "Subject Generation": "ex:a/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Dog",
                "Subject Generation": "ex:b/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Mammal",
                "Subject Generation": "ex:b/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Agent",
                "Subject Generation": "ex:c/{id}",
            },
            {
                "Data Reference": "data.csv value",
                "Entity Class": "ex:Person",
                "Subject Generation": "ex:c/{id}",
            },
        ],
    )

    closure = build_ontology_closure([ontology])
    report = mapping_consistency_report(mapping, source, closure)

    assert result_statuses(report, "CS-disjoint") == [
        "incompatible",
        "incompatible",
        "compatible",
        "compatible",
        "unknown",
        "unknown",
    ]


def test_cs1_summary_reports_status_rates_and_macro_average(tmp_path: Path) -> None:
    ontology = write_ttl(
        tmp_path / "ontology.ttl",
        """
ex:A a owl:Class .
ex:B a owl:Class ; owl:disjointWith ex:A .
ex:p a owl:ObjectProperty ; rdfs:domain ex:A ; rdfs:range ex:B .
""",
    )
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(
        tmp_path / "mapping.csv",
        [
            {
                "Data Reference": "data.csv value",
                "Ontology Property": "ex:p",
                "Entity Class": "ex:A",
                "Related Entity Class": "ex:B",
                "Subject Generation": "ex:a/{id}",
            }
        ],
    )

    closure = build_ontology_closure([ontology])
    report = mapping_consistency_report(mapping, source, closure)
    summary = summarize_cs1(report)

    assert summary["criteria"]["CS-domain"]["rates"]["compatible"] == 1.0
    assert summary["criteria"]["CS-range"]["rates"]["compatible"] == 1.0
    assert summary["criteria"]["CS-pkind"]["rates"]["compatible"] == 1.0
    assert summary["totals"]["incompatible"] == 0
    assert summary["macro"]["compatible"] == 1.0


def test_single_class_with_disjoint_ancestors(tmp_path):
    ontology = write_ttl(tmp_path / "o.ttl", """
ex:A a owl:Class ; owl:disjointWith ex:B .
ex:B a owl:Class .
ex:Bad a owl:Class ; rdfs:subClassOf ex:A, ex:B .
ex:Child a owl:Class ; rdfs:subClassOf ex:Bad .
""")
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(tmp_path / "m.csv", [
        {"Entity Class": c, "Subject Generation": f"ex:s{i}/{{id}}"}
        for i, c in enumerate(["ex:Child", "ex:A", "ex:Missing"])
    ])
    report = mapping_consistency_report(mapping, source, build_ontology_closure([ontology]))
    assert result_statuses(report, "CS-disjoint") == ["incompatible", "compatible", "unknown"]
    assert "disjoint ancestors" in report.iloc[0]["Detail"]


def test_entity_object_with_inherited_literal_range_even_without_related_class(tmp_path):
    ontology = write_ttl(tmp_path / "o.ttl", """
ex:A a owl:Class .
ex:identifier a rdf:Property ; rdfs:range rdfs:Literal .
ex:child rdfs:subPropertyOf ex:identifier .
ex:typed a rdf:Property ; rdfs:range xsd:string .
ex:plain a rdf:Property .
""")
    source = write_source(tmp_path / "data.csv")
    mapping = write_mapping(tmp_path / "m.csv", [
        {"Ontology Property": "ex:child", "Related Entity Class": "ex:A"},
        {"Ontology Property": "ex:typed", "Join": "id=id"},
        {"Ontology Property": "ex:plain", "Related Entity Class": "ex:A"},
    ])
    report = mapping_consistency_report(mapping, source, build_ontology_closure([ontology]))
    assert result_statuses(report, "CS-range") == ["incompatible", "incompatible", "unknown"]
