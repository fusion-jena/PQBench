"""Run a non-GTFS dataset through the public candidate and scoring entry points."""

import pytest
import yaml

from kgc_eval import cq_dataset, cq_pq_candidate as candidate, cq_pq_scoring as pq


@pytest.fixture
def catalog(tmp_path):
    source = tmp_path / "sources"
    source.mkdir()
    (source / "items.tsv").write_text("id\tgroup_ref\nA\tG1\nB\tG2\n", encoding="utf-8")
    (source / "groups.tsv").write_text("id\tcode\nG1\t001\nG2\t002\n", encoding="utf-8")
    answer = {"kind": "rows", "select": ["item", "code"], "distinct": True}
    question = {
        "id": "catalog_lookup", "question": "Which code is linked to each item?",
        "answer": answer,
        "source": {
            "tables": {
                "i": {"file": "items.tsv", "columns": ["id", "group_ref"]},
                "g": {"file": "groups.tsv", "columns": ["id", "code"]},
            },
            "joins": [{"left": "i.group_ref", "right": "g.id", "kind": "inner"}],
            "entity_roles": {"item": {"source": "i", "identity_columns": ["id"]}},
            "value_bindings": {"code": {"source": "g", "column": "code"}},
        },
    }
    excluded = {"id": "diagnostic"}
    unsupported = {"id": "derived_lookup", "question": "Which item codes satisfy a derivation?",
                   "answer": answer, "source": question["source"],
                   "derivations": [{"operator": "future_operator"}]}
    questions = [question, unsupported, excluded]
    (tmp_path / "annotations.yaml").write_text(yaml.safe_dump({"questions": questions}), encoding="utf-8")
    candidate.write(tmp_path / "instances.json", {"release": "catalog-test", "questions": [
        {"id": q["id"], "question": q.get("question", ""), "primary_parameters": {}}
        for q in questions
    ]})
    gold = tmp_path / "gold"
    gold.mkdir()
    entries = []
    for q in questions[:2]:
        path = gold / f"{q['id']}.json"
        candidate.write(path, {
            "id": q["id"], "gold_release": "catalog-test", "question": q["question"],
            "parameters": {}, "answer_specification": answer, "row_count": 2,
            "rows": [[["A"], "001"], [["B"], "002"]],
        })
        entries.append({"id": q["id"], "gold": path.name, "sha256": cq_dataset.sha(path)})
    candidate.write(gold / "manifest.json", {"release": "catalog-test", "questions": entries})
    contract = tmp_path / "contract.json"
    candidate.write(contract, {
        "protocol": cq_dataset.PROTOCOL, "gold_release": "catalog-test", "path_base": ".",
        "source": {"root": "sources", "format": "tsv"},
        "annotation_file": "annotations.yaml", "instance_file": "instances.json", "gold_root": "gold",
        "eligible_cqs": ["catalog_lookup", "derived_lookup"], "excluded_cqs": ["diagnostic"],
        "field_semantics": {q["id"]: {"item": "identity", "code": "lexical"} for q in questions[:2]},
        "pq6": {"status": "not_applicable"},
    })
    mapping = tmp_path / "mapping.csv"
    mapping.write_text(
        "Data Reference;Ontology Property;Entity Class;Related Entity Class;"
        "Subject Generation;Join;Datatype;Function Name;Function Output\n"
        "items.tsv id;v:key;v:Item;;urn:catalog:item:{id};;xsd:string;;\n"
        "items.tsv group_ref;v:contains;v:Item;v:Group;urn:catalog:item:{id};"
        "items.tsv group_ref = groups.tsv id;;;\n"
        "groups.tsv id;v:key;v:Group;;urn:catalog:group:{id};;xsd:string;;\n"
        "groups.tsv code;v:code;v:Group;;urn:catalog:group:{id};;xsd:string;;\n",
        encoding="utf-8",
    )
    prefixes = tmp_path / "vocab.ttl"
    prefixes.write_text("@prefix v: <urn:catalog:vocab:> .\n", encoding="utf-8")
    graph = tmp_path / "graph.ttl"
    graph.write_text(
        "@prefix v: <urn:catalog:vocab:> .\n"
        "<urn:catalog:item:A> a v:Item; v:contains <urn:catalog:group:G1> .\n"
        "<urn:catalog:item:B> a v:Item; v:contains <urn:catalog:group:G2> .\n"
        '<urn:catalog:group:G1> a v:Group; v:code "001" .\n'
        '<urn:catalog:group:G2> a v:Group; v:code "002" .\n',
        encoding="utf-8",
    )
    return {"graph": graph, "mapping": mapping, "prefixes": prefixes, "contract_path": contract}


@pytest.mark.integration
@pytest.mark.parametrize("omit_value", [False, True])
def test_tsv_dataset_runs_without_cq_specific_dispatch(tmp_path, catalog, omit_value):
    if omit_value:
        graph = catalog["graph"]
        graph.write_text(graph.read_text(encoding="utf-8").replace('; v:code "002"', ""), encoding="utf-8")
    output = tmp_path / "results"
    report = candidate.run(**catalog, out_dir=output, timeout=10)
    assert report["release"] == "catalog-test"
    assert report["denominators"] == {
        "eligible": 2, "evaluated": 1, "unresolved": 1, "adjudicated_missing": 0, "answered": 1,
    }
    lookup, derived = report["questions"]
    assert lookup["exact"] is (not omit_value)
    assert lookup["matched"] == (1 if omit_value else 2)
    assert derived["reason_kind"] == "planner_unsupported"
    assert derived["recall"] is None
    invocation = cq_dataset.read(output / "catalog_lookup/invocation.json")
    assert "kgc_eval.cq_provenance" in invocation["command"]
    aligned = cq_dataset.read(output / "source_aligned/catalog_lookup.json")["rows"]
    assert [["A"], "001"] in aligned
    assert report == pq.score(
        candidate_dir=output / "source_aligned", contract_path=catalog["contract_path"], output=None)


@pytest.mark.integration
def test_contract_rejects_duplicate_manifest_entries(catalog):
    contract = cq_dataset.load(catalog["contract_path"])
    path = contract.gold_root / "manifest.json"
    gold_manifest = cq_dataset.read(path)
    gold_manifest["questions"].append(gold_manifest["questions"][0])
    candidate.write(path, gold_manifest)
    with pytest.raises(pq.ScoreError, match="repeated CQ ID"):
        contract.gold_entries()
