import pandas as pd
import pytest
from rdflib import Graph

from kgc_eval.evaluation.blinkg import MAPPING_COLUMNS, normalize_mapping_table, normalize_function_output
from kgc_eval.evaluation.exact import evaluate_exact

ENUM = "kgc:enumIRI"
A = '{"02":"https://example.org/b", "1":"https://example.org/a"}'
B = '{"1":"https://example.org/a","02":"https://example.org/b"}'


def test_enum_key_order_does_not_change_sa1_or_prediction():
    def frame(value):
        return pd.DataFrame([{"Data Reference": "source.csv code", "Function Name": ENUM,
                              "Function Output": value}]).reindex(columns=MAPPING_COLUMNS, fill_value="")
    pred, gold = frame(A), frame(B)
    p, g = (normalize_mapping_table(f, Graph()) for f in (pred, gold))
    assert evaluate_exact(p, g)["Function Output"]["f1"] == 1
    assert pred.loc[0, "Function Output"] == A


@pytest.mark.parametrize("value", [
    '{"1":"https://example.org/a","1":"https://example.org/b"}',
    '{"1":3}', '{"1":"not an IRI"}', '{"1":"https://example.org/a",}', '[]', '{}',
])
def test_malformed_or_ambiguous_codebook_remains_raw(value):
    assert normalize_function_output(ENUM, value) == value


def test_changed_codes_and_iris_still_differ():
    assert normalize_function_output(ENUM, A) != normalize_function_output(ENUM, A.replace('"02"', '"2"'))
    assert normalize_function_output(ENUM, A) != normalize_function_output(ENUM, A.replace('/b"', '/c"'))
    assert normalize_function_output("other", A) == A
