"""Regression: unqualified joins are valid only for one known source."""
from pathlib import Path

import pandas as pd
import pytest

from kgc_eval.blinkg_adapter.association_joins import lower_multisource_joins
from kgc_eval.blinkg_adapter.validation import MappingValidationError


def test_single_source_legacy_join_is_left_for_regular_compilation(tmp_path: Path):
    source = tmp_path / "observations.csv"
    source.write_text("id,plant_id\n1,p1\n", encoding="utf-8")
    mapping = pd.DataFrame([
        {"Data Reference": "plant_id", "Entity Class": "ex:Observation",
         "Related Entity Class": "ex:Plant", "Join": "plant_id=plant_id"}
    ])
    processed, source_paths, provenance = lower_multisource_joins(
        mapping, [source], working_dir=None
    )
    assert processed.iloc[0]["Join"] == "plant_id=plant_id"
    assert source_paths == [source]
    assert provenance == []


def test_unqualified_join_rejected_for_multiple_sources(tmp_path: Path):
    sources = [tmp_path / "a.csv", tmp_path / "b.csv"]
    for source in sources:
        source.write_text("id,plant_id\n1,p1\n", encoding="utf-8")
    mapping = pd.DataFrame([
        {"Data Reference": "", "Entity Class": "ex:Observation",
         "Related Entity Class": "ex:Plant", "Join": "plant_id=plant_id"}
    ])
    with pytest.raises(MappingValidationError, match="not source-qualified"):
        lower_multisource_joins(mapping, sources, working_dir=tmp_path / "work")
