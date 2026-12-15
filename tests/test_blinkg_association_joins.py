"""BLINKG 1F multi-parent association join regression fixtures."""
from pathlib import Path

import pandas as pd
import pytest

from kgc_eval.blinkg_adapter.association_joins import lower_multisource_joins
from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.blinkg_adapter.validation import MappingValidationError

HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def fixtures(tmp_path: Path):
    a = tmp_path / "student.csv"
    b = tmp_path / "sport.csv"
    link = tmp_path / "student_sport.csv"
    a.write_text("ID,Name\n10,Venus\n11,Fernando\n")
    b.write_text("ID,Name\n110,Tennis\n111,Football\n")
    link.write_text("ID_Student,ID_Sport\n10,110\n11,111\n99,110\n10,999\n")
    mapping = tmp_path / "gold.csv"
    mapping.write_text(
        HEADER
        + "student.csv Name,ex:name,ex:Person,,http://example.org/person/{ID},,,,,\n"
        + "sport.csv Name,ex:name,ex:Sport,,http://example.org/sport/{ID},,,,,\n"
        + ",ex:practises,ex:Person,ex:Sport,http://example.org/person/{ID_Student},"
          "student_sport.csv ID_Student = student.csv ID and "
          "student_sport.csv ID_Sport = sport.csv ID,,,,\n"
    )
    return mapping, [a, b, link]


def test_association_semijoin_rewrites_only_target_join(tmp_path: Path):
    mapping, sources = fixtures(tmp_path)
    data = pd.read_csv(mapping).fillna("")
    rows, rewritten_sources, provenance = lower_multisource_joins(
        data, sources, working_dir=tmp_path / "work"
    )
    assert len(provenance) == 1
    assert provenance[0]["target_parent_source"] == "sport.csv"
    assert provenance[0]["enforced_target_existence_conditions"] == [
        {"child_source": "student_sport.csv", "child": "ID_Sport",
         "parent_source": "sport.csv", "parent": "ID"}
    ]
    assert rows.iloc[-1]["Join"] == "student_sport.csv ID_Sport = sport.csv ID"
    output = next(p for p in rewritten_sources if p.name == "student_sport.csv")
    assert pd.read_csv(output)["ID_Student"].tolist() == [10, 11]
    assert pd.read_csv(output)["ID_Sport"].tolist() == [110, 111]
    assert pd.read_csv(tmp_path / "student_sport.csv").shape[0] == 4


def test_compiled_association_uses_target_parent_map(tmp_path: Path):
    mapping, sources = fixtures(tmp_path)
    ir = blinkg_table_to_triplesmap_ir(
        mapping, sources, working_dir=tmp_path / "work"
    )
    poms = [p for tm in ir["triples_maps"] for p in tm["predicate_object_maps"]]
    relation = next(p for p in poms if p["predicate_constant"].endswith("practises"))
    obj = relation["object_map"]
    assert obj["join_conditions"] == [{"child": "ID_Sport", "parent": "ID"}]
    assert "parent_triples_map" in obj
    assert any(p["operation"] == "association_semijoin" for p in ir["source_transformations"])


def test_multi_parent_join_requires_working_dir(tmp_path: Path):
    mapping, sources = fixtures(tmp_path)
    with pytest.raises(MappingValidationError, match="working_dir"):
        lower_multisource_joins(pd.read_csv(mapping).fillna(""), sources, working_dir=None)


def test_rejects_ambiguous_related_class(tmp_path: Path):
    mapping, sources = fixtures(tmp_path)
    df = pd.read_csv(mapping).fillna("")
    df.loc[2, "Related Entity Class"] = "ex:NotMapped"
    with pytest.raises(MappingValidationError, match="cannot uniquely identify"):
        lower_multisource_joins(df, sources, working_dir=tmp_path / "work")
