"""Gold-independent lexical SV1 checks and denominator invariance."""
import pandas as pd
from rdflib import Graph, Namespace
from rdflib.namespace import RDF, RDFS, OWL

from kgc_eval.blinkg_adapter.mapping_validation import summarize_sv1
from kgc_eval.blinkg_adapter.ontology_validation import OntologyIndex
from kgc_eval.evaluation.sv1_similarity import similarity_sv1_report

EX = Namespace("https://example.org/ontology/")


def test_relaxed_checks_preserve_denominator_and_raw_report(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("route_id,route_name\n1,foo\n", encoding="utf-8")
    ontology = Graph()
    ontology.add((EX.Agency, RDF.type, OWL.Class))
    ontology.add((EX.Route, RDF.type, OWL.Class))
    ontology.add((EX.route, RDF.type, OWL.ObjectProperty))
    index = OntologyIndex((), {str(EX.Agency): {"fixture"}, str(EX.Route): {"fixture"}},
                          {str(EX.route): {"fixture"}})
    values = [
        ("SV-class", "Agency", "fail"),
        ("SV-class", "Route", "fail"),
        ("SV-class", str(EX.Route), "pass"),
        ("SV-class", "ex:Agenc", "fail"),
        ("SV-class", str(EX.route), "fail"),
        ("SV-prop", "route", "fail"),
        ("SV-src", "data.csv route_i", "fail"),
        ("SV-src", "unknown.csv route_id", "fail"),
        ("SV-iri", "http://example.org/{route_i}", "fail"),
        ("SV-lang", "en_", "fail"),
        ("SV-join", "data.csv route_i = data.csv route_id", "fail"),
        ("SV-dtype", "xsd:intege", "fail"),
        ("SV-func", "unknown", "fail"),
    ]
    raw = pd.DataFrame([{"Mapping Row": i+2, "Criterion ID": k, "Criterion": k,
                         "Value": v, "Status": s, "Detail": ""}
                        for i, (k,v,s) in enumerate(values)])
    before = raw.copy(deep=True)
    relaxed = similarity_sv1_report(raw, [source], index, ontology)
    pd.testing.assert_frame_equal(raw, before)
    assert list(relaxed["Status"]) == [
        "pass","pass","pass","fail","fail","pass","pass","fail",
        "fail","fail","fail","fail","fail"]
    assert relaxed.iloc[6]["Similarity Match"] == "route_id"
    assert relaxed.iloc[1]["Similarity Match"] == str(EX.Route)
    assert summarize_sv1(raw)["micro"]["passed"] == 1
    assert summarize_sv1(relaxed)["micro"]["passed"] == 5
    assert summarize_sv1(raw)["micro"]["applicable"] == summarize_sv1(relaxed)["micro"]["applicable"] == 13


def test_ambiguous_labels_fail(tmp_path):
    ontology = Graph()
    other = EX.Other
    ontology.add((EX.Route, RDFS.label, __import__("rdflib").Literal("Route")))
    ontology.add((other, RDFS.label, __import__("rdflib").Literal("Route")))
    index = OntologyIndex((), {str(EX.Route): {"fixture"}, str(other): {"fixture"}}, {})
    raw = pd.DataFrame([{"Criterion ID": "SV-class", "Value": "Route", "Status": "fail"}])
    result = similarity_sv1_report(raw, [], index, ontology)
    assert result.iloc[0]["Status"] == "fail"
    assert result.iloc[0]["Similarity Decision"] == "ambiguous best match"
