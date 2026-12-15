import pytest


def test_constraint_search_flags_equally_valid_minimal_paths():
    """Two equivalent alternative RDF edges must not be silently preferred."""
    from kgc_eval import cq_provenance

    source = {
        "tables": {"s": {"file": "shapes.csv"}},
        "joins": [],
        "roles": {
            "shape": {"source": "s", "identity_columns": ["shape_id"]},
            "point": {"source": "s", "identity_columns": ["shape_id", "sequence"]},
        },
        "select": ["shape", "point"],
    }

    def edge(line):
        return {
            "from": "a",
            "to": "b",
            "mapping_line": line,
            "conditions": [
                {
                    "child_source": "shapes.csv",
                    "child": "shape_id",
                    "parent_source": "shapes.csv",
                    "parent": "shape_id",
                }
            ],
        }

    graph = {"edges": [edge(2), edge(3)]}
    with pytest.raises(cq_provenance.MatchingFailure) as err:
        cq_provenance.select_edges(source, graph, {"shape": "a", "point": "b"}, {})
    assert err.value.kind == "ambiguous"


@pytest.mark.integration
def test_indexed_and_sparql_execution_agree_on_small_join_fixture(tmp_path):
    """Exercise actual join evaluation without loading the large GTFS graph."""
    from kgc_eval import cq_shared as shared
    from rdflib import Graph, URIRef
    from rdflib.namespace import RDF

    prefix = "http://example.org/"
    p = lambda name: URIRef(prefix + name)
    graph = Graph()
    for index in range(60):
        trip = p("trip/" + str(index % 6))
        event = p("event/" + str(index))
        visit = p("visit/" + str(index))
        stop = p("stop/" + str(index % 11))
        graph.add((trip, RDF.type, p("Trip")))
        graph.add((trip, p("route"), p("route/" + str(index % 2))))
        graph.add((event, RDF.type, p("StopTime")))
        graph.add((event, p("trip"), trip))
        graph.add((event, p("visit"), visit))
        graph.add((visit, RDF.type, p("Visit")))
        graph.add((visit, p("stop"), stop))
        graph.add((stop, RDF.type, p("Stop")))
        if index % 11 == 0:
            graph.add((stop, p("accessible"), p("true")))
    file = tmp_path / "small.ttl"
    graph.serialize(destination=file, format="turtle")
    var, iri = shared.var, shared.iri
    q = shared.QueryIR(
        select=["stop"],
        distinct=True,
        triples=[
            shared.Triple(var("trip"), iri(prefix + "route"), iri(prefix + "route/0")),
            shared.Triple(var("event"), iri(prefix + "trip"), var("trip")),
            shared.Triple(var("event"), iri(prefix + "visit"), var("visit")),
            shared.Triple(var("visit"), iri(prefix + "stop"), var("stop")),
            shared.Triple(
                var("stop"), iri(prefix + "accessible"), iri(prefix + "true")
            ),
        ],
    )
    expected, _ = shared.execute_rows(
        file, shared.render_query(q), ["stop"], {"stop": {str(p("stop/0")): ("0",)}}
    )
    actual, _ = shared.execute_indexed_ir(file, q, {"stop": {str(p("stop/0")): ("0",)}})
    assert actual == expected
    assert len(actual) == 1


def test_inferred_literal_joins_require_source_witness_and_compatible_types():
    """Reject coincidental datatype mappings, functions, and wrong source keys."""
    from kgc_eval import cq_provenance
    from kgc_eval import cq_shared as shared
    from kgc_eval.cq_grouped_count import MANIFEST, MAPPING, PREFIXES
    from kgc_eval.cq_shared import rdf_prefixes

    # Model a direct literal join through the two source stop identifiers.
    rows = shared.mapping_rows(MAPPING)
    identifier = next(
        row for row in rows if row["Data Reference"] == "stops.csv stop_id"
    )
    event = next(
        row for row in rows if row["Data Reference"] == "stop_times.csv stop_id"
    )
    rows = [
        identifier,
        dict(
            identifier,
            **{
                "_line": event["_line"],
                "Data Reference": "stop_times.csv stop_id",
                "Ontology Property": "https://example.org/stopIdentifier",
                "Entity Class": event["Entity Class"],
                "Subject Generation": event["Subject Generation"],
            },
        ),
    ]
    prefixes = rdf_prefixes(PREFIXES)
    lineage = cq_provenance.load_lineage(MANIFEST)
    requirement = {
        "joins": [
            {
                "left": ("stop_times.csv", "stop_id"),
                "right": ("stops.csv", "stop_id"),
            }
        ],
    }
    base_graph = cq_provenance.catalog(rows, prefixes, lineage)
    bridges = cq_provenance.literal_join_edges(requirement, base_graph, prefixes)
    assert len(bridges) == 1
    assert bridges[0]["kind"] == "literal_equality"

    without_join = cq_provenance.literal_join_edges({"joins": []}, base_graph, prefixes)
    assert without_join == []

    for changed_field, changed_value in [
        ("Datatype", "xsd:integer"),
        ("Function Name", "kgc:someTransform"),
        ("Object Term Type", "rr:IRI"),
        ("Language Annotations", "en"),
    ]:
        altered = [dict(row) for row in rows]
        literal = next(
            row
            for row in altered
            if row["Data Reference"] == "stop_times.csv stop_id"
            and row["Ontology Property"] == "https://example.org/stopIdentifier"
        )
        literal[changed_field] = changed_value
        changed = cq_provenance.catalog(altered, prefixes, lineage)
        assert cq_provenance.literal_join_edges(requirement, changed, prefixes) == [], (
            changed_field
        )

    wrong_join = {
        "joins": [
            {
                "left": ("stop_times.csv", "trip_id"),
                "right": ("stops.csv", "stop_id"),
            }
        ]
    }
    assert cq_provenance.literal_join_edges(wrong_join, base_graph, prefixes) == []
