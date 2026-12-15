"""Q10: count trips with first-to-last stop duration exceeding 1800 seconds.

The operator is explicitly supplied by Q10's annotation. Candidate vocabulary,
resource identity and predicates come from candidate BLINKG provenance. Source
gold is calculated from ORIGINAL stop_times.csv, independently of candidate RDF
and mapping. The documented 0-sequence imputation is checked, not guessed.

GTFS times are elapsed since service midnight, and can exceed 24:00:00.
This evaluator does not reuse the original gtfs-bench q10.rq: that query filters
departure time and does not implement trip duration.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import replace
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

import yaml

from kgc_eval import cq_nullable
from kgc_eval import cq_shared as ir
from kgc_eval import cq_provenance as provenance
from kgc_eval.cq_sparql_executor import execute_query_ir

TIME_RE = re.compile(r"^([0-9]{2,}):([0-5][0-9]):([0-5][0-9])$")
TIME_PATTERN = r"^[0-9]{2,}:[0-5][0-9]:[0-5][0-9]$"
ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
SOURCE = Path("datasets/gtfs_compact/InputData")
MANIFEST = Path("datasets/gtfs_compact/source_preparation.json")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")


class UnsupportedQ10(ValueError):
    """Missing, ambiguous, or information-losing mapping or source evidence."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise UnsupportedQ10(reason)


def read_csv(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def annotation(path: Path) -> dict:
    questions = yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]
    matching = [q for q in questions if q.get("id") == "Q10"]
    require(len(matching) == 1, "Exactly one Q10 annotation is required")
    q = matching[0]
    require(len(q["derivations"]) == 1 and
            q["derivations"][0]["method"] == "first_departure_to_last_arrival" and
            q["derivations"][0]["name"] == "trip_duration_seconds",
            "Unsupported Q10 derivation")
    require(q["answer"]["kind"] == "scalar" and
            q["answer"]["select"] == ["trip_count"] and
            q["answer"]["aggregate"] == [{
                "name": "trip_count", "function": "count_distinct", "of": "trip"
            }], "Q10 requires count_distinct trip scalar")
    require(q["conditions"] == [{
        "operator": "gt", "left": "trip_duration_seconds",
        "right": {"literal": 1800}
    }], "Q10 requires strict duration > 1800 seconds")
    require(q["source"]["tables"]["st"]["file"] == "stop_times.csv" and
            q["source"]["entity_roles"]["trip"]["identity_columns"] == ["trip_id"] and
            q["source"]["entity_roles"]["stop_time"]["identity_columns"] ==
            ["trip_id", "stop_sequence"], "Unsupported Q10 source roles")
    require(q.get("parameters") == {}, "Q10 must not accept runtime parameters")
    return q


def source_manifest(path: Path) -> dict:
    """Validate the explicit normalization and sequence-0 imputation contract."""
    declarations = json.loads(path.read_text(encoding="utf-8"))["operations"]
    items = [op for op in declarations
             if op.get("operation") == "normalize_integer" and
             Path(op.get("input", "")).name == "stop_times.csv"]
    require(len(items) == 1, "StopTime sequence provenance must be unambiguous")
    op = items[0]
    require(op.get("output") == "stop_times.csv" and
            op.get("column") == "stop_sequence" and
            op.get("integer_column") == "normalized_stop_sequence" and
            op.get("unique_key") == ["trip_id", "stop_sequence"],
            "Unsupported sequence normalization declaration")
    missing = op.get("missing_policy", {})
    require(missing.get("kind") == "unique_earliest_before_contiguous" and
            missing.get("group") == "trip_id" and
            missing.get("order_column") == "arrival_time" and
            missing.get("fill") == "0.0" and
            missing.get("approval") == "TENTATIVELY_ACCEPTED_REVERSIBLE",
            "Q10 requires the existing reversible, tentatively accepted imputation")
    return op


def integer_sequence(value: str) -> int:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise UnsupportedQ10(f"Invalid stop sequence {value!r}") from exc
    require(number.is_finite() and number >= 0 and number == number.to_integral_value(),
            f"Stop sequence is not a nonnegative integer: {value!r}")
    return int(number)


