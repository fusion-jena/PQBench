from __future__ import annotations
import pytest

from pathlib import Path

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD

from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
from kgc_eval.materialization.morph import materialize_rml
from kgc_eval.rml_compiler.render_rml import render_rml, write_text


HEADER = (
    "Data Reference,Ontology Property,Entity Class,Related Entity Class,"
    "Subject Generation,Join,Datatype,Language Annotations,Function Name,Function Output\n"
)


def write_file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.integration
def test_join_mapping_materializes_expected_triples(tmp_path: Path) -> None:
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
        + "http://example.org/ontology/Plant,http://example.org/resource/observation/{observation_id},"
        + "plant_id=plant_id,,,,\n",
    )

    ir = blinkg_table_to_triplesmap_ir(mapping, source)
    rml_path = tmp_path / "mapping.rml.ttl"
    graph_path = tmp_path / "graph.ttl"

    write_text(rml_path, render_rml(ir))
    materialize_rml(rml_path, graph_path)

    graph = Graph()
    graph.parse(graph_path, format="turtle")

    obs1 = URIRef("http://example.org/resource/observation/obs1")
    plant1 = URIRef("http://example.org/resource/plant/p1")

    assert (
        obs1,
        URIRef("http://example.org/ontology/observedPlant"),
        plant1,
    ) in graph

    assert (
        plant1,
        URIRef("http://example.org/ontology/speciesName"),
        Literal("Fagus sylvatica", lang="en"),
    ) in graph

    assert (
        obs1,
        URIRef("http://example.org/ontology/heightCm"),
        Literal("31.2", datatype=XSD.decimal),
    ) in graph