"""Source-annotated filtered rows over arbitrary candidate BLINKG vocabularies.

Supported fragment:
- One annotated source table and one single-key identity role.
- AND of numeric gt, xsd:date gt, and lexical/code eq conditions.
- Mapping-derived direct data properties and enumIRI codebooks.
- Either a direct source identity carrier, or a one-hop source-key-equality
  relationship from an identity carrier to a value carrier.
- DISTINCT projected identities/values, without OPTIONAL or inferred edges.

The independent source oracle uses a versioned source-only type manifest.
Mapping-derived RDF types, properties, and IRI templates are never used to
calculate source truth. All failures are explicit (unsupported/timeout/error).
"""
from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
import csv
import json
from pathlib import Path

import yaml

from kgc_eval import cq_shared as shared
from kgc_eval import cq_provenance as provenance
from kgc_eval.cq_sparql_executor import execute_query_ir


ANNOTATIONS = Path("datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml")
SOURCE_SEMANTICS = Path("datasets/gtfs_compact/source_filter_semantics_v0_1.json")
MAPPING = Path("datasets/gtfs_compact/reference_mapping.csv")
PREFIXES = Path("datasets/gtfs_compact/Ontologies/ontology_complete.ttl")
SOURCE = Path("datasets/gtfs_compact/InputData")
GRAPH = Path("datasets/gtfs_compact/reference_build/materialized.ttl")
XSD = "http://www.w3.org/2001/XMLSchema#"
NUMERIC = {XSD + item for item in ("integer", "nonNegativeInteger", "decimal", "float", "double")}


class UnsupportedFilteredRows(ValueError):
    """Candidate or CQ is outside the explicitly supported filtered-row fragment."""


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise UnsupportedFilteredRows(reason)


def _projected_identity_role(q: dict) -> tuple[str, dict]:
    """Identify the one answer-level entity role; other roles may be contextual.

    In particular Q05 describes both a service and a calendar exception,
    but projects only the service. Annotation order is not identity semantics.
    """
    roles = q["source"]["entity_roles"]
    selected = [
        name for name in q["answer"]["select"] if name in roles
    ]
    require(len(selected) == 1,
            "This fragment requires exactly one projected entity identity role")
    name = selected[0]
    return name, roles[name]


def load_question(path: Path, cq_id: str) -> dict:
    matches = [
        q for q in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]
        if q.get("id") == cq_id
    ]
    require(len(matches) == 1, f"Expected exactly one annotation for {cq_id}")
    q = matches[0]
    require(q["answer"]["kind"] == "rows" and q["answer"].get("distinct") is True,
            "This fragment requires distinct projected rows")
    require(not q.get("derivations") and not q["source"].get("joins"),
            "This fragment cannot execute source joins or derived operators")
    require(not q["answer"].get("optional") and
            not q["answer"].get("order_by"),
            "OPTIONAL and ordering require other QueryIR fragments")
    tables = q["source"]["tables"]
    require(len(tables) == 1, "This fragment requires a single source table")
    file = next(iter(tables.values()))["file"]
    roles = q["source"]["entity_roles"]
    role, spec = _projected_identity_role(q)
    require(len(spec["identity_columns"]) == 1 and
            tables[spec["source"]]["file"] == file,
            "This fragment requires one source-column identity")
    require(set(q["answer"]["select"]) <=
            set(roles) | set(q["source"]["value_bindings"]),
            "Projection includes a non-source-backed field")
    require(role in q["answer"]["select"],
            "A projected source identity is required")
    for value in q["source"]["value_bindings"].values():
        require(tables[value["source"]]["file"] == file,
                "Value carrier differs from annotated single source")
    require(bool(q["conditions"]), "Missing row filter")
    for clause in q["conditions"]:
        require(clause["operator"] in {"gt", "eq"},
                "Only gt and eq conditions are supported")
        require(set(clause["right"]) <= {"parameter", "literal"} and
                len(clause["right"]) == 1,
                "Condition must contain one literal or parameter")
        a, column = clause["left"].split(".", 1)
        require(a in tables and column in tables[a]["columns"],
                "Condition column is absent from source annotation")
        if "parameter" in clause["right"]:
            require(clause["right"]["parameter"] in q["parameters"],
                    "Undeclared source filter parameter")
    return q