def elapsed_seconds(value: str) -> int:
    matched = TIME_RE.fullmatch(value)
    require(matched is not None, f"Invalid GTFS elapsed time: {value!r}")
    hours, minutes, seconds = map(int, matched.groups())
    return hours * 3600 + minutes * 60 + seconds


def source_oracle(q: dict, source_root: Path, manifest: Path) -> tuple[list[tuple], dict]:
    """Compute gold from raw CSV only; never consult candidate mappings or RDF."""
    source_manifest(manifest)
    rows = read_csv(source_root / "stop_times.csv")
    grouped: dict[str, list[tuple[int | None, dict[str, str]]]] = defaultdict(list)
    for row in rows:
        require(bool(row.get("trip_id")), "StopTime without source trip_id")
        seq = row.get("stop_sequence", "").strip()
        grouped[row["trip_id"]].append(
            (integer_sequence(seq) if seq else None, row))
    matched, imputations, durations = [], [], {}
    for trip_id, stops in grouped.items():
        given = [(index, record) for index, record in stops if index is not None]
        missing = [record for index, record in stops if index is None]
        require(len(missing) <= 1, f"Multiple missing sequences for {trip_id}")
        if missing:
            require(bool(given), f"No known stop sequence for {trip_id}")
            nums = sorted(index for index, _ in given)
            require(nums == list(range(1, len(given) + 1)),
                    f"Cannot justify first stop imputation for {trip_id}")
            first_arrival = elapsed_seconds(missing[0]["arrival_time"])
            require(all(first_arrival < elapsed_seconds(row["arrival_time"])
                        for _, row in given),
                    f"Missing first stop is not strictly earliest for {trip_id}")
            stops = [(0 if index is None else index, row)
                     for index, row in stops]
            imputations.append(trip_id)
        indices = [index for index, _ in stops]
        require(len(indices) == len(set(indices)),
                f"Duplicate sequence in source trip {trip_id}")
        first = min(stops, key=lambda item: item[0])[1]
        last = max(stops, key=lambda item: item[0])[1]
        start = elapsed_seconds(first["departure_time"])
        end = elapsed_seconds(last["arrival_time"])
        require(end >= start, f"Negative first-to-last elapsed duration for {trip_id}")
        duration = end - start
        durations[trip_id] = duration
        if duration > 1800:
            matched.append(trip_id)
    count = len(matched)
    return [(Decimal(count),)], {
        "operator": "first_departure_to_last_arrival",
        "trip_count": len(grouped),
        "qualifying_trip_count": count,
        "qualifying_trip_ids": sorted(matched),
        "imputation_count": len(imputations),
        "imputed_trip_examples": sorted(imputations)[:5],
        "threshold_seconds": 1800,
        "boundary_exactly_1800": sum(x == 1800 for x in durations.values()),
        "elapsed_time_rule": "HH may be >=24; times represent seconds since GTFS service midnight",
        "source_evidence": "original stop_times.csv + independently checked declared sequence normalization",
    }


