from __future__ import annotations

from pathlib import Path

import pytest

from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.validation import MappingValidationError


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_join_compiles_to_parent_triples_map(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "observation_id,plant_id,species,height_cm\n"
        "obs1,p1,Fagus sylvatica,31.2\n"
        "obs2,p2,Quercus robur,44.0\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n"
        + "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Observation,,"
        + "http://example.org/resource/observation/{observation_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n"
        + "plant_id,http://example.org/ontology/observedPlant,http://example.org/ontology/Observation,"
        + "http://example.org/ontology/Plant,http://example.org/resource/observation/{observation_id},plant_id=plant_id,,,,\n",
    )

    ir = blinkg_table_to_triplesmap_ir(mapping, source)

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


def test_join_without_related_entity_class_fails(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "observation_id,plant_id,species,height_cm\n"
        "obs1,p1,Fagus sylvatica,31.2\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "plant_id,http://example.org/ontology/observedPlant,http://example.org/ontology/Observation,,"
        + "http://example.org/resource/observation/{observation_id},plant_id=plant_id,,,,\n",
    )

    with pytest.raises(MappingValidationError, match="Related Entity Class"):
        blinkg_table_to_triplesmap_ir(mapping, source)


def test_join_with_missing_child_column_fails(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "observation_id,plant_id,species,height_cm\n"
        "obs1,p1,Fagus sylvatica,31.2\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "plant_id,http://example.org/ontology/observedPlant,http://example.org/ontology/Observation,"
        + "http://example.org/ontology/Plant,http://example.org/resource/observation/{observation_id},missing_id=plant_id,,,,\n"
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n",
    )

    with pytest.raises(MappingValidationError, match="missing_id"):
        blinkg_table_to_triplesmap_ir(mapping, source)