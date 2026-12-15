"""Generic mapping-only enum inverse regression tests."""
import csv
import json
from decimal import Decimal

import pytest
import yaml
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval import cq_provenance as prov
from kgc_eval import cq_shared as shared


NS = "https://example.org/enums/"


def fixture(tmp_path, codes, observed, source_code="001"):
    q = {
        "id": "T01",
        "source": {
            "tables": {"r": {"file": "records.csv", "columns": ["key", "code"]}},
            "joins": [],
            "entity_roles": {"record": {"source": "r", "identity_columns": ["key"]}},
            "value_bindings": {"code": {"source": "r", "column": "code"}},
        },
        "parameters": {}, "conditions": [],
        "answer": {"kind": "rows", "select": ["record", "code"], "distinct": True},
    }
    source = tmp_path / "records.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerows([["key", "code"], ["r1", source_code]])
    mapping = tmp_path / "mapping.csv"
    cols = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
            "Subject Generation", "Join", "Datatype", "Language Annotations",
            "Function Name", "Function Output", "Object Term Type"]
    common = {"Entity Class": NS + "Record", "Subject Generation": NS + "record/{key}"}
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        writer.writerow({**common, "Data Reference": "records.csv key",
                         "Ontology Property": NS + "key", "Datatype": str(XSD.string)})
        writer.writerow({**common, "Data Reference": "records.csv code",
                         "Ontology Property": NS + "code", "Function Name": "kgc:enumIRI",
                         "Function Output": json.dumps(codes), "Object Term Type": "rr:IRI"})
    prefixes = tmp_path / "prefixes.ttl"
    prefixes.write_text("@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n", encoding="utf-8")
    annotations = tmp_path / "annotations.yaml"
    annotations.write_text(yaml.safe_dump({"questions": [q]}), encoding="utf-8")
    g = Graph()
    subject = URIRef(NS + "record/r1")
    g.add((subject, RDF.type, URIRef(NS + "Record")))
    g.add((subject, URIRef(NS + "key"), Literal("r1", datatype=XSD.string)))
    if observed is not None:
        g.add((subject, URIRef(NS + "code"), observed))
    graph = tmp_path / "graph.ttl"
    g.serialize(destination=graph, format="turtle")
    return q, annotations, mapping, prefixes, graph


@pytest.mark.parametrize("backend", ["indexed", "sparql"])
@pytest.mark.parametrize("observed,status", [
    (URIRef(NS + "A"), "exact_match"),
    (URIRef(NS + "B"), "mismatch"),
    (URIRef(NS + "unknown"), "mismatch"),
    (None, "mismatch"),
    (Literal(NS + "A"), "unsupported"),
])
def test_generic_enum_inverse_observed_terms(tmp_path, backend, observed, status):
    q, annotations, mapping, prefixes, graph = fixture(
        tmp_path, {"001": NS + "A", "002": NS + "B"}, observed)
    out = tmp_path / "out"
    result = prov.run(annotations, "T01", mapping, tmp_path, graph, prefixes,
                      out, execution_backend=backend)
    assert result["status"] == status, result
    if status != "unsupported":
        plan = json.loads((out / "02_provenance_graph.json").read_text())
        assert plan["values"]["code"]["enum_inverse"] == {NS + "A": "001", NS + "B": "002"}
        answers = json.loads((out / "04_candidate_answers.json").read_text())
        if observed == URIRef(NS + "A"):
            assert answers[0]["source_lexical_values"]["code"] == "001"
            assert answers[0]["rdf_bindings"]["code"] == NS + "A"
        elif observed == URIRef(NS + "B"):
            assert answers[0]["source_lexical_values"]["code"] == "002"
        elif observed == URIRef(NS + "unknown"):
            assert answers[0]["normalized_row"][1] == ["__unmapped_candidate_code_iri__", NS + "unknown"]
            assert "source_lexical_values" not in answers[0]
        else:
            assert answers == []


@pytest.mark.parametrize("codes", [
    {"001": NS + "A", "002": NS + "A"}, {"001": "not-an-iri"}, {},
])
def test_invalid_enum_inverse_rejected(tmp_path, codes):
    q, _, mapping, prefixes, _ = fixture(tmp_path, codes, URIRef(NS + "A"))
    with pytest.raises(prov.MatchingFailure, match="Output value code"):
        prov.resolve(q, shared.mapping_rows(mapping), shared.rdf_prefixes(prefixes), {}, {})


def test_code_spelling_retained_independently_of_numeric_legacy_normalization():
    evidence = {}
    assert shared._decode_enum_value("code", URIRef(NS + "A"),
           {"code": {NS + "A": "001"}}, evidence) == Decimal(1)
    assert evidence == {"code": "001"}