def build_provenance_plan(q: dict, mapping: Path, prefixes: Path, manifest: Path,
                          source_root: Path | None = None, graph: Path | None = None) -> dict:
    """Discover a single source-key-justified StopTime-to-Trip RDF path."""
    rows = ir.mapping_rows(mapping)
    direct = any(ir.data_reference(row) == ("stop_times.csv", "stop_sequence")
                 and row.get("Ontology Property") and not row.get("Join") for row in rows)
    sequence_column = "stop_sequence" if direct else "normalized_stop_sequence"
    if not direct:
        source_manifest(manifest)
    vocab = ir.rdf_prefixes(prefixes)
    attr_specs = {
        "sequence": (sequence_column, "stop_sequence"),
        "arrival": ("arrival_time", "arrival_time"),
        "departure": ("departure_time", "departure_time"),
    }
    # Either direction is acceptable if and only if the source-key equality
    # proves the StopTime/Trip relationship. The ontology predicate has no
    # built-in directional meaning to this planner.
    candidates = []
    for row in rows:
        if not row.get("Join", "").strip() or not row.get("Related Entity Class", "").strip():
            continue
        source = ir.data_reference(row)
        if source not in {("stop_times.csv", "trip_id"), ("trips.csv", "trip_id")}:
            continue
        try:
            joins = provenance.join_conditions(row["Join"], {})
        except (ValueError, provenance.MatchingFailure):
            continue
        if len(joins) != 1:
            continue
        join = joins[0]
        if {join["child_source"], join["parent_source"]} != {"stop_times.csv", "trips.csv"}:
            continue
        if join["child"] != "trip_id" or join["parent"] != "trip_id":
            continue
        direction = ("stop_time_to_trip" if source[0] == "stop_times.csv"
                     else "trip_to_stop_time")
        if join["child_source"] != source[0]:
            continue
        candidates.append((row, direction))
    require(len(candidates) == 1,
            "Expected one source-key-justified StopTime/Trip relation")
    link, direction = candidates[0]
    trip_class = (link["Related Entity Class"] if direction == "stop_time_to_trip"
                  else link["Entity Class"])
    stop_cls = (link["Entity Class"] if direction == "stop_time_to_trip"
                else link["Related Entity Class"])
    trip_candidates = [
        row for row in rows
        if ir.data_reference(row) == ("trips.csv", "trip_id") and
        not row.get("Join", "").strip() and
        row.get("Entity Class") == trip_class and
        row.get("Subject Generation", "").strip() and
        not row.get("Function Name", "").strip()
    ]
    trip_templates = {row["Subject Generation"] for row in trip_candidates}
    require(len(trip_templates) == 1,
            "Missing or ambiguous source-key-aligned target Trip IRI template")
    stop_candidates = [
        row for row in rows
        if ir.data_reference(row) == ("stop_times.csv", sequence_column) and
        not row.get("Join", "").strip() and
        row.get("Entity Class") == stop_cls and
        row.get("Subject Generation", "").strip()
    ]
    stop_templates = {row["Subject Generation"] for row in stop_candidates}
    require(len(stop_templates) == 1,
            "Missing or ambiguous StopTime identity template")
    template = next(iter(stop_templates))
    if direction == "stop_time_to_trip":
        require(link["Subject Generation"] == template,
                "StopTime link uses an incompatible identity template")
    else:
        require(link["Subject Generation"] == next(iter(trip_templates)),
                "Trip link uses an incompatible identity template")
    key_mode = "prepared" if not direct else "exact"
    records = None
    if direct and set(ir.TEMPLATE.findall(template)) != {"trip_id", "stop_sequence"}:
        require(source_root is not None, "Direct StopTime alternative key requires original source snapshot")
        records = read_csv(Path(source_root) / "stop_times.csv")
        keys = ["trip_id", "stop_sequence"]
        columns = ir.TEMPLATE.findall(template)
        require(ir.verified_alternative_key(records, columns, keys),
                "Direct StopTime identity requires original composite key or verified alternative key")
        ir.alternative_key_iri_lookup(records, template, keys)
        key_mode = ("verified_candidate_superkey"
                    if ir.verified_superkey(records, columns, keys)
                    else "verified_candidate_alternative_key")
    attrs = {}
    for role, (source_col, original_col) in attr_specs.items():
        applicable = [
            row for row in rows if ir.data_reference(row) ==
            ("stop_times.csv", source_col) and
            not row.get("Join", "").strip() and
            row["Subject Generation"] == template and
            row["Entity Class"] == stop_cls
        ]
        require(len(applicable) == 1,
                f"Missing or ambiguous mapped StopTime {role}")
        row = applicable[0]
        require(not any(row.get(k, "").strip() for k in ("Function Name", "Function Output", "Related Entity Class", "Language Annotations"))
                and row.get("Object Term Type", "").strip() in {"", "rr:Literal"},
                f"Unsupported transformed StopTime {role}")
        dtype = ir.rdf_iri(row["Datatype"], vocab) if row.get("Datatype") else ""
        if role == "sequence":
            require(dtype in {
                "http://www.w3.org/2001/XMLSchema#integer",
                "http://www.w3.org/2001/XMLSchema#nonNegativeInteger",
            } | ({"", "http://www.w3.org/2001/XMLSchema#string",
                   "http://www.w3.org/2001/XMLSchema#float", "http://www.w3.org/2001/XMLSchema#double",
                   "http://www.w3.org/2001/XMLSchema#decimal"} if direct else set()),
                    "Stop sequence requires a supported numeric or direct lexical RDF datatype")
        else:
            # The annotated operator interprets the RDF lexical form as
            # elapsed service time, not as the XML Schema time value space.
            # STR + the existing GTFS lexical regex govern actual answers.
            # A bad xsd:time assertion is still a validity/consistency error.
            require(dtype in {"", "http://www.w3.org/2001/XMLSchema#string",
                              "http://www.w3.org/2001/XMLSchema#time"},
                    "Q10 requires a direct lexical GTFS time representation")
        attrs[role] = {
            "source": original_col, "mapped_source": source_col,
            "predicate": ir.rdf_iri(row["Ontology Property"], vocab),
            "datatype": dtype, "mapping_line": row["_line"],
        }
    omission = None
    if direct and graph is not None and source_root is not None:
        sequence_row = next(row for row in rows if row["_line"] == attrs["sequence"]["mapping_line"])
        if records is None:
            records = read_csv(Path(source_root) / "stop_times.csv")
        omission = cq_nullable.blank_omission_evidence(sequence_row, rows, vocab, records, graph)
    return {
        "operator": "first_departure_to_last_arrival",
        "role": {"trip_class": ir.rdf_iri(trip_class, vocab),
                 "stop_class": ir.rdf_iri(stop_cls, vocab),
                 "stop_subject_template": template,
                 "trip_subject_template": next(iter(trip_templates))},
        "link": {"predicate": ir.rdf_iri(link["Ontology Property"], vocab),
                 "mapping_line": link["_line"],
                 "direction": direction,
                 "source_join": link["Join"]},
        "attributes": attrs,
        "blank_omission": omission,
        "source_preparation": ("direct raw sequence; verified absent literal represents blank" if omission else
                               "direct raw sequence; explicit blank only is interpreted as zero" if direct else
                               "declared normalize_integer with reversible sequence-0 imputation"),
        "direct_sequence": direct,
        "identity_key_mode": key_mode,
        "time_interpretation": "actual RDF lexical HH:MM:SS; elapsed since service midnight; no datatype repair",
        "limitations": [
            "Requires source-preserving time lexical values and normalized integer sequence",
            "Requires direct source-key-backed StopTime/Trip link",
            "No arbitrary derived/time transformation inference",
        ],
    }