def load_semantics(path: Path, cq_id: str, q: dict, parameters: dict) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    require(config["status"] == "provisional_source_semantics_not_frozen_gold",
            "Source-only interpretation manifest must remain explicitly provisional")
    require(cq_id in config["scenarios"], "Missing registered source scenarios")
    require(set(parameters) == set(q["parameters"]) and
            all(str(x) for x in parameters.values()),
            "Missing or empty declared source filter parameters")
    file = next(iter(q["source"]["tables"].values()))["file"]
    for clause in q["conditions"]:
        _, column = clause["left"].split(".", 1)
        require(file + " " + column in config["source_types"],
                "Missing independent source datatype for filtered column")
    for label in q["answer"]["select"]:
        if label in q["source"]["value_bindings"]:
            column = q["source"]["value_bindings"][label]["column"]
            require(file + " " + column in config["source_types"],
                    "Missing independent source datatype for projected value")
    return config


def _coerce(raw, kind: str):
    if kind == "decimal":
        try:
            n = Decimal(str(raw))
        except (InvalidOperation, ValueError) as exc:
            raise UnsupportedFilteredRows(f"Invalid source numeric value {raw!r}") from exc
        require(n.is_finite(), "Nonfinite numeric comparison is unsupported")
        return n
    if kind == "iso_date":
        try:
            return date.fromisoformat(str(raw))
        except ValueError as exc:
            raise UnsupportedFilteredRows(f"Invalid ISO source date {raw!r}") from exc
    if kind == "source_code":
        return str(raw)
    raise UnsupportedFilteredRows(f"Unknown source-only type: {kind}")


def _source_context(q: dict) -> tuple[str, str, str, str]:
    alias, table = next(iter(q["source"]["tables"].items()))
    file = table["file"]
    role, spec = _projected_identity_role(q)
    return file, role, spec["identity_columns"][0], alias


def source_oracle(q: dict, source_root: Path, parameters: dict, config: dict
                  ) -> tuple[list[tuple], dict]:
    """Independent CSV oracle; no candidate mapping, prefixes or RDF is read."""
    file, role, key, _ = _source_context(q)
    kind = config["source_types"]
    with (Path(source_root) / file).open(newline="", encoding="utf-8-sig") as handle:
        records = list(csv.DictReader(handle))
    require(records and all(key in row for row in records),
            "Missing source records or source identity key")
    output = set()
    for record in records:
        require(bool(record[key]), "Blank source identity")
        keep = True
        for clause in q["conditions"]:
            _, column = clause["left"].split(".", 1)
            value = _coerce(record[column], kind[file + " " + column])
            right = clause["right"]
            rhs = right.get("literal") if "literal" in right else parameters[right["parameter"]]
            target = _coerce(rhs, kind[file + " " + column])
            if not ((value > target) if clause["operator"] == "gt"
                    else (value == target)):
                keep = False
                break
        if keep:
            row = []
            for name in q["answer"]["select"]:
                if name == role:
                    row.append((record[key],))
                else:
                    column = q["source"]["value_bindings"][name]["column"]
                    value = _coerce(record[column], kind[file + " " + column])
                    row.append(value.isoformat() if isinstance(value, date) else value)
            output.add(tuple(row))
    results = sorted(output, key=str)
    return results, {
        "source_file": file, "source_row_count": len(records),
        "distinct_answer_count": len(results),
        "parameter_values": parameters,
        "source_types": {column: value for column, value in kind.items()
                         if column.startswith(file + " ")},
        "independent_of_candidate_mapping_and_graph": True,
    }


def _find_direct(rows: list[dict], file: str, column: str, *,
                 subject_class: str | None = None,
                 template: str | None = None) -> list[dict]:
    return [
        row for row in rows
        if shared.data_reference(row) == (file, column)
        and not row["Join"].strip()
        and (not subject_class or row["Entity Class"] == subject_class)
        and (not template or row["Subject Generation"] == template)
        and row["Entity Class"].strip() and row["Subject Generation"].strip()
    ]


