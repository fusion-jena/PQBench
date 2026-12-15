from kgc_eval.cq_characterization import describe_question, describe_set


def test_source_descriptors_distinguish_aliases_and_files():
    q={"id":"Q","source":{"tables":{"a":{"file":"a.csv","columns":["id","fk"]},
                                     "b":{"file":"a.csv","columns":["id"]}},
          "joins":[{"left":"a.fk","right":"b.id","kind":"inner"}],
          "entity_roles":{"left":{"source":"a","identity_columns":["id"]},
                          "right":{"source":"b","identity_columns":["id"]}}},
       "conditions":[{"operator":"eq"}],"derivations":[],
       "answer":{"kind":"rows","select":["left","right"],"distinct":True}}
    d=describe_question(q,{"left":"identity","right":"identity"},
                         raw_gold_rows=4,canonical_gold_rows=3,gold_sha256="hash")
    assert d["source_characteristics"]["file_count"]==1
    assert d["source_characteristics"]["table_alias_count"]==2
    assert d["source_characteristics"]["self_join_count"]==1
    assert d["source_characteristics"]["declared_source_reference_count"]==2
    assert d["gold_characteristics"]["canonical_answer_set_cardinality"]==3
    assert d["annotated_operations"]["condition_operators"]=={"eq":1}
    r=describe_set("release",[d],["excluded"])
    assert r["eligible_count"]==1
    assert r["total_canonical_answer_tuples"]==3
    assert r["excluded_ids"]==["excluded"]


def test_scalar_is_one_answer_not_value_of_count():
    q={"id":"Q","answer":{"kind":"scalar","select":["count"],
                         "aggregate":[{"function":"count_distinct"}]}}
    d=describe_question(q,{"count":"numeric"},raw_gold_rows=1,
                        canonical_gold_rows=1,gold_sha256="hash")
    assert d["gold_characteristics"]["canonical_answer_set_cardinality"]==1
    assert d["annotated_operations"]["aggregate_functions"]==["count_distinct"]
