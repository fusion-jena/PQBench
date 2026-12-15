from __future__ import annotations

from pathlib import Path

from kgc_eval.blinkg_adapter.ontology_validation import (
    discover_dataset_ontologies,
    load_ontology_index,
    mapping_ontology_existence_report,
)


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_ontology_existence_accepts_declared_and_builtin_terms(tmp_path: Path) -> None:
    ontology = write_file(
        tmp_path / "ontology.ttl",
        "@prefix ex: <http://example.org/> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "ex:Child a owl:Class .\n"
        "ex:Parent a rdfs:Class .\n"
        "ex:parent a owl:ObjectProperty .\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "data.csv label,rdfs:label,ex:Child,,ex:item/{id},,xsd:string,,,\n"
        + "data.csv parent_id,ex:parent,ex:Child,ex:Parent,ex:item/{id},,,,,\n",
    )

    index = load_ontology_index([ontology])
    report = mapping_ontology_existence_report(mapping, index)

    assert set(report["Status"]) == {"pass"}
    assert len(report.loc[report["Criterion ID"] == "SV-prop"]) == 2
    assert len(report.loc[report["Criterion ID"] == "SV-class"]) == 3

    builtin_label = report.loc[report["Value"] == "rdfs:label"].iloc[0]
    assert "RDF/RDFS/OWL built-in" in builtin_label["Detail"]


def test_ontology_existence_records_unknown_terms_without_aborting(tmp_path: Path) -> None:
    ontology = write_file(
        tmp_path / "ontology.ttl",
        "@prefix ex: <http://example.org/> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "ex:KnownClass a owl:Class .\n"
        "ex:knownProperty a owl:DatatypeProperty .\n",
    )
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "data.csv value,ex:missingProperty,ex:MissingClass,,ex:item/{id},,,,,\n",
    )

    index = load_ontology_index([ontology])
    report = mapping_ontology_existence_report(mapping, index)

    failures = report.loc[report["Status"] == "fail"]
    assert set(failures["Criterion ID"]) == {"SV-class", "SV-prop"}
    assert len(failures) == 2
    assert all("not declared" in detail for detail in failures["Detail"])


def test_schema_axioms_index_classes_and_properties_without_explicit_type(tmp_path: Path) -> None:
    ontology = write_file(
        tmp_path / "ontology.ttl",
        "@prefix ex: <http://example.org/> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "ex:Child rdfs:subClassOf ex:Parent .\n"
        "ex:childProperty rdfs:subPropertyOf ex:parentProperty .\n",
    )

    index = load_ontology_index([ontology])

    assert "http://example.org/Child" in index.classes
    assert "http://example.org/Parent" in index.classes
    assert "http://example.org/childProperty" in index.properties
    assert "http://example.org/parentProperty" in index.properties


def test_dataset_ontology_discovery_uses_ontologies_folder(tmp_path: Path) -> None:
    dataset = tmp_path / "Dataset"
    input_data = dataset / "InputData"
    ontology_dir = dataset / "Ontologies"
    input_data.mkdir(parents=True)
    ontology_dir.mkdir()

    first = write_file(ontology_dir / "a.ttl", "@prefix ex: <http://example.org/> .\n")
    second = write_file(ontology_dir / "b.owl", "<?xml version=\"1.0\"?><rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\"/>")
    write_file(ontology_dir / "README.md", "not an ontology\n")
    write_file(ontology_dir / "ontology_snapshot.json", "{}\n")

    discovered = discover_dataset_ontologies(input_data)

    assert discovered == sorted([first, second])
