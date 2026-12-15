"""Regression controls for the bounded M1 parent-pointer repair.

No reference mapping or gold graph is used to establish a repair.
"""
import csv

import pytest
from rdflib import Graph, Namespace, RDF, RDFS, OWL

from kgc_eval.blinkg_adapter.to_triplesmap_ir import blinkg_table_to_triplesmap_ir
HEADER = ['Data Reference', 'Ontology Property', 'Entity Class', 'Related Entity Class', 'Subject Generation', 'Join', 'Datatype', 'Language Annotations', 'Function Name', 'Function Output', 'Object Term Type']
from kgc_eval.rml_compiler.render_rml import render_rml
from kgc_eval.materialization.morph import materialize_rml

EX = Namespace("https://example.org/vocab/")
ID = Namespace("https://example.org/id/")


def fixture(tmp_path, *, parent_data="id,parent,name\nA,,alpha\nB,A,beta\n",
            extra=False, exact=False, disjoint=False, range_mismatch=False,
            template=None):
    locations = tmp_path / "locations.csv"
    locations.write_text(parent_data, encoding="utf-8")
    visits = tmp_path / "visits.csv"
    visits.write_text("visit,location\nV,B\n", encoding="utf-8")
    graph = Graph()
    for cls in (EX.Location, EX.Stop, EX.Station, EX.Visit):
        graph.add((cls, RDF.type, OWL.Class))
    for cls in (EX.Stop, EX.Station):
        graph.add((cls, RDFS.subClassOf, EX.Location))
    for p, r in ((EX.parent, EX.Station), (EX.visits, EX.Stop)):
        graph.add((p, RDF.type, OWL.ObjectProperty))
        graph.add((p, RDFS.range, r))
    if disjoint:
        graph.add((EX.Station, OWL.disjointWith, EX.Location))
    if range_mismatch:
        graph.add((EX.visits, RDFS.range, EX.Station))
    template = template or str(ID) + "location/{id}"
    visit_template = str(ID) + "visit/{visit}"

    def row(ref, prop, cls, subject, related="", join=""):
        result = dict.fromkeys(HEADER, "")
        result.update({"Data Reference": ref, "Ontology Property": str(prop),
                       "Entity Class": str(cls), "Subject Generation": subject,
                       "Related Entity Class": str(related), "Join": join})
        return result

    rows = [
        row("locations.csv name", EX.name, EX.Location, template),
        row("locations.csv parent", EX.parent, EX.Location, template,
            EX.Station, "locations.csv parent = locations.csv id"),
        row("visits.csv location", EX.visits, EX.Visit, visit_template,
            EX.Stop, "visits.csv location = locations.csv id"),
    ]
    if exact:
        rows.extend([row("locations.csv name", EX.name, cls, template)
                     for cls in (EX.Stop, EX.Station)])
    if extra:
        rows.append(row("locations.csv name", EX.name, EX.Location,
                        str(ID) + "other/{id}"))
    mapping = tmp_path / "mapping.csv"
    with mapping.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)
    return mapping, [locations, visits], graph


def compile_fixture(tmp_path, mapping, sources, graph=None, audit=None):
    return blinkg_table_to_triplesmap_ir(mapping, sources,
        working_dir=tmp_path / "prepared", repair_ontology=graph, parent_audit=audit)


def test_strict_reports_all_dependencies(tmp_path):
    mapping, sources, _ = fixture(tmp_path)
    audit = []
    with pytest.raises(ValueError, match="no matching parent TriplesMap"):
        compile_fixture(tmp_path, mapping, sources, audit=audit)
    assert len(audit) == 2
    assert {e["status"] for e in audit} == {"unresolved"}
    assert {e["requested_class"] for e in audit} == {str(EX.Stop), str(EX.Station)}