def _scalar_time_seconds(name: str) -> ir.ScalarExpr:
    """Parse GTFS HH:MM:SS as seconds since service midnight, including HH>=24."""
    string = ir.ScalarCall("str", (ir.var(name),))
    colon = ir.literal(":")
    hours = ir.ScalarCall("integer", (ir.ScalarCall("strbefore", (string, colon)),))
    remaining = ir.ScalarCall("strafter", (string, colon))
    minutes = ir.ScalarCall("integer", (
        ir.ScalarCall("strbefore", (remaining, colon)),))
    seconds = ir.ScalarCall("integer", (
        ir.ScalarCall("strafter", (remaining, colon)),))
    return ir.Arithmetic(
        ir.Arithmetic(hours, "*", ir.IntegerConstant(3600)), "+",
        ir.Arithmetic(
            ir.Arithmetic(minutes, "*", ir.IntegerConstant(60)), "+", seconds))


def build_query_ir(plan: dict) -> ir.QueryIR:
    """Compile Q10's declared operator into reusable safe QueryIR primitives."""
    role = plan["role"]
    link = plan["link"]
    attrs = plan["attributes"]
    def edge(stop_name: str) -> ir.Triple:
        if link["direction"] == "stop_time_to_trip":
            return ir.Triple(ir.var(stop_name), ir.iri(link["predicate"]),
                             ir.var("trip"), mapping_line=link["mapping_line"])
        if link["direction"] == "trip_to_stop_time":
            return ir.Triple(ir.var("trip"), ir.iri(link["predicate"]),
                             ir.var(stop_name), mapping_line=link["mapping_line"])
        raise UnsupportedQ10("Unknown link direction")
    def value(stop_name: str, field: str, target: str) -> ir.Triple:
        item = attrs[field]
        return ir.Triple(ir.var(stop_name), ir.iri(item["predicate"]),
                         ir.var(target), mapping_line=item["mapping_line"])
    def type_of(name: str, cls: str) -> ir.Triple:
        return ir.Triple(ir.var(name), ir.rdf_type(), ir.iri(cls))
    # One grouped scan computes each trip's earliest and latest stop sequence.
    # Rejoining by the typed sequence avoids the O(n^2) pair enumeration and
    # correlated per-row NOT EXISTS evaluation of the previous query.
    direct = plan.get("direct_sequence", False)
    optional = bool(plan.get("blank_omission"))
    def sequence_term(name):
        term = ir.var(name)
        return cq_nullable.blank_if_unbound(term) if optional else term
    def numeric(name):
        return ir.ScalarCall("blank_as_zero_decimal", (sequence_term(name),))
    def valid(name):
        return ir.RegexFilter(ir.ScalarCall("str", (sequence_term(name),)), r"^(|[0-9]+([.]0+)?)$")
    group_sequence = value("anyStop", "sequence", "sequence")
    endpoints = [value("first", "sequence", "firstSequence" if direct else "minSequence"),
                 value("last", "sequence", "lastSequence" if direct else "maxSequence")]
    group = ir.GroupedSubquery(
        triples=(edge("anyStop"), type_of("anyStop", role["stop_class"]) if optional else group_sequence),
        optional_triples=(group_sequence,) if optional else (),
        group_by=("trip",),
        aggregates=(
            ir.GroupAggregate("minSequence", "min", "sequence", numeric("sequence") if direct else None),
            ir.GroupAggregate("maxSequence", "max", "sequence", numeric("sequence") if direct else None),
        ),
        regex_filters=(valid("sequence"),) if direct else (),
    )
    return ir.QueryIR(
        select=["trip_count"],
        subqueries=[group],
        triples=[
            type_of("trip", role["trip_class"]),
            edge("first"), edge("last"),
            type_of("first", role["stop_class"]),
            type_of("last", role["stop_class"]),
            *([] if optional else endpoints),
            value("first", "departure", "firstDeparture"),
            value("last", "arrival", "lastArrival"),
        ],
        optional_patterns=[ir.GraphPattern((t,)) for t in endpoints] if optional else [],
        regex_filters=[
            ir.RegexFilter(ir.ScalarCall("str", (ir.var("firstDeparture"),)), TIME_PATTERN),
            ir.RegexFilter(ir.ScalarCall("str", (ir.var("lastArrival"),)), TIME_PATTERN),
            *([valid("firstSequence"), valid("lastSequence")] if direct else []),
        ],
        calculations=[
            ir.ComputedBinding("startSeconds", _scalar_time_seconds("firstDeparture")),
            ir.ComputedBinding("endSeconds", _scalar_time_seconds("lastArrival")),
            ir.ComputedBinding("durationSeconds",
                               ir.Arithmetic(ir.var("endSeconds"), "-", ir.var("startSeconds"))),
        ],
        comparisons=[
            *([ir.Comparison(numeric("firstSequence"), "=", ir.var("minSequence")),
               ir.Comparison(numeric("lastSequence"), "=", ir.var("maxSequence"))] if direct else []),
            ir.Comparison(ir.var("durationSeconds"), ">", ir.IntegerConstant(1800)),
        ],
        aggregate=ir.Aggregate(output="trip_count", function="count",
                               operand="trip", distinct=True),
    )


