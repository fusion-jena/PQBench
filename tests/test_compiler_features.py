from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph

from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.validation import MappingValidationError
from kgc_eval.rml_compiler.render_rml import render_rml


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def make_source(tmp_path: Path) -> Path:
    return write_file(
        tmp_path / "data.csv",
        "observation_id,plant_id,species,height_cm\n"
        "obs1,p1,Fagus sylvatica,31.2\n"
        "obs2,p2,Quercus robur,44.0\n",
    )


def compile_ir(tmp_path: Path, mapping_body: str) -> dict:
    source = make_source(tmp_path)
    mapping = write_file(tmp_path / "mapping.csv", HEADER + mapping_body)
    return blinkg_table_to_triplesmap_ir(mapping, source)


def test_simple_literal_mapping_compiles(tmp_path: Path) -> None:
    ir = compile_ir(
        tmp_path,
        "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,,,\n",
    )

    tm = ir["triples_maps"][0]
    pom = next(
        pom
        for pom in tm["predicate_object_maps"]
        if pom["predicate_constant"] == "http://example.org/ontology/speciesName"
    )

    assert pom["object_map"] == {
        "term_type": "literal",
        "reference": "species",
    }


def test_datatype_literal_mapping_compiles(tmp_path: Path) -> None:
    ir = compile_ir(
        tmp_path,
        "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n",
    )

    tm = ir["triples_maps"][0]
    pom = next(
        pom
        for pom in tm["predicate_object_maps"]
        if pom["predicate_constant"] == "http://example.org/ontology/heightCm"
    )

    assert pom["object_map"]["term_type"] == "literal"
    assert pom["object_map"]["reference"] == "height_cm"
    assert pom["object_map"]["datatype"] == "http://www.w3.org/2001/XMLSchema#decimal"


def test_language_literal_mapping_compiles(tmp_path: Path) -> None:
    ir = compile_ir(
        tmp_path,
        "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,,en,,\n",
    )

    tm = ir["triples_maps"][0]
    pom = next(
        pom
        for pom in tm["predicate_object_maps"]
        if pom["predicate_constant"] == "http://example.org/ontology/speciesName"
    )

    assert pom["object_map"]["term_type"] == "literal"
    assert pom["object_map"]["reference"] == "species"
    assert pom["object_map"]["language"] == "en"


def test_object_property_join_compiles(tmp_path: Path) -> None:
    ir = compile_ir(
        tmp_path,
        "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,,en,,\n"
        "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Observation,,"
        "http://example.org/resource/observation/{observation_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n"
        "plant_id,http://example.org/ontology/observedPlant,http://example.org/ontology/Observation,"
        "http://example.org/ontology/Plant,http://example.org/resource/observation/{observation_id},"
        "plant_id=plant_id,,,,\n",
    )

    observation_tm = next(
        tm
        for tm in ir["triples_maps"]
        if tm["subject_map"]["template"] == "http://example.org/resource/observation/{observation_id}"
    )

    observed_plant_pom = next(
        pom
        for pom in observation_tm["predicate_object_maps"]
        if pom["predicate_constant"] == "http://example.org/ontology/observedPlant"
    )

    object_map = observed_plant_pom["object_map"]

    assert object_map["term_type"] == "iri"
    assert object_map["parent_triples_map"].startswith("TM_")
    assert object_map["join_conditions"] == [{"child": "plant_id", "parent": "plant_id"}]


def test_missing_source_column_fails(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "missing_species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n",
    )

    with pytest.raises(MappingValidationError, match="missing_species"):
        blinkg_table_to_triplesmap_ir(mapping, source)


def test_missing_subject_template_variable_fails(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{missing_plant_id},,,en,,\n",
    )

    with pytest.raises(MappingValidationError, match="missing_plant_id"):
        blinkg_table_to_triplesmap_ir(mapping, source)


def test_generated_rml_is_valid_turtle(tmp_path: Path) -> None:
    ir = compile_ir(
        tmp_path,
        "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,,en,,\n"
        "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Plant,,"
        "http://example.org/resource/plant/{plant_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n",
    )

    rendered = render_rml(ir)

    graph = Graph()
    graph.parse(data=rendered, format="turtle")

    assert len(graph) > 0