def build_plan(q: dict, mapping: Path, prefixes: Path,
               parameters: dict, config: dict) -> dict:
    """Resolve source value carriers and a single warranted identity path."""
    file, role, identity_col, _ = _source_context(q)
    rows = shared.mapping_rows(mapping)
    vocab = shared.rdf_prefixes(prefixes)
    required_cols = sorted({
        clause["left"].split(".", 1)[1] for clause in q["conditions"]
    } | {
        v["column"] for v in q["source"]["value_bindings"].values()
        if v["source"] in q["source"]["tables"]
    })
    # All filter/value columns must live on a single, coherent mapped record
    # carrier; never combine properties just because labels look related.
    carriers = []
    for row in rows:
        if shared.data_reference(row) != (file, required_cols[0]) or row["Join"].strip():
            continue
        cls, template = row["Entity Class"], row["Subject Generation"]
        if cls and template and all(
            len(_find_direct(rows, file, col, subject_class=cls, template=template)) == 1
            for col in required_cols
        ):
            carriers.append((cls, template))
    carriers = set(carriers)
    require(len(carriers) == 1, "Missing or ambiguous direct filter/value carrier")
    carrier_class, carrier_template = next(iter(carriers))
    values = {}
    for column in required_cols:
        row = _find_direct(rows, file, column, subject_class=carrier_class,
                           template=carrier_template)[0]
        function = row["Function Name"].strip()
        if shared.is_enum_function(function):
            function = "kgc:enumIRI"
        require(function in {"", "kgc:enumIRI"},
                "Unsupported transformation of filtered/projected source column")
        language = row["Language Annotations"].strip()
        datatype = (shared.rdf_iri(row["Datatype"], vocab)
                    if row["Datatype"].strip() else None)
        enum_codes = None
        if function == "kgc:enumIRI":
            try:
                enum_codes = shared.enum_codebook(
                    function, row["Function Output"],
                    datatype=row["Datatype"].strip(),
                    language=row["Language Annotations"].strip(),
                    term_type=(row.get("Object Term Type") or "").strip(),
                    join=row["Join"].strip())
            except shared.QueryPlanError as exc:
                raise UnsupportedFilteredRows(str(exc)) from exc
        else:
            require(not row["Related Entity Class"].strip() and
                    row.get("Object Term Type", "").strip() in {"", "rr:Literal"},
                    "Unsupported literal/object source property")
        source_type = config["source_types"][file + " " + column]
        require(not language or (source_type == "source_code" and datatype is None),
                "Only a source code can use a language-tagged lexical representation")
        if function != "kgc:enumIRI":
            if source_type == "decimal":
                require(datatype in NUMERIC,
                        "Decimal source requires a numeric RDF literal datatype")
            elif source_type == "iso_date":
                require(datatype in {None, XSD + "date", XSD + "string"},
                        "ISO dates require a date or lexical literal")
            elif source_type == "source_code":
                require(datatype in {None, XSD + "string", XSD + "integer", XSD + "nonNegativeInteger"},
                        "Unsupported RDF datatype for a source code")
        values[column] = {
            "predicate": shared.rdf_iri(row["Ontology Property"], vocab),
            "datatype": datatype, "language": language, "function": function,
            "guard": bool(language) or any(
                other["Subject Generation"] == carrier_template
                and other["Ontology Property"] == row["Ontology Property"]
                and shared.data_reference(other) != (file, column) for other in rows),
            "enum_codes": enum_codes, "mapping_line": row["_line"],
            "source_file": file, "source_column": column,
        }
    lexical_identity = None
    identity = [
        r for r in _find_direct(rows, file, identity_col,
                                subject_class=carrier_class, template=carrier_template)
        if not r["Function Name"].strip() and
        set(shared.TEMPLATE.findall(r["Subject Generation"])) == {identity_col}
    ]
    if identity:
        require(len(identity) == 1, "Ambiguous direct source identity")
        role_class, role_template = carrier_class, carrier_template
        relation = None
    else:
        # Bounded one-hop join: candidate mapping proves that the required
        # source identity corresponds to a distinct RDF resource. No guessing
        # from ontology term names or similarity of IRI paths is allowed.
        possible = []
        for link in rows:
            if not link["Join"].strip() or not link["Related Entity Class"].strip():
                continue
            try:
                joins = provenance.join_conditions(link["Join"], {})
            except (ValueError, provenance.MatchingFailure):
                continue
            matching = [
                c for c in joins
                if c["child"] == c["parent"] == identity_col
                and file in {c["child_source"], c["parent_source"]}
                and provenance.matching_join_condition(
                    joins, (c["child_source"], identity_col),
                    (c["parent_source"], identity_col))
            ]
            if len(matching) != 1:
                continue
            join = matching[0]
            # The child mapping subject must originate from the same source
            # as the join child; the parent mapping target has a source-key
            # IRI template, even if the source representation was unioned.
            subject_ref = shared.data_reference(link)
            if subject_ref != (join["child_source"], identity_col):
                continue
            if link["Entity Class"] == carrier_class and (
                link["Subject Generation"] == carrier_template and
                join["child_source"] == file):
                direction = "carrier_to_role"
                candidate_class = link["Related Entity Class"]
                candidate_source = join["parent_source"]
            elif (link["Related Entity Class"] == carrier_class and
                  join["parent_source"] == file):
                direction = "role_to_carrier"
                candidate_class = link["Entity Class"]
                candidate_source = join["child_source"]
            else:
                continue
            direct = [
                r for r in _find_direct(rows, candidate_source, identity_col,
                                        subject_class=candidate_class)
                if not r["Function Name"].strip() and
                set(shared.TEMPLATE.findall(r["Subject Generation"])) == {identity_col}
            ]
            templates = {r["Subject Generation"] for r in direct}
            if not templates and direction == "role_to_carrier":
                # A same-source relationship mapping can itself mint the
                # projected key resource. No redundant literal identifier
                # is required. Verify the exact carrier target in the
                # provenance catalog before accepting this fallback.
                template = link["Subject Generation"]
                if (candidate_source == file
                        and set(shared.TEMPLATE.findall(template)) == {identity_col}):
                    catalog = provenance.catalog(rows, vocab, {})
                    witnesses = [
                        edge for edge in catalog["edges"]
                        if edge["mapping_line"] == link["_line"]
                        and catalog["nodes"][edge["from"]]["template"] == template
                        and catalog["nodes"][edge["to"]]["template"] == carrier_template
                        and catalog["nodes"][edge["to"]]["source"] == file
                    ]
                    if len(witnesses) == 1:
                        templates.add(template)
            if len(templates) != 1:
                continue
            candidate_template = next(iter(templates))
            if direction == "role_to_carrier" and (
                link["Subject Generation"] != candidate_template):
                continue
            possible.append((candidate_class, candidate_template, link, direction))
        if possible:
            require(len(possible) == 1,
                    "Missing or ambiguous one-hop source-key-backed identity-to-value relation")
            role_class, role_template, link, direction = possible[0]
            relation = {
                "predicate": shared.rdf_iri(link["Ontology Property"], vocab),
                "mapping_line": link["_line"],
                "direction": direction, "join": link["Join"],
            }
        else:
            # A projected source identity need not be minted as a separate
            # resource when the record carries its actual original key.
            # Only direct, untransformed string literals are supported.
            keys = set(shared.TEMPLATE.findall(carrier_template))
            direct_keys = [
                r for r in _find_direct(rows, file, identity_col,
                                        subject_class=carrier_class, template=carrier_template)
                if r["Ontology Property"].strip()
                and not any((r.get(k) or "").strip() for k in (
                    "Function Name", "Function Output", "Related Entity Class", "Language Annotations"))
                and (r.get("Object Term Type") or "").strip() in {"", "rr:Literal"}
                and (not r["Datatype"].strip() or
                     shared.rdf_iri(r["Datatype"], vocab) == XSD + "string")
            ]
            require(identity_col in keys and len(direct_keys) == 1,
                    "Missing or ambiguous one-hop source-key-backed identity-to-value relation or direct lexical key")
            key_row = direct_keys[0]
            lexical_identity = {
                "predicate": shared.rdf_iri(key_row["Ontology Property"], vocab),
                "mapping_line": key_row["_line"],
                "source_column": identity_col,
                "policy": "actual_rdf_lexical_source_key",
            }
            role_class, role_template, relation = carrier_class, carrier_template, None
    require(lexical_identity is not None or
            set(shared.TEMPLATE.findall(role_template)) == {identity_col},
            "Mapped identity requires more than the source identity key")
    comparisons = []
    for clause in q["conditions"]:
        _, col = clause["left"].split(".", 1)
        attr = values[col]
        kind = config["source_types"][file + " " + col]
        rhs = clause["right"]
        raw = rhs["literal"] if "literal" in rhs else parameters[rhs["parameter"]]
        typed = _coerce(raw, kind)
        if attr["function"] == "kgc:enumIRI":
            require(clause["operator"] == "eq",
                    "Only equality supports enumIRI inverse lookup")
            require(str(typed) in attr["enum_codes"],
                    "Missing enumIRI code for required source filter value")
            constant = {"kind": "iri", "value": attr["enum_codes"][str(typed)]}
        elif kind == "decimal":
            require(attr["datatype"] in NUMERIC,
                    "Numeric filter requires a numeric candidate RDF datatype")
            constant = {"kind": "literal", "value": str(typed),
                        "datatype": attr["datatype"]}
        elif kind == "iso_date":
            constant = {"kind": "literal", "value": typed.isoformat(),
                        "datatype": XSD + "date"}
        elif kind == "source_code":
            require(clause["operator"] == "eq",
                    "Untransformed source code requires lexical equality")
            constant = {"kind": "literal", "value": str(typed),
                        "datatype": attr["datatype"]}
        else:
            raise UnsupportedFilteredRows(f"Unsupported source predicate type: {kind}")
        comparisons.append({
            "source_column": col, "operator": clause["operator"],
            "object": constant,
        })
    return {
        "status": "supported_filtered_source_rows",
        "role": {"name": role, "class": shared.rdf_iri(role_class, vocab),
                 "template": role_template, "source": file,
                 "identity_column": identity_col},
        "carrier": {"class": shared.rdf_iri(carrier_class, vocab),
                    "template": carrier_template},
        "relation": relation,
        "lexical_identity": lexical_identity,
        "values": values,
        "comparisons": comparisons,
        "projection": list(q["answer"]["select"]),
        "value_bindings": {
            label: binding["column"]
            for label, binding in q["source"]["value_bindings"].items()
        },
        "query_fragment": "distinct_single_source_rows_with_bounded_identity_path",
    }


