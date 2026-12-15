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


def test_valid_source_references_compile(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "plant_id,species,height_cm\n"
        "p1,Fagus sylvatica,31.2\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n"
        + "height_cm,http://example.org/ontology/heightCm,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,http://www.w3.org/2001/XMLSchema#decimal,,,\n",
    )

    ir = blinkg_table_to_triplesmap_ir(mapping, source)

    assert "triples_maps" in ir
    assert len(ir["triples_maps"]) == 1


def test_missing_data_reference_fails(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "plant_id,species,height_cm\n"
        "p1,Fagus sylvatica,31.2\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "missing_species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{plant_id},,,en,,\n",
    )

    with pytest.raises(MappingValidationError, match="missing_species"):
        blinkg_table_to_triplesmap_ir(mapping, source)


def test_missing_subject_template_variable_fails(tmp_path: Path) -> None:
    source = write_file(
        tmp_path / "data.csv",
        "plant_id,species,height_cm\n"
        "p1,Fagus sylvatica,31.2\n",
    )

    mapping = write_file(
        tmp_path / "mapping.csv",
        HEADER
        + "species,http://example.org/ontology/speciesName,http://example.org/ontology/Plant,,"
        + "http://example.org/resource/plant/{missing_plant_id},,,en,,\n",
    )

    with pytest.raises(MappingValidationError, match="missing_plant_id"):
        blinkg_table_to_triplesmap_ir(mapping, source)