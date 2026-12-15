"""Shared snapshot proofs, independent of graph representation and metrics."""
from kgc_eval.evaluation import source_equivalence as eq
from kgc_eval.evaluation import source_identity as identity
from kgc_eval import cq_shared, cq_provenance


def test_legacy_imports_share_one_implementation():
    assert cq_shared.verified_alternative_key is eq.verified_alternative_key
    assert cq_shared.verified_superkey is eq.verified_superkey
    assert identity.key_partition_bijection is eq.key_partition_bijection
    assert identity.verified_fk_agreement is eq.verified_fk_agreement
    assert cq_provenance.source_pair is eq.source_pair


def test_partition_equivalence_and_functional_refinement_are_distinct():
    rows=[{"row":"1","owner":"A","alternate":"X"},{"row":"2","owner":"A","alternate":"Y"}]
    assert eq.functional_key_projection(rows,["row"],["owner"])=={("1",):("A",),("2",):("A",)}
    assert not eq.equivalent_key_partitions(rows,["row"],["owner"])
    assert eq.verified_alternative_key(rows,["row"],["alternate"])
    assert eq.verified_superkey(rows,["row","owner"],["row"])
    assert eq.functional_key_projection(rows,["owner"],["row"]) is None
    assert eq.functional_key_projection(rows,["absent"],["owner"]) is None
    assert eq.functional_key_projection([],["row"],["owner"]) is None
    assert eq.functional_key_projection([{"a":"","b":"B"}],["a"],["b"],nonblank=True) is None
    assert eq.equivalent_key_partitions([{"a":"","b":"B"}],["a"],["b"])


def test_lexical_fk_substitution_is_not_partition_equivalence():
    rows=[{"a":"01","b":"1"},{"a":"02","b":"2"}]
    assert eq.equivalent_key_partitions(rows,["a"],["b"])
    assert eq.lexical_column_equivalence(rows,"a","b") is None
    assert eq.lexical_column_equivalence([{"a":"","b":""}],"a","b") is None
    assert eq.lexical_column_equivalence([{"a":"A"}],"a","b") is None
    assert eq.lexical_column_equivalence([],"a","b") is None
    proof=eq.lexical_column_equivalence([{"a":"A","b":"A"}],"a","b")
    assert proof["checked_rows"]==1 and proof["mapped_column"]=="b"
