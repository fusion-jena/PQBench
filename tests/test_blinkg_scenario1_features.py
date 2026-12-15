"""Controlled regression tests for functionality exposed by BLINKG Scenario 1."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from kgc_eval.blinkg_adapter.source_preprocessing import prepare_source_expressions
from kgc_eval.blinkg_adapter.validation import (
    MappingValidationError,
    parse_source_join_conditions,
)
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir

HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def test_and_join_parses_two_conditions() -> None:
    parsed = parse_source_join_conditions(
        "a.csv first = b.csv first and a.csv last = b.csv last"
    )
    assert parsed == [
        {"child_source": "a.csv", "child": "first", "parent_source": "b.csv", "parent": "first"},
        {"child_source": "a.csv", "child": "last", "parent_source": "b.csv", "parent": "last"},
    ]


def test_concat_requires_explicit_workspace(tmp_path: Path) -> None:
    source = tmp_path / "names.csv"
    source.write_text("first,last\nSue,Jones\n", encoding="utf-8")
    mapping = pd.DataFrame([{"Data Reference": "concat(names.csv first, names.csv last)"}])
    with pytest.raises(MappingValidationError, match="working_dir"):
        prepare_source_expressions(mapping, [source], working_dir=None)


def test_concat_keeps_original_file_and_records_provenance(tmp_path: Path) -> None:
    source = tmp_path / "names.csv"
    content = "first,last\nSue,Jones\nBob,Smith\n"
    source.write_text(content, encoding="utf-8")
    mapping = pd.DataFrame([{"Data Reference": "concat(names.csv first, names.csv last)"}])
    normalized, paths, provenance = prepare_source_expressions(
        mapping, [source], working_dir=tmp_path / "generated"
    )
    assert source.read_text(encoding="utf-8") == content
    field = normalized.iloc[0]["Data Reference"].split(" ", 1)[1]
    assert field.startswith("__kgc_concat_")
    table = pd.read_csv(paths[0])
    assert table[field].tolist() == ["Sue Jones", "Bob Smith"]
    assert provenance[0]["input_columns"] == ["first", "last"]


def test_langstring_with_language_compiles_without_dual_annotation(tmp_path: Path) -> None:
    source = tmp_path / "city.csv"
    source.write_text("id,name\n1,London\n", encoding="utf-8")
    mapping = tmp_path / "gold.csv"
    mapping.write_text(
        HEADER + "city.csv name,ex:cityname,ex:City,,"
        "http://example.org/city/{id},,xsd:langString,en,,\n",
        encoding="utf-8",
    )
    compiled = blinkg_table_to_triplesmap_ir(mapping, [source])
    pom = next(
        obj for obj in compiled["triples_maps"][0]["predicate_object_maps"]
        if obj["predicate_constant"] == "http://example.org/cityname"
    )
    assert pom["object_map"]["language"] == "en"
    assert "datatype" not in pom["object_map"]


def test_composite_join_compiles(tmp_path: Path) -> None:
    a = tmp_path / "a.csv"
    b = tmp_path / "b.csv"
    a.write_text("key1,key2,name\n1,2,Sue\n")
    b.write_text("key1,key2,label\n1,2,London\n")
    mapping = tmp_path / "gold.csv"
    mapping.write_text(
        HEADER
        + "a.csv name,ex:name,ex:Person,,http://example.org/p/{key1}_{key2},,,,,\n"
        + "b.csv label,ex:label,ex:City,,http://example.org/c/{key1}_{key2},,,,,\n"
        + ",ex:lives,ex:Person,ex:City,http://example.org/p/{key1}_{key2},"
        + "a.csv key1 = b.csv key1 and a.csv key2 = b.csv key2,,,,\n"
    )
    compiled = blinkg_table_to_triplesmap_ir(mapping, [a, b])
    poms = [pom for tm in compiled["triples_maps"] for pom in tm["predicate_object_maps"]]
    lives = next(pom for pom in poms if pom["predicate_constant"] == "http://example.org/lives")
    assert lives["object_map"]["join_conditions"] == [
        {"child": "key1", "parent": "key1"},
        {"child": "key2", "parent": "key2"},
    ]
