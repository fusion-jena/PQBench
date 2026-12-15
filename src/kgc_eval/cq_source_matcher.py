"""Evidence-only source/CQ-to-BLINKG matcher. Does not emit SPARQL.

A field match is source provenance, not proof of a usable RDF graph path.
Entity identities in a CQ do not require the candidate to mint RDF resources.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import yaml

from kgc_eval.blinkg_adapter.references import parse_data_reference

_TEMPLATE_VAR = re.compile(r"\{([^{}]+)\}")


def _mapping_rows(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"Data Reference", "Subject Generation", "Join"}.issubset(reader.fieldnames):
            raise ValueError("Expected BLINKG mapping table columns")
        return [dict(row) for row in reader]


def match_cq_source_to_blinkg(question: dict, mapping_rows: list[dict[str, str]]) -> dict:
    """Locate candidate mapping evidence for CQ source bindings, without asserting adequacy."""
    tables = question["source"]["tables"]

    def evidence(file: str, column: str):
        matched = []
        for number, row in enumerate(mapping_rows, 2):
            raw = (row.get("Data Reference") or "").strip()
            if not raw:
                continue
            try:
                ref = parse_data_reference(raw)
            except ValueError:
                continue
            if (ref.source, ref.value, ref.kind) == (file, column, "reference"):
                matched.append({
                    "mapping_csv_line": number,
                    "source_reference": raw,
                    "ontology_property": (row.get("Ontology Property") or "").strip(),
                    "entity_class": (row.get("Entity Class") or "").strip(),
                    "related_entity_class": (row.get("Related Entity Class") or "").strip(),
                    "subject_template": (row.get("Subject Generation") or "").strip(),
                    "join": (row.get("Join") or "").strip(),
                    "function": (row.get("Function Name") or "").strip(),
                    "mapping_datatype": (row.get("Datatype") or "").strip(),
                })
        return matched

    roles = {}
    for role, item in question["source"]["entity_roles"].items():
        alias = item["source"]
        file = tables[alias]["file"]
        keys = item["identity_columns"]
        fields = {key: evidence(file, key) for key in keys}
        templates = {}
        for matches in fields.values():
            for match in matches:
                template = match["subject_template"]
                if template:
                    templates[template] = sorted(set(_TEMPLATE_VAR.findall(template)))
        roles[role] = {
            "source": file,
            "identity_columns": keys,
            "key_field_mapping_evidence": fields,
            "candidate_subject_templates": [
                {"template": t, "template_variables": vars_,
                 "contains_identity_keys": set(keys).issubset(vars_),
                 "exact_identity_variables": set(keys) == set(vars_)}
                for t, vars_ in sorted(templates.items())
            ],
            "note": "These template matches do not establish entity identity, distinctness, or RDF resource necessity.",
        }

    values = {}
    for variable, item in question["source"]["value_bindings"].items():
        file = tables[item["source"]]["file"]
        rows = evidence(file, item["column"])
        values[variable] = {
            "source": file, "column": item["column"],
            "mapping_evidence": rows,
            "status": "matching_rows_found" if rows else "no_direct_source_row",
        }

    return {
        "cq_id": question["id"],
        "status": "provenance_evidence_only",
        "roles": roles,
        "values": values,
        "source_joins": question["source"]["joins"],
        "limitations": [
            "No RDF path composition or SPARQL query generated",
            "Source-column matches do not guarantee correct values, relations, or types in the materialized KG",
            "Mapping transforms and joined object maps need separate interpretation",
            "Missing direct source rows do not prove information loss: derivations or alternative paths may be valid",
        ],
    }


def match_file(annotation_yaml: Path, mapping_csv: Path, cq_id: str) -> dict:
    data = yaml.safe_load(Path(annotation_yaml).read_text(encoding="utf-8"))
    questions = [q for q in data["questions"] if q["id"] == cq_id]
    if len(questions) != 1:
        raise ValueError(f"Expected one annotation for {cq_id}, found {len(questions)}")
    return match_cq_source_to_blinkg(questions[0], _mapping_rows(mapping_csv))


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("annotations", type=Path)
    p.add_argument("mapping", type=Path)
    p.add_argument("cq_id", help="e.g. Q01")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    report = json.dumps(match_file(args.annotations, args.mapping, args.cq_id), indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    else:
        print(report)


if __name__ == "__main__":
    main()
