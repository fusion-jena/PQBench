"""Exact value equality must not introduce fuzzy or lossy normalization."""
import pytest
from rdflib import Literal, URIRef, XSD
from kgc_eval.evaluation.value_equivalence import value_key, score_equivalent


def lit(value, datatype):
    return Literal(value,datatype=datatype,normalize=False)


@pytest.mark.parametrize("a,b", [
    (lit("true",XSD.boolean),lit("1",XSD.boolean)),
    (lit("false",XSD.boolean),lit("0",XSD.boolean)),
    (lit("2026-01-02T03:04:05.123456789Z",XSD.dateTime),
     lit("2026-01-02T04:04:05.1234567890+01:00",XSD.dateTime)),
    (lit("2026-01-02T03:04:05.0",XSD.dateTime),
     lit("2026-01-02T03:04:05",XSD.dateTime)),
    (Literal("Madrid",lang="ES"),Literal("Madrid",lang="es")),
])
def test_exact_equivalent_values(a,b):
    assert value_key(a,{}) == value_key(b,{})


@pytest.mark.parametrize("a,b", [
    (lit("true",XSD.boolean),lit("1",XSD.integer)),
    (lit("2026-01-02T03:04:05.123456789Z",XSD.dateTime),
     lit("2026-01-02T03:04:05.123456788Z",XSD.dateTime)),
    (lit("2026-01-02T03:04:05",XSD.dateTime),
     lit("2026-01-02T03:04:05Z",XSD.dateTime)),
    (Literal("Madrid",lang="es"),Literal("Madrid",lang="en")),
    (Literal("Madrid"),Literal("madrid")),
    (lit("1.0",XSD.float),lit("1.0000001",XSD.float)),
])
def test_distinct_values(a,b):
    assert value_key(a,{}) != value_key(b,{})


def test_cn5_keeps_subject_and_predicate_denominators():
    s,p,q = map(URIRef,("urn:s","urn:p","urn:q"))
    a,b=lit("true",XSD.boolean),lit("1",XSD.boolean)
    result=score_equivalent([(s,p,a),(s,p,b),(s,q,b)],[])
    assert result["applicable_pairs"]==2
    assert result["redundant_pairs"]==1
    assert result["micro"]==.5


def test_unsupported_singletons_do_not_block_redundancy_assessment():
    s,p=map(URIRef,("urn:s","urn:p"))
    a=lit("1",URIRef("urn:custom"))
    result=score_equivalent([(s,p,a)],[])
    assert result["coverage_complete_under_policy"]
    assert result["micro"]==1


def test_distinct_unsupported_values_are_unresolved_without_dropping_denominator():
    s,p=map(URIRef,("urn:s","urn:p"))
    result=score_equivalent([(s,p,lit("1",URIRef("urn:custom"))),
                             (s,p,lit("01",URIRef("urn:custom")))],[])
    assert not result["coverage_complete_under_policy"]
    assert result["applicable_pairs"]==1
    assert result["unresolved_pairs"]==1
    assert result["micro"]==1


def test_known_duplicate_and_unresolved_identity_are_distinguished():
    s,p,a,b,c=map(URIRef,("urn:s","urn:p","urn:a","urn:b","urn:c"))
    edges={(str(a),("trip",("1",))),(str(b),("trip",("1",)))}
    result=score_equivalent([(s,p,a),(s,p,b)],edges)
    assert result["coverage_complete_under_policy"] and result["micro"]==0
    result=score_equivalent([(s,p,a),(s,p,b),(s,p,c)],edges)
    assert not result["coverage_complete_under_policy"] and result["micro"]==0
    assert result["excess_values"]==1
    result=score_equivalent([(s,p,a),(s,p,c)],edges,
                 population_evidence={"external_object_only_iris":[str(c)]})
    assert result["coverage_complete_under_policy"] and result["micro"]==1


def test_colliding_identity_not_normalized():
    s,p,a,b=map(URIRef,("urn:s","urn:p","urn:a","urn:b"))
    edges={(str(a),("trip",("1",))),(str(a),("trip",("2",))),(str(b),("trip",("1",)))}
    result=score_equivalent([(s,p,a),(s,p,b)],edges)
    assert not result["coverage_complete_under_policy"]
    assert result["excess_values"]==0
