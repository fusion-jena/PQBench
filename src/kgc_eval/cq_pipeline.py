"""Unified CQ-to-SPARQL experiment entry point.

Both supported CQ fragments use cq_shared for mapping IO, query IR, SPARQL
rendering, execution, normalization, and comparison. Their planners remain
restricted and explicit until provenance-path resolution is generalized.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from kgc_eval import cq_mapping_composer as q1
from kgc_eval import cq_q7_multisource as q7
from kgc_eval import cq_provenance as provenance
from kgc_eval import cq_q11_service as q11_service
from kgc_eval import cq_q10_duration as q10_duration
from kgc_eval import cq_scalar_count as scalar_count
from kgc_eval import cq_filtered_rows as filtered_rows
from kgc_eval import cq_optional_rows as optional_rows
from kgc_eval import cq_left_join as left_join
from kgc_eval import cq_multihop_rows as multihop_rows
from kgc_eval import cq_ordered_rows as ordered_rows
from kgc_eval import cq_grouped_count as grouped_count
from kgc_eval import cq_frequency_windows as frequency_windows
from kgc_eval import cq_recurring_weekday as recurring_weekday
from kgc_eval import cq_month_exceptions as month_exceptions
from kgc_eval import cq_joined_filters as joined_filters


def defaults(cq_id: str) -> dict:
    """Repository fixture paths; not a general discovery or evaluation oracle."""
    if cq_id in {"Q09", "Q13"}:
        case = Path("datasets/gtfs_compact")
        return {"mapping": case / "reference_mapping.csv", "source_root": case / "InputData",
                "prefixes": case / "Ontologies/ontology_complete.ttl",
                "graph": case / "reference_build/materialized.ttl", "manifest": None}
    if cq_id == "Q01":
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": case / "reference_mapping.csv",
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": case / "reference_build/materialized.ttl",
            "manifest": None,
        }
    if cq_id == "Q07":
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": case / "source_preparation.json",
        }
    if cq_id in {"Q02", "Q03", "Q04", "Q05"}:
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": None,
        }
    if cq_id == "Q06":
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": None,
        }
    if cq_id in {"Q08", "Q12", "Q14", "Q16", "Q17", "Q18"}:
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": case / "source_preparation.json",
        }
    if cq_id == "Q10":
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": case / "source_preparation.json",
        }
    if cq_id == "Q11":
        case = Path("datasets/gtfs_compact")
        return {
            "mapping": Path("datasets/gtfs_compact/reference_mapping.csv"),
            "source_root": case / "InputData",
            "prefixes": case / "Ontologies/ontology_complete.ttl",
            "graph": Path("datasets/gtfs_compact/reference_build/materialized.ttl"),
            "manifest": None,
        }
    raise ValueError(f"Unsupported CQ fragment {cq_id!r}; currently supported: Q01, Q02, Q03, Q04, Q05, Q06, Q07, Q08, Q10, Q11, Q12, Q14, Q16, Q17, Q18")


def run(*, cq_id: str, annotations: Path,
        mapping: Path | None = None, source_root: Path | None = None,
        prefixes: Path | None = None, graph: Path | None = None,
        manifest: Path | None = None, parameters: dict | None = None,
        output: Path | None = None, engine: str = "legacy",
        execution_backend: str = "indexed", sparql_timeout: int = 60,
        check_indexed_parity: bool = False,
        diagnose_identities: bool = False,
        prepared_root: Path | None = None, gold_manifest: Path | None = None) -> dict:
    config = defaults(cq_id)
    config.update({key: value for key, value in {
        "mapping": mapping, "source_root": source_root,
        "prefixes": prefixes, "graph": graph, "manifest": manifest,
    }.items() if value is not None})
    parameters = parameters or {}
    output = output or Path("reports/cq_unified") / cq_id
    if engine not in {"legacy", "provenance"}:
        raise ValueError("Supported CQ engines: legacy, provenance")
    if diagnose_identities and cq_id != "Q10":
        raise ValueError("Trip identity diagnostics currently apply only to Q10")
    if engine == "provenance":
        if cq_id in {"Q09", "Q13"}:
            if execution_backend != "sparql" or check_indexed_parity or diagnose_identities:
                raise ValueError("Joined-filter CQs require the shared SPARQL backend")
            return joined_filters.run(cq_id=cq_id, annotations=annotations,
                mapping=config["mapping"], source_root=config["source_root"],
                prefixes=config["prefixes"], graph=config["graph"],
                manifest=config["manifest"], parameters=parameters,
                out_dir=output, timeout=sparql_timeout)
        if cq_id == "Q16":
            if execution_backend != "sparql":
                raise ValueError("Q16 requires the shared SPARQL backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError("Q16 does not support indexed or identity diagnostics")
            if not parameters:
                parameters = {"month": "2017-08"}
            if set(parameters) != {"month"}:
                raise ValueError("Q16 accepts only month=YYYY-MM")
            return month_exceptions.run(
                annotations=annotations, mapping=config["mapping"],
                source_root=config["source_root"], prefixes=config["prefixes"],
                manifest=config["manifest"], graph=config["graph"],
                month=parameters["month"], out_dir=output,
                timeout=sparql_timeout)
        if cq_id == "Q18":
            if execution_backend != "sparql":
                raise ValueError("Q18 requires the shared SPARQL backend")
            if parameters or check_indexed_parity or diagnose_identities:
                raise ValueError("Q18 does not accept runtime parameters or indexed diagnostics")
            return recurring_weekday.run(
                annotations=annotations, mapping=config["mapping"],
                source_root=config["source_root"], prefixes=config["prefixes"],
                manifest=config["manifest"], graph=config["graph"],
                out_dir=output, timeout=sparql_timeout)
        if cq_id == "Q17":
            if execution_backend != "sparql":
                raise ValueError("Q17 requires the shared SPARQL backend")
            if parameters or check_indexed_parity or diagnose_identities:
                raise ValueError("Q17 does not support parameters or indexed diagnostics")
            return frequency_windows.run(
                annotations=annotations, mapping=config["mapping"],
                source_root=config["source_root"], prefixes=config["prefixes"],
                manifest=config["manifest"], graph=config["graph"],
                out_dir=output, timeout=sparql_timeout,
                prepared_root=prepared_root or multihop_rows.PREPARED)
        if cq_id == "Q12":
            if execution_backend != "sparql":
                raise ValueError("Q12 requires the shared SPARQL backend")
            if parameters or check_indexed_parity or diagnose_identities:
                raise ValueError("Q12 does not support parameters or indexed diagnostics")
            return grouped_count.run(
                annotations=annotations, mapping=config["mapping"],
                source_root=config["source_root"], prefixes=config["prefixes"],
                manifest=config["manifest"], graph=config["graph"],
                out_dir=output, timeout=sparql_timeout)
        if cq_id == "Q14":
            if execution_backend != "sparql":
                raise ValueError("Q14 requires the shared SPARQL backend")
            if parameters or check_indexed_parity or diagnose_identities:
                raise ValueError("Q14 does not take parameters or indexed diagnostics")
            if config["manifest"] is None:
                raise ValueError("Q14 requires source-preparation provenance")
            return ordered_rows.run(
                annotations=annotations, mapping=config["mapping"],
                source_root=config["source_root"], prefixes=config["prefixes"],
                manifest=config["manifest"], graph=config["graph"],
                out_dir=output, timeout=sparql_timeout,
                prepared_root=prepared_root or multihop_rows.PREPARED, gold_manifest=gold_manifest)
        if cq_id == "Q08":
            if execution_backend != "sparql":
                raise ValueError("Q08 requires the shared SPARQL backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError("Q08 has no indexed or trip-identity diagnostic")
            if parameters:
                raise ValueError("Q08 does not accept runtime parameters")
            if config["manifest"] is None:
                raise ValueError("Q08 requires a source-preparation manifest")
            return multihop_rows.run(
                cq_id=cq_id, annotations=annotations,
                mapping=config["mapping"], source_root=config["source_root"],
                prefixes=config["prefixes"], graph=config["graph"],
                manifest=config["manifest"], out_dir=output,
                timeout=sparql_timeout,
                prepared_root=prepared_root or multihop_rows.PREPARED)
        if cq_id == "Q04":
            if execution_backend != "sparql":
                raise ValueError("Q04 requires the shared SPARQL backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError("Q04 has no indexed or trip identity diagnostics")
            if parameters:
                raise ValueError("Q04 does not accept runtime parameters")
            return left_join.run(
                annotations=annotations, mapping=config["mapping"],
                prefixes=config["prefixes"], source_root=config["source_root"],
                graph=config["graph"], out_dir=output,
                timeout=sparql_timeout)
        if cq_id == "Q03":
            if execution_backend != "sparql":
                raise ValueError("Q03 requires the shared SPARQL backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError("Q03 does not implement indexed or trip identity diagnostics")
            if not parameters:
                parameters = {"location_type_code": "1"}
            if set(parameters) != {"location_type_code"}:
                raise ValueError("Q03 accepts only location_type_code=VALUE")
            return optional_rows.run(
                annotations=annotations, mapping=config["mapping"],
                prefixes=config["prefixes"], source_root=config["source_root"],
                graph=config["graph"], params=parameters,
                out_dir=output, timeout=sparql_timeout)
        if cq_id in {"Q02", "Q05"}:
            if execution_backend != "sparql":
                raise ValueError(f"{cq_id} requires the shared SPARQL backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError(f"{cq_id} does not implement indexed or trip identity diagnostics")
            return filtered_rows.run(
                cq_id=cq_id, annotations=annotations,
                mapping=config["mapping"], prefixes=config["prefixes"],
                source_root=config["source_root"], graph=config["graph"],
                parameters=parameters, out_dir=output,
                timeout=sparql_timeout)
        if cq_id == "Q06":
            if execution_backend != "sparql":
                raise ValueError("Q06 uses the shared SPARQL execution backend")
            if check_indexed_parity or diagnose_identities:
                raise ValueError("Q06 has no indexed or trip identity diagnostics")
            return scalar_count.run(
                annotations=annotations, cq_id=cq_id,
                mapping=config["mapping"], source_root=config["source_root"],
                graph=config["graph"], prefixes=config["prefixes"],
                out_dir=output, parameters=parameters,
                timeout=sparql_timeout)
        if cq_id == "Q10":
            if parameters:
                raise ValueError("Q10 does not accept runtime parameters")
            if execution_backend != "sparql":
                raise ValueError("Q10 uses the SPARQL execution backend")
            if check_indexed_parity:
                raise ValueError("Q10 has no independent indexed regression evaluator")
            if config["manifest"] is None:
                raise ValueError("Q10 requires source-preparation provenance manifest")
            return q10_duration.run(
                annotations, config["mapping"], config["source_root"],
                config["manifest"], config["prefixes"], config["graph"],
                output, sparql_timeout, diagnose_identities, gold_manifest=gold_manifest)
        if cq_id == "Q11":
            if set(parameters) != {"query_date"}:
                raise ValueError("Q11 requires only --param query_date=YYYY-MM-DD")
            return q11_service.run(
                annotations, config["mapping"], config["source_root"],
                config["graph"], config["prefixes"], output,
                query_date=parameters["query_date"],
                execution_backend=execution_backend,
                sparql_timeout=sparql_timeout,
                check_indexed_parity=check_indexed_parity)
        if cq_id == "Q01" and parameters:
            raise ValueError("Q01 takes no parameters")
        if cq_id == "Q07" and (set(parameters) != {"route_id"}):
            raise ValueError("Q07 requires only --param route_id=VALUE")
        if cq_id == "Q07" and config["manifest"] is None:
            raise ValueError("Q07 requires a source preparation manifest")
        return provenance.run(
            annotations, cq_id, config["mapping"], config["source_root"],
            config["graph"], config["prefixes"], output,
            parameters=parameters, manifest=config["manifest"] if cq_id in {"Q01", "Q07"} else None,
        )
    if cq_id == "Q01":
        if parameters:
            raise ValueError("Q01 takes no parameters")
        if manifest is not None:
            raise ValueError("Q01 source preparation manifest is not supported")
        return q1.run(annotations, config["mapping"],
                      config["source_root"] / "shapes.csv",
                      config["prefixes"], config["graph"], output,
                      cq_id=cq_id)
    if cq_id == "Q07":
        if "route_id" not in parameters or len(parameters) != 1:
            raise ValueError("Q07 requires only --param route_id=VALUE")
        if config["manifest"] is None:
            raise ValueError("Q07 requires a source preparation manifest")
        return q7.run(annotations, config["mapping"], config["source_root"],
                      config["manifest"], config["prefixes"], config["graph"],
                      output, parameters["route_id"], cq_id=cq_id)
    if cq_id in {"Q02", "Q03", "Q04", "Q05", "Q06", "Q08", "Q09", "Q10", "Q11", "Q12", "Q13", "Q14", "Q16", "Q17", "Q18"}:
        raise ValueError(f"{cq_id} currently supports only --engine provenance")
    raise AssertionError("Unhandled CQ strategy")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cq-id", required=True, choices=["Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q07", "Q08", "Q09", "Q10", "Q11", "Q12", "Q13", "Q14", "Q16", "Q17", "Q18"])
    parser.add_argument("--engine", choices=["legacy", "provenance"], default="legacy",
                        help="Mapping resolution implementation; legacy remains the regression baseline")
    parser.add_argument("--execution-backend", choices=["indexed", "sparql"],
                        default="indexed", help="Q11 candidate-answer execution backend")
    parser.add_argument("--sparql-timeout", type=int, default=60)
    parser.add_argument("--check-indexed-parity", action="store_true",
                        help="Compare Q11 shared-SPARQL results with indexed regression evaluator")
    parser.add_argument("--diagnose-identities", action="store_true",
                        help="Q10: additionally compare qualifying source-aligned Trip identities")
    parser.add_argument("--param", action="append", default=[],
                        metavar="NAME=VALUE", help="CQ parameter; repeat for multiple parameters")
    parser.add_argument("--annotations", type=Path,
                        default=Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml"))
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--prefixes", type=Path)
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--gold-manifest", type=Path)
    parser.add_argument("--prepared-root", type=Path)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    params: dict[str, str] = {}
    for raw in args.param:
        if "=" not in raw:
            parser.error("--param must have the form NAME=VALUE")
        key, value = raw.split("=", 1)
        if not key or not value or key in params:
            parser.error("--param requires unique nonempty NAME=VALUE pairs")
        params[key] = value
    try:
        result = run(cq_id=args.cq_id, annotations=args.annotations,
                     mapping=args.mapping, source_root=args.source_root,
                     prefixes=args.prefixes, graph=args.graph,
                     manifest=args.manifest, parameters=params,
                     output=args.out_dir, engine=args.engine,
                     execution_backend=args.execution_backend,
                     sparql_timeout=args.sparql_timeout,
                     check_indexed_parity=args.check_indexed_parity,
                     diagnose_identities=args.diagnose_identities,
                     prepared_root=args.prepared_root, gold_manifest=args.gold_manifest)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