@pytest.mark.integration
def test_repair_exact_graph_and_immutable_inputs(tmp_path):
    mapping, sources, ontology = fixture(tmp_path)
    before = {p: p.read_bytes() for p in [mapping, *sources]}
    audit = []
    ir = compile_fixture(tmp_path, mapping, sources, ontology, audit)
    assert len(ir["triples_maps"]) == 2
    assert len(audit) == 2 and all(e["status"] == "resolved" for e in audit)
    assert all(not e["evidence"]["new_type_assertions"] and
               not e["evidence"]["mapping_cells_changed"] for e in audit)
    parent = next(t for t in ir["triples_maps"] if t["logical_source"] == "locations.csv")
    for t in ir["triples_maps"]:
        for p in t["predicate_object_maps"]:
            if p["predicate_constant"] in (str(EX.parent), str(EX.visits)):
                assert p["object_map"]["parent_triples_map"] == parent["id"]
    mapping_rml = tmp_path / "mapping.ttl"
    mapping_rml.write_text(render_rml(ir), encoding="utf-8")
    target = tmp_path / "graph.ttl"
    materialize_rml(mapping_rml, target)
    actual = Graph().parse(target, format="turtle")
    a, b, v = ID["location/A"], ID["location/B"], ID["visit/V"]
    assert set(actual.subject_objects(EX.parent)) == {(b, a)}
    assert set(actual.subject_objects(EX.visits)) == {(v, b)}
    assert set(actual.subject_objects(RDF.type)) == {
        (a, EX.Location), (b, EX.Location), (v, EX.Visit)}
    assert all(p.read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize("kwargs,expected", [
    ({"extra": True}, "exactly one"),
    ({"disjoint": True}, "disjointness"),
    ({"range_mismatch": True}, "named range"),
    ({"parent_data": "id,parent,name\nA,,alpha\nA,A,beta\nB,A,bravo\n"}, "not unique"),
    ({"parent_data": "id,parent,name\nA,,alpha\nB,C,beta\n"}, "complete nonblank"),
    ({"template": str(ID) + "location/{name}"}, "joined parent key"),
    ({"template": str(ID) + "location/{id}/{name}"}, "joined parent key"),
])
def test_repair_abstains(tmp_path, kwargs, expected):
    mapping, sources, ontology = fixture(tmp_path, **kwargs)
    audit = []
    with pytest.raises(ValueError, match="no matching parent TriplesMap"):
        compile_fixture(tmp_path, mapping, sources, ontology, audit)
    assert any(e["status"] == "unresolved" and expected in e["reason"] for e in audit)


def test_exact_parent_precedes_repair(tmp_path):
    mapping, sources, ontology = fixture(tmp_path, exact=True)
    strict = compile_fixture(tmp_path, mapping, sources)
    audit = []
    repaired = compile_fixture(tmp_path, mapping, sources, ontology, audit)
    assert strict == repaired
    assert audit == []


def test_m2_parent_projection(tmp_path):
    from kgc_eval.cq_parent_provenance import planner_view
    from kgc_eval.cq_provenance import catalog
    from kgc_eval.cq_shared import mapping_rows
    mapping, sources, ontology = fixture(tmp_path)
    original = mapping.read_bytes()
    audit = []
    ir = compile_fixture(tmp_path, mapping, sources, ontology, audit)
    original_catalog = catalog(mapping_rows(mapping), ir["prefixes"], {})
    assert len(original_catalog["unresolved_edges"]) == 2
    destination = tmp_path / "planner.csv"
    report = planner_view(mapping, destination, ir, ir["prefixes"], audit)
    assert report["projected_rows"] == 2
    assert mapping.read_bytes() == original
    old, new = mapping_rows(mapping), mapping_rows(destination)
    assert len(old) == len(new)
    for before, after in zip(old, new):
        changed = {k for k in before if before[k] != after[k]}
        assert changed == ({"Related Entity Class"} if before["Join"] else set())
    graph = catalog(new, ir["prefixes"], {})
    assert graph["unresolved_edges"] == []
    assert len(graph["edges"]) == 2
    assert all(e["target_class"] == str(EX.Location) for e in graph["edges"])
    assert {e["mapping_line"] for e in graph["edges"]} == {3, 4}
    assert all(str(EX.Stop) not in n["classes"] and str(EX.Station) not in n["classes"]
               for n in graph["nodes"].values())


@pytest.mark.parametrize("mutation", ["row", "predicate", "pointer", "join", "class", "duplicate"])
def test_m2_rejects_stale_or_ambiguous_evidence(tmp_path, mutation):
    from kgc_eval.cq_parent_provenance import planner_view
    mapping, sources, ontology = fixture(tmp_path)
    audit = []
    ir = compile_fixture(tmp_path, mapping, sources, ontology, audit)
    if mutation == "row":
        audit[0]["row"] = 2
    elif mutation == "predicate":
        audit[0]["predicate"] = str(EX.other)
    elif mutation == "pointer":
        for tm in ir["triples_maps"]:
            for p in tm["predicate_object_maps"]:
                if p["predicate_constant"] == str(EX.parent):
                    p["object_map"]["parent_triples_map"] = "missing"
    elif mutation == "join":
        audit[0]["evidence"]["join"][0]["parent"] = "name"
    elif mutation == "class":
        audit[0]["evidence"]["existing_class"] = str(EX.Stop)
    elif mutation == "duplicate":
        audit.append(audit[0])
    destination = tmp_path / "planner.csv"
    with pytest.raises(ValueError, match="M2 parent provenance"):
        planner_view(mapping, destination, ir, ir["prefixes"], audit)
    assert not destination.exists()
