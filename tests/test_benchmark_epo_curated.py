"""Provisional PPDS registration: freeze, isolation, and prompt controls.

No model calls, materialization, reasoning, or tokenizer downloads.
"""
import json
from pathlib import Path

from rdflib import Graph, RDF, URIRef
from rdflib.namespace import SKOS

from kgc_eval.benchmark_contracts import ContextSelection
from kgc_eval.benchmark_resources import load_dataset, prepare_task
from kgc_eval.ppds_identity_review import verify_blob

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "datasets/ppds_curated_v2/reference"
MANIFEST = "benchmark_datasets/epo_ppds_curated.yaml"


def evidence():
    return json.loads((CASE / "privacy_v2/registration_provenance.json").read_text(encoding="utf-8"))


def test_registration_pins_reviewed_resources():
    ds = load_dataset(ROOT, MANIFEST)
    p = evidence()
    assert ds.id == "epo_ppds_curated" and ds.version == "v2"
    assert ds.status == "provisional"
    assert len(ds.sources) == 9
    assert len(ds.ontology_sets["epo"].ontologies) == 14
    assert ds.evaluation.identity_spec == (CASE / "privacy_v2/identity_roles.json").relative_to(ROOT).as_posix()
    assert ds.evaluation.population_policy == (CASE / "privacy_v2/population_component_policy.json").relative_to(ROOT).as_posix()
    from kgc_eval.evaluation.population_components import ComponentPolicy, validate_policy
    from kgc_eval.evaluation.source_identity import IdentitySpec, inventory
    from kgc_eval.benchmark_contracts import load_manifest
    spec = load_manifest(ROOT / ds.evaluation.identity_spec, IdentitySpec)
    policy = load_manifest(ROOT / ds.evaluation.population_policy, ComponentPolicy)
    source_root = (ROOT / ds.sources[0]).parent
    assert len(inventory(spec, source_root)) == 192
    validate_policy(spec, policy, source_root)
    assert set(ds.candidate_paths()) == set(p["candidate_git_blobs"])
    assert not set(ds.candidate_paths()) & set(p["evaluator_git_blobs"])
    for path, digest in {**p["candidate_git_blobs"], **p["evaluator_git_blobs"]}.items():
        verify_blob(ROOT / path, digest)
    assert p["expected"]["identity"]["source_entities"] == 192
    assert p["expected"]["pq"] == {"eligible": 10, "exact": 10, "matched": 228}


def test_candidate_lookup_is_not_reference_instance_graph():
    # The reviewed lookup contains concept resources, not procurement records.
    lookup = Graph().parse(CASE / "code_lists.ttl", format="turtle")
    assert len(lookup) > 0
    assert all((subject, RDF.type, SKOS.Concept) in lookup or
               (subject, RDF.type, SKOS.ConceptScheme) in lookup
               for subject in set(lookup.subjects()))
    for name in ("code_lists.ttl", "ppds_evidence.ttl"):
        graph = Graph().parse(CASE / name, format="turtle")
        assert not any(isinstance(term, URIRef) and
                       str(term).startswith("https://example.org/kgc/ppds/resource/")
                       for triple in graph for term in triple)


def test_target_and_arbitrary_task_isolation(tmp_path):
    ds = load_dataset(ROOT, MANIFEST)
    for scenario in ("target", "arbitrary"):
        for cqs in (False, True):
            out = tmp_path / (scenario + str(cqs))
            task = prepare_task(root=ROOT, manifest=MANIFEST, task_id=scenario + str(cqs),
                scenario=scenario, ontology_set="epo" if scenario == "target" else None,
                context=ContextSelection(competency_questions=cqs), out_dir=out)
            expected = {"task.json", "mapping_format.md"} | {
                "data/" + Path(p).name for p in ds.sources}
            if scenario == "target":
                expected |= {"ontologies/" + Path(p).name for p in ds.ontology_sets["epo"].ontologies}
            if cqs:
                expected.add("questions.json")
                payload = json.loads((out / "questions.json").read_text(encoding="utf-8"))
                assert len(payload["questions"]) == 10
                assert all(set(q) == {"id", "question"} for q in payload["questions"])
            assert {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} == expected
            task.verify_files(out)
            assert all((out / "data" / Path(p).name).read_bytes() == (ROOT / p).read_bytes()
                       for p in ds.sources)
            if scenario == "target":
                for name in ds.ontology_sets["epo"].ontologies:
                    raw = (ROOT / name).read_bytes()
                    if Path(name).name in {"code_lists.ttl", "ppds_evidence.ttl"}:
                        raw = raw.replace(b"\n", b"\r\n")
                    assert (out / "ontologies" / Path(name).name).read_bytes() == raw
