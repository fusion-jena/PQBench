"""Direct enumeration IRIs must be interpreted consistently by M1 and M2."""
import csv

import pytest

from kgc_eval import cq_shared as shared
from kgc_eval import cq_optional_rows as optional
from kgc_eval import cq_filtered_rows as filtered
from kgc_eval import cq_frequency_windows as frequency
from kgc_eval import cq_provenance as provenance


def direct_enum_copy(source, target, function):
    with source.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields, rows = list(reader.fieldnames), list(reader)
    if "Object Term Type" not in fields:
        fields.append("Object Term Type")
    for row in rows:
        if shared.is_enum_function(row["Function Name"].strip()):
            row["Related Entity Class"] = ""
            row["Object Term Type"] = "rr:IRI"
            row["Function Name"] = function
    with target.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return target


@pytest.mark.parametrize("function", [shared.ENUM_NAME, shared.ENUM_IRI])
def test_direct_enum_planners(tmp_path, function):
    mapping = direct_enum_copy(optional.MAPPING, tmp_path / "direct.csv", function)
    q = optional.load_question()
    p = optional.mapping_plan(q, mapping, optional.PREFIXES, {"location_type_code": "1"})
    assert p["filter"]["code"].endswith("/station")
    assert p["optional"]["codebook"]["0"].endswith("no-information")

    q = filtered.load_question(filtered.ANNOTATIONS, "Q05")
    params = {"after_date": "2017-07-01"}
    config = filtered.load_semantics(filtered.SOURCE_SEMANTICS, "Q05", q, params)
    p = filtered.build_plan(q, mapping, filtered.PREFIXES, params, config)
    assert p["values"]["exception_type"]["function"] == shared.ENUM_NAME
    assert "exception-type/added" in shared.render_query(filtered.build_query_ir(p))

    q = frequency.question()
    _, records, _ = frequency.oracle(q, frequency.SOURCE)
    p = provenance.resolve(
        q, shared.mapping_rows(mapping), shared.rdf_prefixes(frequency.PREFIXES),
        provenance.load_lineage(frequency.MANIFEST), {},
        source_manifest=frequency.MANIFEST, allow_identity_verified_output_transforms=True)
    checks, _ = frequency.source_value_checks(q, p, records)
    assert p["values"]["route_type"]["related_class"] == ""
    assert checks["route_type"]["comparison"] == "iri"


@pytest.mark.parametrize("output,kwargs", [
    ("{}", {}),
    ('{"1":"https://example.org/a","2":"https://example.org/a"}', {}),
    ('{"1":["https://example.org/a"]}', {}),
    ('{"1":"not-an-iri"}', {}),
    ('{"1":"https://example.org/a"}', {"datatype": "xsd:string"}),
    ('{"1":"https://example.org/a"}', {"language": "en"}),
    ('{"1":"https://example.org/a"}', {"term_type": "rr:Literal"}),
    ('{"1":"https://example.org/a"}', {"join": "a.csv id=b.csv id"}),
])
def test_invalid_or_nonreversible_enum_rejected(output, kwargs):
    with pytest.raises(shared.QueryPlanError):
        shared.enum_codebook(shared.ENUM_NAME, output, **kwargs)