def build_query_ir(plan: dict) -> shared.QueryIR:
    role, carrier = plan["role"], plan["carrier"]
    role_name = role["name"]
    lexical = plan.get("lexical_identity")
    carrier_name = role_name if plan["relation"] is None and not lexical else "source_record"
    triples = [
        shared.Triple(shared.var(carrier_name if lexical else role_name), shared.rdf_type(),
                      shared.iri(role["class"]))
    ]
    if lexical:
        triples.append(shared.Triple(shared.var(carrier_name), shared.iri(lexical["predicate"]),
                                     shared.var(role_name), mapping_line=lexical["mapping_line"]))
    if plan["relation"] is not None:
        relation = plan["relation"]
        triples.append(shared.Triple(
            shared.var(carrier_name), shared.rdf_type(),
            shared.iri(carrier["class"])))
        if relation["direction"] == "role_to_carrier":
            subject, object_ = role_name, carrier_name
        else:
            subject, object_ = carrier_name, role_name
        triples.append(shared.Triple(
            shared.var(subject), shared.iri(relation["predicate"]),
            shared.var(object_), mapping_line=relation["mapping_line"]))
    column_bindings = {}
    for label, col in plan["value_bindings"].items():
        if col in column_bindings:
            continue
        column_bindings[col] = label
    for compare in plan["comparisons"]:
        col = compare["source_column"]
        if col not in column_bindings:
            column_bindings[col] = "filter_" + str(len(column_bindings))
    for col, value in plan["values"].items():
        triples.append(shared.Triple(
            shared.var(carrier_name), shared.iri(value["predicate"]),
            shared.var(column_bindings[col]), mapping_line=value["mapping_line"]))
    comps = [shared.literal_guard(column_bindings[col], value["datatype"], value.get("language", ""))
             for col, value in plan["values"].items() if not value["function"] and value.get("guard")]

    for spec in plan["comparisons"]:
        right = spec["object"]
        term = (shared.iri(right["value"]) if right["kind"] == "iri"
                else shared.literal(right["value"], right["datatype"]))
        attr = plan["values"][spec["source_column"]]
        left = shared.var(column_bindings[spec["source_column"]])
        if right.get("datatype") == XSD + "date" and attr["datatype"] != XSD + "date":
            left = shared.ScalarCall("iso_midnight", (left,))
            term = shared.literal(right["value"] + "T00:00:00", XSD + "dateTime")
        if attr.get("language"):
            left = shared.ScalarCall("str", (left,))
        comps.append(shared.Comparison(
            left,
            {"eq": "=", "gt": ">"}[spec["operator"]], term))
    return shared.QueryIR(
        select=plan["projection"], distinct=True, triples=triples,
        comparisons=comps,
    )