def run(annotations: Path = ANNOTATIONS, mapping: Path = MAPPING,
        source_root: Path = SOURCE, manifest: Path = MANIFEST,
        prefixes: Path = PREFIXES, graph: Path = GRAPH,
        out_dir: Path = Path("reports/cq_unified/Q10"),
        timeout: int = 60, diagnose_identities: bool = False,
        gold_manifest: Path | None = None) -> dict:
    """Produce reproducible plan, SPARQL, source oracle, candidate and comparison."""
    q = annotation(Path(annotations))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, source_report = source_oracle(q, Path(source_root), Path(gold_manifest or manifest))
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps(source_report, indent=2) + "\n", encoding="utf-8")
    try:
        plan = build_provenance_plan(q, Path(mapping), Path(prefixes), Path(manifest),
                                     source_root=Path(source_root), graph=Path(graph))
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        tree = build_query_ir(plan)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(ir.to_report(tree), indent=2) + "\n", encoding="utf-8")
        sparql = ir.render_query(tree, comment="Q10 annotated trip duration and provenance-derived RDF")
        (out_dir / "03_generated_query.rq").write_text(sparql, encoding="utf-8")
        execution = execute_query_ir(Path(graph), tree, {}, timeout_seconds=timeout)
        if execution["status"] != "ok":
            result = {
                "status": execution["status"], "cq_id": "Q10",
                "reason": execution["reason"],
                "execution_backend": execution["backend"],
                "source_count": int(gold[0][0]),
            }
            (out_dir / "07_execution_diagnostics.json").write_text(
                json.dumps(execution, indent=2) + "\n", encoding="utf-8")
        else:
            candidate = execution["rows"]
            require(len(candidate) == 1 and len(candidate[0]) == 1,
                    "A scalar COUNT query must return one count")
            comparison = ir.compare_rows(gold, candidate, distinct=True)
            result = {
                "cq_id": "Q10",
                "status": comparison["status"],
                "source_count": int(gold[0][0]),
                "candidate_count": int(candidate[0][0]),
                "missing": [list(map(str, row)) for row in comparison["missing"]],
                "extra": [list(map(str, row)) for row in comparison["extra"]],
                "execution_backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
            (out_dir / "07_execution_diagnostics.json").write_text(
                json.dumps({"raw_count": execution["raw_count"],
                            "execution_backend": execution["backend"],
                            "timeout_seconds": timeout}, indent=2) + "\n",
                encoding="utf-8")
            if diagnose_identities:
                # Separate diagnostic, not a replacement for the scalar CQ score.
                # Candidate source identity alignment must be provable from the
                # candidate Trip IRI template; no ontology-name assumptions.
                try:
                    trip_records = read_csv(Path(source_root) / "trips.csv")
                    lookup = ir.role_iri_lookup(
                        trip_records, plan["role"]["trip_subject_template"],
                        ["trip_id"])
                    identity_ir = replace(
                        tree, select=["trip"], distinct=True, aggregate=None)
                    identity_exec = execute_query_ir(
                        Path(graph), identity_ir, {"trip": lookup},
                        timeout_seconds=timeout)
                    if identity_exec["status"] != "ok":
                        identity_report = {
                            "status": identity_exec["status"],
                            "reason": identity_exec["reason"],
                        }
                    else:
                        trip_gold = [
                            ((trip_id,),)
                            for trip_id in source_report["qualifying_trip_ids"]
                        ]
                        identity_result = ir.compare_rows(
                            trip_gold, identity_exec["rows"], distinct=True)
                        identity_report = {
                            "status": identity_result["status"],
                            "source_trip_count": len(trip_gold),
                            "candidate_trip_count": len(identity_exec["rows"]),
                            "missing": [
                                list(map(str, item)) for item in identity_result["missing"][:30]
                            ],
                            "extra": [
                                list(map(str, item)) for item in identity_result["extra"][:30]
                            ],
                            "execution_backend": identity_exec["backend"],
                        }
                except (OSError, ir.QueryPlanError) as exc:
                    identity_report = {"status": "unsupported", "reason": str(exc)}
                result["trip_identity_diagnostic"] = identity_report
                (out_dir / "08_trip_identity_diagnostics.json").write_text(
                    json.dumps(identity_report, indent=2) + "\n",
                    encoding="utf-8")
    except (UnsupportedQ10, ir.QueryPlanError, provenance.MatchingFailure) as exc:
        result = {
            "cq_id": "Q10", "status": "unsupported", "reason": str(exc),
            "source_count": int(gold[0][0]),
            "note": "Unsupported mapping is not a zero count or a failed benchmark CQ",
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=ANNOTATIONS)
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    parser.add_argument("--source-root", type=Path, default=SOURCE)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--prefixes", type=Path, default=PREFIXES)
    parser.add_argument("--graph", type=Path, default=GRAPH)
    parser.add_argument("--out-dir", type=Path, default=Path("reports/cq_unified/Q10"))
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--diagnose-identities", action="store_true",
                        help="Execute separate DISTINCT Trip SELECT for compensating-error diagnostics")
    args = parser.parse_args()
    result = run(args.annotations, args.mapping, args.source_root,
                 args.manifest, args.prefixes, args.graph,
                 args.out_dir, args.timeout, args.diagnose_identities)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
