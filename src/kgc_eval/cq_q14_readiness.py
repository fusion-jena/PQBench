"""Q14 ordered source-answer baseline and mapped-sequence readiness audit.

The source oracle reads only original GTFS CSV and annotations. A separate
candidate provenance audit proves that the ordered source stop_sequence
corresponds to a documented normalized integer column in the candidate RDF.
This is a readiness checkpoint, not a completed Q14 SPARQL implementation.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path

from kgc_eval import cq_multihop_rows as multihop
from kgc_eval import cq_prepared_identity as identity
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_q10_duration as duration
from kgc_eval import cq_shared as shared

ANNOTATIONS = multihop.ANNOTATIONS
MAPPING = multihop.MAPPING
PREFIXES = multihop.PREFIXES
MANIFEST = multihop.MANIFEST
SOURCE = multihop.SOURCE
PREPARED = multihop.PREPARED
OUTPUT = Path("reports/cq_unified/Q14_readiness")


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise identity.PreparationIdentityError(reason)


def source_order_key(row: tuple, select: list[str]) -> tuple[str, int]:
    """Sort on original trip identity and *numeric* sequence, not lexical URI."""
    trip = row[select.index("trip")]
    seq = row[select.index("sequence")]
    require(isinstance(trip, tuple) and len(trip) == 1,
            "Source trip identity must have one original key")
    if seq == "":
        # The versioned manifest + Q10 oracle separately verify that this
        # missing value is a unique, strictly earliest initial event.
        number = 0
    else:
        number = duration.integer_sequence(str(seq))
    return trip[0], number


def numeric_sequence_key(row: tuple, select: list[str]) -> int:
    """Global Q14 ordering key; equal numeric sequences are genuine ties."""
    sequence = row[select.index("sequence")]
    return 0 if sequence == "" else duration.integer_sequence(str(sequence))


def ordered_source_answers(
    annotation: dict, root: Path, manifest: Path
) -> tuple[list[tuple], dict]:
    require(annotation["answer"]["kind"] == "rows"
            and annotation["answer"]["distinct"] is False,
            "Q14 readiness requires source-grounded multiset rows")
    order = annotation["answer"].get("order_by")
    reviewed_global = (
        order == [{"by": "sequence", "direction": "asc"}]
        and annotation["answer"].get("ties_unordered") is True
    )
    legacy_trip = order == [
        {"by": "trip", "direction": "asc"},
        {"by": "sequence", "direction": "asc"},
    ]
    require(reviewed_global or legacy_trip,
            "Unsupported Q14 source ordering policy")
    require(annotation["answer"]["select"] == [
        "stop_time", "trip", "route", "stop", "sequence", "arrival", "departure"
    ], "Unexpected Q14 selected source values")
    req = provenance.requirements(annotation, {})
    gold, _, trace = provenance.source_oracle(annotation, req, root, {})
    require(gold, "Missing original source answers")
    # Validate all reversible sequence imputations against the *original*
    # source before using a zero solely as a sort key. The value in every
    # answer row remains the original empty string.
    _, evidence = duration.source_oracle(
        duration.annotation(duration.ANNOTATIONS), root, manifest)
    ordered = sorted(
        gold,
        key=(lambda row: numeric_sequence_key(row, annotation["answer"]["select"]))
            if reviewed_global
            else (lambda row: source_order_key(row, annotation["answer"]["select"])),
    )
    idx_seq = annotation["answer"]["select"].index("sequence")
    missing = sum(row[idx_seq] == "" for row in ordered)
    require(missing == evidence["imputation_count"],
            "Annotated source missing sequences diverge from validated imputations")
    keys = [source_order_key(row, annotation["answer"]["select"]) for row in ordered]
    require(len(keys) == len(set(keys)),
            "Duplicate (trip, sequence) source identities cannot be aligned")
    if reviewed_global:
        numeric = [numeric_sequence_key(row, annotation["answer"]["select"])
                   for row in ordered]
        require(numeric == sorted(numeric),
                "Source gold not sorted globally by numeric stop sequence")
    return ordered, {
        "status": "source_order_confirmed_provisionally",
        "source_answer_count": len(ordered),
        "distinct_source_answer_count": len(set(ordered)),
        "missing_original_sequence_values": missing,
        "justified_missing_initial_sequences": evidence["imputation_count"],
        "sort_key": (
            ["global source stop_sequence numerically ascending; original blanks treated as zero only for ordering"]
            if reviewed_global else
            ["original trip_id lexically ascending",
             "source stop_sequence numerically ascending, with validated initial missing value as 0 solely for ordering"]
        ),
        "ties_unordered": reviewed_global,
        "raw_missing_sequence_remains_empty_in_answer": True,
        "source_trace": trace,
        "independent_of_candidate_mapping_and_rdf": True,
    }


def candidate_sequence_proof(
    annotation: dict, mapping: Path, prefixes: Path,
    manifest: Path, root: Path, prepared: Path,
) -> tuple[dict, dict]:
    """Identify mapped RDF numeric value without assuming a GTFS predicate IRI."""
    op = identity.declared_normalization(manifest, "stop_times.csv")
    require(op["column"] == "stop_sequence",
            "Source sequence column differs from declared preparation")
    req = provenance.requirements(annotation, {})
    mappings = shared.mapping_rows(mapping)
    registry = shared.rdf_prefixes(prefixes)
    representation = provenance.catalog(
        mappings, registry, provenance.load_lineage(manifest))
    roles = provenance.find_role_nodes(
        req, representation, provenance.load_identity_preparations(manifest))
    stop_name = "stop_time"
    require(stop_name in roles, "Cannot identify mapped StopTime source role")
    node = representation["nodes"][roles[stop_name]]
    rows = [
        row for row in node["direct_rows"]
        if shared.data_reference(row) ==
        ("stop_times.csv", op["integer_column"])
        and not row["Join"].strip() and not row["Function Name"].strip()
        and not row["Related Entity Class"].strip()
    ]
    require(len(rows) == 1,
            "Missing or ambiguous mapped normalized sequence RDF value")
    row = rows[0]
    dtype = shared.rdf_iri(row["Datatype"], registry)
    require(dtype in {
        "http://www.w3.org/2001/XMLSchema#integer",
        "http://www.w3.org/2001/XMLSchema#nonNegativeInteger",
        "http://www.w3.org/2001/XMLSchema#decimal",
    }, "Prepared stop sequence is not mapped with a compatible numeric datatype")
    lookup, aligned = identity.original_to_prepared_identity_lookup(
        Path(root) / "stop_times.csv",
        Path(prepared) / Path(op["output"]).name,
        template=node["template"], identity_columns=["trip_id", "stop_sequence"],
        manifest=manifest,
    )
    _, evidence = duration.source_oracle(
        duration.annotation(duration.ANNOTATIONS), root, manifest)
    require(aligned["source_rows_with_missing_original_sequence"] == evidence["imputation_count"],
            "Prepared sequence gaps diverge from validated source imputations")
    return {
        "status": "mapping_provenance_witnessed",
        "source_column": op["column"],
        "prepared_integer_column": op["integer_column"],
        "prepared_iri_column": op["iri_column"],
        "rdf_predicate": shared.rdf_iri(row["Ontology Property"], registry),
        "rdf_datatype": dtype,
        "rdf_role_class": shared.rdf_iri(row["Entity Class"], registry),
        "rdf_subject_template": node["template"],
        "mapping_line": row["_line"],
        "source_identity_alignment": aligned,
        "source_to_rdf_normalization_is_reversible_for_fixture": True,
        "normalization_approval": op.get("missing_policy", {}).get("approval"),
        "candidate_value_inverse_not_yet_executed": True,
    }, lookup


def run(*, annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        prefixes: Path = PREFIXES, manifest: Path = MANIFEST,
        source_root: Path = SOURCE, prepared_root: Path = PREPARED,
        out_dir: Path = OUTPUT) -> dict:
    q = multihop.get_annotation(annotations, "Q14")
    source_gold, source_report = ordered_source_answers(
        q, source_root, manifest)
    candidate_report, lookup = candidate_sequence_proof(
        q, mapping, prefixes, manifest, source_root, prepared_root)
    result = {
        "cq_id": "Q14",
        "status": "ready_for_ordered_value_queryir",
        "is_completed_cq": False,
        "annotation_status": q["status"],
        "source_answer_count": len(source_gold),
        "source_report": source_report,
        "candidate_preparation_proof": candidate_report,
        "required_next_steps": [
            "Extend generic value resolution to mapping-declared prepared columns",
            "Verify inverse source sequence projection, including blanks",
            "Define source-aligned order comparator independent of candidate IRI lexical order",
            "Generate and execute mapped SPARQL and compare ordered results",
        ],
    }
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "01_ordered_source_answers.json").write_text(
        json.dumps([
            [list(v) if isinstance(v, tuple) else str(v) for v in row]
            for row in source_gold
        ], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "02_prepared_stop_time_identity_lookup.json").write_text(
        json.dumps({iri: list(value) for iri, value in sorted(lookup.items())},
                   indent=2) + "\n", encoding="utf-8",
    )
    (out_dir / "03_readiness.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, default=OUTPUT)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--source-root", type=Path, default=SOURCE)
    p.add_argument("--prepared-root", type=Path, default=PREPARED)
    args = p.parse_args()
    result = run(out_dir=args.out_dir, mapping=args.mapping,
                 source_root=args.source_root, prepared_root=args.prepared_root)
    print(json.dumps({
        "status": result["status"],
        "source_answer_count": result["source_answer_count"],
        "missing_sequence_values": result["source_report"]["missing_original_sequence_values"],
        "mapped_value": result["candidate_preparation_proof"]["rdf_predicate"],
        "out_dir": str(args.out_dir),
    }, indent=2))


if __name__ == "__main__":
    main()
