from rdflib import Graph, Namespace, Literal
from rdflib.namespace import RDF, RDFS, OWL

from kgc_eval.blinkg_adapter.ontology_closure import build_ontology_closure
from kgc_eval.materialized.consistency import assertion_consistency_report, summarize_assertions


def test_actual_types_ranges_and_unique_affected_assertions(tmp_path):
    ex = Namespace("http://example.org/")
    ontology = Graph()
    for cls in (ex.A, ex.B, ex.Bad):
        ontology.add((cls, RDF.type, OWL.Class))
    ontology.add((ex.A, OWL.disjointWith, ex.B))
    ontology.add((ex.Bad, RDFS.subClassOf, ex.A))
    ontology.add((ex.Bad, RDFS.subClassOf, ex.B))
    ontology.add((ex.p, RDF.type, OWL.DatatypeProperty))
    ontology.add((ex.p, RDFS.range, RDFS.Literal))
    o = tmp_path / "o.ttl"
    ontology.serialize(o, format="turtle")
    graph = Graph()
    graph.add((ex.x, RDF.type, ex.Bad))
    graph.add((ex.x, ex.p, ex.y))  # one assertion, two violations
    graph.add((ex.z, ex.unknown, Literal("value")))
    g = tmp_path / "g.ttl"
    graph.serialize(g, format="turtle")
    report = assertion_consistency_report(g, build_ontology_closure([o]))
    summary = summarize_assertions(report)
    assert summary["Ninc_total"] == 3
    assert summary["Naffected"] == 2
    assert summary["Nassertions_checked"] == 3
    assert summary["totals"]["unknown"] > 0


def test_domain_inference_exposes_disjoint_type_without_explicit_second_type(tmp_path):
    o = tmp_path / "o.ttl"
    o.write_text("""
@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:A a owl:Class ; owl:disjointWith ex:B . ex:B a owl:Class .
ex:p a owl:ObjectProperty ; rdfs:domain ex:A .
""", encoding="utf-8")
    g = tmp_path / "g.ttl"
    g.write_text("@prefix ex: <http://example.org/> . ex:x a ex:B ; ex:p ex:y .", encoding="utf-8")
    report = assertion_consistency_report(g, build_ontology_closure([o]))
    assert report.loc[report["Criterion ID"] == "CS-disjoint", "Status"].tolist() == ["incompatible"]
    assert report.loc[report["Criterion ID"] == "CS-domain", "Status"].tolist() == ["incompatible"]
