"""A blank can only be decoded from absence when the direct literal survives for nonblanks."""
import pytest
from rdflib import Graph, Literal, RDF, URIRef

from kgc_eval.cq_nullable import blank_omission_evidence


@pytest.mark.parametrize(("entity", "attribute"), [("Observation", "reading"), ("Publication", "date")])
@pytest.mark.parametrize("case", ["direct", "missing_nonblank", "missing_owner", "key_uses_field",
                                  "transformed", "shared_predicate", "duplicate_owner", "wrong_term_kind", "wrong_datatype"])
def test_direct_literal_omission(tmp_path, entity, attribute, case):
    base = "https://example.org/"
    cls, prop = URIRef(base + entity), URIRef(base + attribute)
    row = {"_line": 2, "Entity Class": str(cls), "Ontology Property": str(prop),
           "Data Reference": f"records.csv {attribute}", "Subject Generation": base + entity + "/{id}"}
    rows = [row]
    records = [{"id": "a", attribute: ""}, {"id": "b", attribute: "12"}]
    graph = Graph()
    first, second = [URIRef(base + entity + "/" + key) for key in ("a", "b")]
    graph.add((second, RDF.type, cls))
    if case != "missing_owner":
        graph.add((first, RDF.type, cls))
    if case != "missing_nonblank":
        term = Literal("12")
        if case == "wrong_term_kind":
            term = URIRef(base + "other")
        elif case == "wrong_datatype":
            term = Literal(12)
        graph.add((second, prop, term))
    if case == "key_uses_field":
        row["Subject Generation"] += "/{" + attribute + "}"
    if case == "transformed":
        row["Function Name"] = "ex:filterValue"
    if case == "shared_predicate":
        rows.append({**row, "_line": 3, "Data Reference": "records.csv other"})
    if case == "duplicate_owner":
        records.append(dict(records[0]))
    path = tmp_path / "output.ttl"
    graph.serialize(path, format="turtle")
    proof = blank_omission_evidence(row, rows, {}, records, path)
    if case == "direct":
        assert proof["verified_owners"] == 2
        assert proof["omitted_blanks"] == 1
    else:
        assert proof is None
