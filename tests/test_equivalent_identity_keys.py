"""Alternative composite keys require full original-source partition evidence."""
from rdflib import Graph, RDF, URIRef
from kgc_eval.evaluation.source_identity import equivalent_key_partitions, IdentitySpec
from kgc_eval.evaluation.mapping_provenance import catalog, match
from kgc_eval.evaluation.candidate_identity import extract

CLS = URIRef("urn:test:Entity")


def setup(tmp_path, rows):
    path = tmp_path / "data.csv"
    path.write_text("id,sequence,extra\n" + rows, encoding="utf-8")
    spec = IdentitySpec.model_validate({
        "schema_version": "1.0", "dataset_id": "test", "dataset_version": "v1",
        "roles": [{"id": "record", "tables": [path.name], "key": ["id", "sequence"],
                   "allow_blank": ["sequence"], "cardinality": "record"}]})
    def side(template, iris):
        ir = {"sources": [{"id": path.name, "access": str(path)}],
              "triples_maps": [{"id": "tm", "logical_source": path.name,
                  "subject_map": {"term_type": "iri", "template": template},
                  "predicate_object_maps": [{"predicate_constant": str(RDF.type),
                    "object_map": {"term_type": "iri", "constant": str(CLS)}}]}]}
        g = Graph()
        for iri in iris:
            g.add((URIRef(iri), RDF.type, CLS))
        return ir, g
    return spec, side


def test_superkey_and_blank_suppression(tmp_path):
    spec, side = setup(tmp_path, "A,1,X\nA,2,Y\nA,,Z\n")
    ci, cg = side("urn:c:{id}:{sequence}:{extra}", ["urn:c:A:1:X", "urn:c:A:2:Y"])
    ri, rg = side("urn:r:{id}:{sequence}", ["urn:r:A:1", "urn:r:A:2"])
    result = match(catalog(tmp_path, ci, cg), catalog(tmp_path, ri, rg))
    assert result["pairs"] == {"urn:c:A:1:X": "urn:r:A:1", "urn:c:A:2:Y": "urn:r:A:2"}
    assert result["pattern_decisions"][0]["key_match_mode"] == "verified_candidate_superkey"
    _, edges, audit = extract(spec, tmp_path, ci, cg)
    assert len(edges) == 2
    assert not audit["unattributed_emission"]
    assert audit["map_diagnostics"][0]["suppressed_blank_keys"] == 1
    assert audit["unconfirmed_source_entities"] == [("record", ("A", ""))]


def test_hidden_split_in_original_source_blocks_equivalence(tmp_path):
    _, side = setup(tmp_path, "A,1,X\nA,1,Y\n")
    ci, cg = side("urn:c:{id}:{sequence}:{extra}", ["urn:c:A:1:X"])
    ri, rg = side("urn:r:{id}:{sequence}", ["urn:r:A:1"])
    result = match(catalog(tmp_path, ci, cg), catalog(tmp_path, ri, rg))
    assert not result["pairs"]


def test_partition_proof_is_bidirectional_and_lexical():
    rows = [{"a": "1", "b": "X"}, {"a": "2", "b": "X"}]
    assert not equivalent_key_partitions(rows, ["a"], ["b"])
    assert not equivalent_key_partitions(rows, ["b"], ["a"])
    assert equivalent_key_partitions(rows, ["a", "b"], ["a"])
    assert not equivalent_key_partitions([], ["a"], ["b"])


def add_context(ir):
    ir["triples_maps"][0]["predicate_object_maps"].append({
        "predicate_constant": "urn:test:attribute",
        "object_map": {"term_type": "literal", "reference": "id"}})


def test_substituted_key_aligns_actual_emissions_with_context(tmp_path):
    spec, side = setup(tmp_path, "A,1,X\nA,2,Y\nA,,Z\n")
    ci, cg = side("urn:c:{id}:{extra}", ["urn:c:A:X", "urn:c:A:Y", "urn:c:A:Z"])
    ri, rg = side("urn:r:{id}:{sequence}", ["urn:r:A:1", "urn:r:A:2"])
    # The complete original snapshot includes a blank reference key.
    # No reference subject was materialized for that row; no pair invented.
    add_context(ci)
    add_context(ri)
    # Use a non-key shared attribute (or a real join) to ground pattern context.
    cc, rc = catalog(tmp_path, ci, cg), catalog(tmp_path, ri, rg)
    join = ("out", ("data.csv", "id"), ("owner.csv", "id"))
    cc["patterns"][0]["joins"].add(join)
    rc["patterns"][0]["joins"].add(join)
    result = match(cc, rc)
    assert result["pairs"] == {"urn:c:A:X": "urn:r:A:1", "urn:c:A:Y": "urn:r:A:2"}
    assert result["pattern_decisions"][0]["key_match_mode"] == "verified_candidate_alternative_key"
    assert result["pattern_decisions"][0]["partition_proof"]["source_rows"] == 3
    assert "urn:c:A:Z" in result["unmatched_candidate_subjects"]
    _, edges, audit = extract(spec, tmp_path, ci, cg)
    assert len(edges) == 3 and not audit["unresolved_subjects"]
    assert ("urn:c:A:Z", ("record", ("A", ""))) in edges
    assert audit["map_diagnostics"][0]["key_match_mode"] == "verified_candidate_alternative_key"


def test_alternative_without_context_or_full_snapshot_is_not_aligned(tmp_path):
    _, side = setup(tmp_path, "A,1,X\nA,2,Y\n")
    ci, cg = side("urn:c:{id}:{extra}", ["urn:c:A:X", "urn:c:A:Y"])
    ri, rg = side("urn:r:{id}:{sequence}", ["urn:r:A:1", "urn:r:A:2"])
    cc, rc = catalog(tmp_path, ci, cg), catalog(tmp_path, ri, rg)
    assert not match(cc, rc)["pairs"]
    join = ("out", ("data.csv", "id"), ("owner.csv", "id"))
    cc["patterns"][0]["joins"].add(join)
    rc["patterns"][0]["joins"].add(join)
    rc["original_rows"]["data.csv"] = rc["original_rows"]["data.csv"][:1]
    assert not match(cc, rc)["pairs"]


def test_alternative_key_hidden_merge_and_split_remain_unresolved(tmp_path):
    for rows in ("A,1,X\nA,2,X\n", "A,1,X\nA,1,Y\n"):
        _, side = setup(tmp_path, rows)
        ci, cg = side("urn:c:{id}:{extra}", ["urn:c:A:X"])
        ri, rg = side("urn:r:{id}:{sequence}", ["urn:r:A:1"])
        cc, rc = catalog(tmp_path, ci, cg), catalog(tmp_path, ri, rg)
        join = ("out", ("data.csv", "id"), ("owner.csv", "id"))
        cc["patterns"][0]["joins"].add(join)
        rc["patterns"][0]["joins"].add(join)
        assert not match(cc, rc)["pairs"]


def test_partition_translation_requires_existing_columns_and_nonempty_snapshot():
    from kgc_eval.evaluation.source_identity import key_partition_bijection
    assert key_partition_bijection([{"id": "X"}], ["id"], ["absent"]) is None
    assert key_partition_bijection([], ["id"], ["other"]) is None
    assert key_partition_bijection([{"a": "x", "b": ""}, {"a": "y", "b": "2"}],
                                   ["a"], ["b"]) == {("x",): ("",), ("y",): ("2",)}
