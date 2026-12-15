"""Registered source-only denominators, independent of graph/mapping."""
from pathlib import Path
import pytest
from kgc_eval.benchmark_contracts import load_manifest, DatasetManifest
from kgc_eval.evaluation.source_identity import IdentitySpec, inventory, records
from kgc_eval.evaluation.source_references import ReferenceRequirements
from kgc_eval.evaluation.combined_completeness import RelationshipPolicy
from kgc_eval.evaluation.anchored_completeness import source_units

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize("manifest,occ,distinct,collapsed",[
    ("gtfs_madrid_compact.yaml",7095,7095,{}),
    ("epo_ppds_curated.yaml",957,941,{("awards.csv","contract_id"):10,
                                  ("lot_cpvs.csv","lot_fk"):6}),
])
def test_registered_source_unit_inventory(manifest,occ,distinct,collapsed):
    ds=load_manifest(ROOT/"benchmark_datasets"/manifest,DatasetManifest)
    spec=load_manifest(ROOT/ds.evaluation.identity_spec,IdentitySpec)
    req=load_manifest(ROOT/ds.evaluation.source_reference_spec,ReferenceRequirements)
    policy=load_manifest(ROOT/ds.evaluation.relationship_policy,RelationshipPolicy)
    paths=[ROOT/p for p in ds.sources]
    raw={p.name:records(p) for p in paths}
    units,_,invalid=source_units(spec,req,policy,raw,inventory(spec,paths[0].parent))
    assert not invalid
    assert len(units)==distinct
    assert sum(map(len,units.values()))==occ
    actual={}
    for unit,occurrences in units.items():
        excess=len(occurrences)-1
        if excess:
            actual[unit[:2]]=actual.get(unit[:2],0)+excess
    assert actual==collapsed
