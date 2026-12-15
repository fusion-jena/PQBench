"""Shared fixtures build derived sources outside the release tree."""
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def prepared_gtfs(tmp_path_factory):
    from kgc_eval.blinkg_adapter.source_manifest import prepare_sources

    case = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact"
    work = tmp_path_factory.mktemp("prepared")
    prepare_sources(case / "source_preparation.json", case, work)
    return work / "sources"


@pytest.fixture(scope="session")
def compact_control(tmp_path_factory):
    """Reuse the read-only output of one end-to-end run across metric checks."""
    from kgc_eval.evaluation.candidate_identity import run_control

    folder = tmp_path_factory.mktemp("controls") / "run"
    return folder, run_control(Path(__file__).resolve().parents[1], folder)
