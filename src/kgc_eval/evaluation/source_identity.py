"""Independent source identity inventory and conservative reference correspondence.

The first supported use is an audit of a maintained reference mapping on a
registered CSV fixture. Role selectors are explicit reference annotations,
not rules for assigning arbitrary candidate entities to those roles.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from pydantic import Field, model_validator
from typing import Literal
from rdflib import BNode, Graph, URIRef

from kgc_eval.benchmark_contracts import (
    ContractModel, Identifier, RelativePath, Versioned, ContractError,
    checked_file, sha256_file, load_manifest,
)
from kgc_eval.blinkg_adapter.reference_compile import compile_reference
# Re-export the historical public helpers for existing callers.
from kgc_eval.evaluation.source_equivalence import (
    unique_nonempty_index, verified_fk_agreement, key_partition_bijection,
    equivalent_key_partitions,
)

CASE = Path("datasets/gtfs_compact")
VARIABLE = re.compile(r"\{([^{}]+)\}")
SourceKey = tuple[str, tuple[str, ...]]


class ReferenceSelector(ContractModel):
    source: RelativePath
    fields: list[str] = Field(min_length=1)


class Role(ContractModel):
    id: Identifier
    tables: list[RelativePath] = Field(min_length=1)
    key: list[str] = Field(min_length=1)
    cardinality: Literal["record", "group"]
    allow_blank: list[str] = Field(default_factory=list)
    reference: list[ReferenceSelector] = Field(default_factory=list)
    context_columns: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_role(self):
        if len(set(self.key)) != len(self.key) or not set(self.allow_blank) <= set(self.key):
            raise ValueError("Invalid source identity key")
        if len(set(self.context_columns)) != len(self.context_columns):
            raise ValueError("Repeated source role context column")
        for table in self.tables + [s.source for s in self.reference]:
            if "/" in table or not table.endswith(".csv"):
                raise ValueError("Identity sources must be CSV basenames")
        for selector in self.reference:
            if len(set(selector.fields)) != len(selector.fields):
                raise ValueError("Repeated template field in reference selector")
        return self


class IdentitySpec(Versioned):
    dataset_id: Identifier
    dataset_version: Identifier
    roles: list[Role] = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_roles(self):
        if len({r.id for r in self.roles}) != len(self.roles):
            raise ValueError("Repeated source identity role")
        selectors = [(s.source, frozenset(s.fields)) for r in self.roles for s in r.reference]
        if len(set(selectors)) != len(selectors):
            raise ValueError("Ambiguous reference role selectors")
        return self


def require(condition, reason):
    if not condition:
        raise ContractError(reason)


def records(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(bool(reader.fieldnames) and len(set(reader.fieldnames)) == len(reader.fieldnames),
                f"Invalid CSV header: {path}")
        rows = list(reader)
        require(all(None not in r and None not in r.values() for r in rows),
                f"Malformed source row: {path}")
        return reader.fieldnames, rows


def key_for(role: Role, row: dict[str, str]) -> SourceKey:
    require(set(role.key) <= row.keys(), f"{role.id}: missing original identity fields")
    values = tuple(row[k] for k in role.key)
    require(all(v or k in role.allow_blank for k, v in zip(role.key, values)),
            f"{role.id}: blank identity field not allowed")
    return role.id, values


def inventory(spec: IdentitySpec, source_root: Path) -> set[SourceKey]:
    """Enumerate independent source entities, allowing declared row grouping."""
    result: set[SourceKey] = set()
    for role in spec.roles:
        observed = set()
        for table in role.tables:
            fields, rows = records(checked_file(source_root, table))
            require(set(role.key) <= set(fields), f"{role.id}: identity fields missing in {table}")
            for row in rows:
                key = key_for(role, row)
                require(role.cardinality == "group" or key not in observed,
                        f"{role.id}: duplicate record identity {key[1]!r}")
                observed.add(key)
        result.update(observed)
    return result


def subject_iri(subject_map, row):
    """Render supported RML IRI constants and templates; verify observed RDF separately."""
    if "constant" in subject_map:
        value = subject_map["constant"]
        require(subject_map.get("term_type") == "iri" and isinstance(value, str)
                and not any(k in subject_map for k in ("reference", "template", "function_execution"))
                and value.startswith(("http://", "https://", "urn:"))
                and not any(c.isspace() or c in '<>"{}|\\\\^' for c in value),
                "Invalid or ambiguous constant subject IRI")
        return value
    require(subject_map.get("term_type") == "iri" and "template" in subject_map,
            "Only IRI subject templates are supported in this reference audit")
    pattern = subject_map["template"]
    fields = VARIABLE.findall(pattern)
    require(bool(fields) and not any(c in VARIABLE.sub("", pattern) for c in "{}"),
            "Unsupported or constant subject template")
    require(all(field in row and row[field] for field in fields),
            "Missing subject template value")
    value = VARIABLE.sub(lambda m: quote(row[m.group(1)], safe=""), pattern)
    require(value.startswith(("http://", "https://", "urn:")) and
            not any(c.isspace() or c in '<>"{}|\\^' for c in value), "Invalid rendered IRI")
    return value


def reference_edges(spec: IdentitySpec, ir: dict, source_ids: set[SourceKey],
                    graph: Graph) -> set[tuple[str, SourceKey]]:
    """Link observed reference subjects to declared roles via compiler IR.

    This deliberately fails closed on unsupported transformations or unknown
    selectors. It does not infer role identity from class names or labels.
    The caller owns the trusted reference preparation and compiler IR.
    """
    require(all(op.get("operation") == "enum_iri_column"
                for op in ir.get("source_transformations", [])),
            "Unsupported compiler source transformation in reference identity audit")
    selectors = {(s.source, frozenset(s.fields)): role
                 for role in spec.roles for s in role.reference}
    paths = {s["id"]: Path(s["access"]) for s in ir["sources"]}
    cache = {}
    observed = {str(s) for s in graph.subjects() if isinstance(s, URIRef)}
    require(not any(isinstance(s, BNode) for s in graph.subjects()),
            "Reference blank-node subjects are unsupported")
    edges = set()
    for tm in ir["triples_maps"]:
        source = tm["logical_source"]
        subject = tm["subject_map"]
        fields = frozenset(VARIABLE.findall(subject.get("template", "")))
        role = selectors.get((source, fields))
        require(role is not None, f"No declared reference role for {source}, {sorted(fields)}")
        if source not in cache:
            _, cache[source] = records(paths[source])
        for row in cache[source]:
            key = key_for(role, row)
            require(key in source_ids, f"Prepared row has no matching original entity: {key!r}")
            iri = subject_iri(subject, row)
            require(iri in observed, f"Rendered reference subject not in graph: {iri}")
            edges.add((iri, key))
    require({iri for iri, _ in edges} == observed,
            "Not all observed reference subjects have declared correspondence")
    return edges


def correspondence_summary(source_ids, edges):
    """Preserve many-to-many evidence; never force duplicate IDs into a bijection."""
    by_source, by_iri = defaultdict(set), defaultdict(set)
    for iri, source_id in edges:
        require(source_id in source_ids, "Correspondence outside source inventory")
        by_source[source_id].add(iri)
        by_iri[iri].add(source_id)
    return {
        "source_entities": len(source_ids),
        "represented_source_entities": len(by_source),
        "reference_subjects": len(by_iri),
        "correspondence_pairs": len(edges),
        "unrepresented_source_entities": sorted(source_ids - by_source.keys()),
        "duplicate_source_entities": [
            {"source_id": key, "iris": sorted(iris)}
            for key, iris in sorted(by_source.items()) if len(iris) > 1],
        "colliding_subjects": [
            {"iri": iri, "source_ids": sorted(keys)}
            for iri, keys in sorted(by_iri.items()) if len(keys) > 1],
    }


def audit_compact_reference(root: Path, out: Path):
    root, out = Path(root).resolve(), Path(out).resolve()
    case = root / CASE
    require(not out.exists() and not out.is_relative_to(case),
            "Use a fresh audit output outside the source fixture")
    spec_path = case / "identity_roles.json"
    spec = load_manifest(spec_path, IdentitySpec)
    require((spec.dataset_id, spec.dataset_version) == ("gtfs_madrid_compact", "rc1"),
            "Unexpected source identity spec")
    sampling = json.loads((case / "sampling_report.json").read_text(encoding="utf-8"))
    for name, digest in sampling["selected_sha256"].items():
        require(sha256_file(checked_file(case / "InputData", name)) == digest,
                f"Source snapshot differs: {name}")
    provenance = json.loads((case / "reference_provenance.json").read_text(encoding="utf-8"))
    graph_path = case / "reference_build/materialized.ttl"
    mapping = case / "reference_mapping.csv"
    prep = case / "source_preparation.json"
    for path, field in [(graph_path, "graph_sha256"), (mapping, "executable_mapping_sha256"),
                        (prep, "source_preparation_sha256"),
                        (case / "sampling_report.json", "sampling_report_sha256")]:
        require(sha256_file(path) == provenance[field], f"Reference provenance differs: {path.name}")
    source_ids = inventory(spec, case / "InputData")
    graph = Graph().parse(graph_path, format="turtle")
    require(len(graph) == provenance["triples"], "Reference graph size differs from provenance")
    with tempfile.TemporaryDirectory(prefix="kgc-identity-") as temp:
        result = compile_reference(case, mapping, Path(temp) / "work", retain_ir=True)
        ir = json.loads(Path(result["ir_path"]).read_text(encoding="utf-8"))
        edges = reference_edges(spec, ir, source_ids, graph)
    summary = correspondence_summary(source_ids, edges)
    out.mkdir(parents=True)
    payload = {
        "dataset_id": spec.dataset_id, "dataset_version": spec.dataset_version,
        "identity_spec_sha256": sha256_file(spec_path),
        "reference_graph_sha256": provenance["graph_sha256"],
        "reference_mapping_sha256": provenance["executable_mapping_sha256"],
        "source_sha256": sampling["selected_sha256"],
        "reference_preparation_sha256": provenance["source_preparation_sha256"],
        "roles": {r.id: sum(key[0] == r.id for key in source_ids) for r in spec.roles},
        **summary,
        "scope": "Reference subject correspondence only; no candidate alignment or metric scores.",
    }
    for name, value in (
        ("summary.json", payload),
        ("source_inventory.json", sorted(source_ids)),
        ("reference_correspondence.json", [{"iri": iri, "source_id": key}
                                          for iri, key in sorted(edges)]),
    ):
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8", newline="\n")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit_compact_reference(args.root, args.out), indent=2))


if __name__ == "__main__":
    main()