def run(*, cq_id: str, annotations: Path = ANNOTATIONS,
        semantics: Path = SOURCE_SEMANTICS, mapping: Path = MAPPING,
        prefixes: Path = PREFIXES, source_root: Path = SOURCE,
        graph: Path = GRAPH, parameters: dict | None = None,
        out_dir: Path = Path("reports/cq_unified/filtered_rows"),
        timeout: int = 90) -> dict:
    q = load_question(annotations, cq_id)
    parameters = parameters or {}
    config = load_semantics(semantics, cq_id, q, parameters)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold, evidence = source_oracle(q, source_root, parameters, config)
    (out_dir / "01_source_oracle.json").write_text(
        json.dumps({**evidence, "answer_rows": [
            list(map(str, row)) for row in gold
        ]}, indent=2) + "\n", encoding="utf-8")
    try:
        plan = build_plan(q, mapping, prefixes, parameters, config)
        (out_dir / "02_provenance_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        tree = build_query_ir(plan)
        (out_dir / "02b_query_ir.json").write_text(
            json.dumps(shared.to_report(tree), indent=2) + "\n",
            encoding="utf-8")
        (out_dir / "03_generated_query.rq").write_text(
            shared.render_query(tree, comment=cq_id + " source-filter mapping reconstruction"),
            encoding="utf-8")
        lexical = plan.get("lexical_identity")
        role_lookups = {} if lexical else {plan["role"]["name"]: shared.role_iri_lookup(
            _read_source(source_root / plan["role"]["source"]),
            plan["role"]["template"], [plan["role"]["identity_column"]])}
        inverse = {}
        for label, column in plan["value_bindings"].items():
            if label not in plan["projection"]:
                continue
            value = plan["values"][column]
            if value["function"] == "kgc:enumIRI":
                require(config["source_types"][value["source_file"] + " " + column] == "source_code",
                        "Projected enumIRI requires a lexical source-code output")
                inverse[label] = {v: k for k, v in value["enum_codes"].items()}
        execution = execute_query_ir(
            graph, tree, role_lookups,
            lexical_identity_fields={plan["role"]["name"]} if lexical else set(),
            value_lookups=inverse, timeout_seconds=timeout)
        if execution["status"] != "ok":
            result = {
                "cq_id": cq_id, "status": execution["status"],
                "reason": execution["reason"], "source_count": len(gold),
                "execution_backend": execution["backend"],
            }
        else:
            compared = shared.compare_rows(
                gold, execution["rows"], distinct=True)
            result = {
                "cq_id": cq_id, "status": compared["status"],
                "source_count": len(gold),
                "candidate_count": len(execution["rows"]),
                "missing_count": len(compared["missing"]),
                "extra_count": len(compared["extra"]),
                "missing_examples": [list(map(str, row))
                                     for row in compared["missing"][:20]],
                "extra_examples": [list(map(str, row))
                                   for row in compared["extra"][:20]],
                "execution_backend": execution["backend"],
            }
            (out_dir / "04_candidate_answers.json").write_text(
                json.dumps(execution["details"], indent=2, default=str) + "\n",
                encoding="utf-8")
        (out_dir / "07_execution_diagnostics.json").write_text(
            json.dumps(execution if execution["status"] != "ok"
                       else {"backend": execution["backend"],
                             "raw_count": execution["raw_count"],
                             "timeout_seconds": timeout}, indent=2,
                       default=str) + "\n", encoding="utf-8")
    except (UnsupportedFilteredRows, shared.QueryPlanError,
            provenance.MatchingFailure) as exc:
        result = {
            "cq_id": cq_id, "status": "unsupported",
            "reason": str(exc), "source_count": len(gold),
        }
    (out_dir / "06_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def _read_source(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cq-id", required=True)
    p.add_argument("--annotations", type=Path, default=ANNOTATIONS)
    p.add_argument("--semantics", type=Path, default=SOURCE_SEMANTICS)
    p.add_argument("--mapping", type=Path, default=MAPPING)
    p.add_argument("--prefixes", type=Path, default=PREFIXES)
    p.add_argument("--source-root", type=Path, default=SOURCE)
    p.add_argument("--graph", type=Path, default=GRAPH)
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--param", action="append", default=[])
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args()
    params = {}
    for param in args.param:
        if "=" not in param:
            p.error("Expected --param NAME=VALUE")
        key, val = param.split("=", 1)
        if not key or not val or key in params:
            p.error("Expected unique nonempty NAME=VALUE")
        params[key] = val
    result = run(
        cq_id=args.cq_id, annotations=args.annotations,
        semantics=args.semantics, mapping=args.mapping,
        prefixes=args.prefixes, source_root=args.source_root,
        graph=args.graph, parameters=params,
        out_dir=args.out_dir or Path("reports/cq_unified") / args.cq_id,
        timeout=args.timeout)
    print(json.dumps(result, indent=2))
    if result["status"] != "exact_match":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
