"""Source manifest contract: portable operations and strict provisional repairs."""
import csv
import json
from pathlib import Path

import pytest

from kgc_eval.blinkg_adapter.source_manifest import prepare_sources
from kgc_eval.blinkg_adapter.validation import MappingValidationError

ROOT = Path(__file__).resolve().parents[1] / "datasets/gtfs_compact"


def test_compact_manifest_reproduces_reviewed_source_preparation(tmp_path):
    report = prepare_sources(ROOT / "source_preparation.json", ROOT, tmp_path)
    rows = {op["declaration"]["output"]: op["rows"] for op in report["operations"]}
    assert rows == {
        "shapes.csv": 74, "stop_times.csv": 407,
        "shape_index.csv": 15, "services.csv": 5,
        "stops_stop.csv": 272, "stops_station.csv": 46,
        "stops_entrance.csv": 4,
    }
    operations = report["operations"]
    inferred = [o for o in operations if o["declaration"]["output"] == "stop_times.csv"][0]
    assert len(inferred["imputations"]) == 18
    assert all(x["derived_integer_sequence"] == "0" for x in inferred["imputations"])
    with (tmp_path / "sources" / "stop_times.csv").open(newline="", encoding="utf-8") as f:
        entries = list(csv.DictReader(f))
    assert sum(x["iri_stop_sequence"] == "0.0" for x in entries) == 18
    assert all("sha256" in x for x in report["operations"])
    assert report["manifest_sha256"]
    assert not any((ROOT / "sources").exists() for _ in [0])


@pytest.mark.parametrize("mutate", [
    lambda data: data["operations"][0].update(
        output="../InputData/shapes.csv"),
    lambda data: data["operations"][0].update(operation="arbitrary_python"),
    lambda data: data["operations"][1]["missing_policy"].update(fill="1.0"),
])
def test_manifest_rejects_unapproved_or_unsafe_operations(tmp_path,mutate):
    data = json.loads((ROOT / "source_preparation.json").read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "test.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MappingValidationError):
        prepare_sources(path, ROOT, tmp_path / "output")


def test_original_inputs_are_never_overwritten(tmp_path):
    originals = {
        path: path.read_bytes() for path in [
            ROOT / "InputData" / "shapes.csv",
            ROOT / "InputData" / "stop_times.csv",
            ROOT / "InputData" / "calendar.csv",
        ]
    }
    prepare_sources(ROOT / "source_preparation.json", ROOT, tmp_path)
    assert all(path.read_bytes() == contents for path,contents in originals.items())


def test_compact_reference_compiles_without_repair_adapter(tmp_path):
    from rdflib import Graph, RDF, URIRef
    from kgc_eval.blinkg_adapter.reference_compile import compile_reference
    reference = Path(__file__).resolve().parents[1] / (
        "datasets/gtfs_compact/reference_mapping.csv")
    result = compile_reference(ROOT, reference, tmp_path)
    assert result["status"] == "compiled_without_gtfs_adapter"
    assert result["triples_maps"] == 14
    graph = Graph().parse(result["rml_path"], format="turtle")
    rr = "http://www.w3.org/ns/r2rml#"
    assert len(set(graph.subjects(RDF.type, URIRef(rr+"TriplesMap")))) == 14
    assert len(list(graph.triples((None,URIRef(rr+"parentTriplesMap"),None)))) == 11
    assert not any("lookup_" in str(s) for s in graph.subjects(RDF.type,URIRef(rr+"TriplesMap")))
    assert len(list(graph.triples((None,URIRef("http://w3id.org/rml/function"),
                                   URIRef("http://users.ugent.be/~bjdmeest/function/grel.ttl#toUpperCase"))))) == 5
