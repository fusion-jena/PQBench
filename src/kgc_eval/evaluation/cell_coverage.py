"""CM2 cell-occurrence preservation, independent of entity identity and ontology.

A witness is an actual trace event and a recoverable source value. The
mapping declaration is available for decoding. A join dependency alone
is not evidence of value preservation.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from urllib.parse import quote

from rdflib import Literal, URIRef
from rdflib.namespace import XSD
from kgc_eval.evaluation.assertion_trace import audit, trace, dependencies
from kgc_eval.evaluation.information_units import original_lineage
from kgc_eval.evaluation.source_identity import VARIABLE, records, require
from kgc_eval.evaluation.value_equivalence import INTEGERS

# Do not silently coerce leading-zero identifiers or arbitrary strings.
DECIMAL = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?\Z")


def equal_number(a, b):
    if not DECIMAL.fullmatch(a) or not DECIMAL.fullmatch(b):
        return False
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return False


def decoded_template(template, value):
    """Conservative inverse for templates; no lookup in the original rows.

    Repeated placeholders and ambiguous splits are unsupported. A literal
    separator can delimit several variables only if the split is unique.
    For IRI templates the caller compares the percent-encoded inputs.
    """
    fields = VARIABLE.findall(template)
    parts = VARIABLE.split(template)[::2]
    if not fields or len(fields) != len(set(fields)):
        return None
    if not value.startswith(parts[0]) or not value.endswith(parts[-1]):
        return None
    end = len(value) - len(parts[-1]) if parts[-1] else len(value)
    body = value[len(parts[0]):end]
    if len(fields) == 1:
        return dict(zip(fields, [body])) if body else None
    separators = parts[1:-1]
    if any(not s for s in separators):
        return None
    if len(set(separators)) == 1:
        pieces = body.split(separators[0])
        return dict(zip(fields, pieces)) if len(pieces) == len(fields) and all(pieces) else None
    pieces = []
    for sep in separators:
        if body.count(sep) != 1:
            return None
        left, body = body.split(sep, 1)
        pieces.append(left)
    pieces.append(body)
    return dict(zip(fields, pieces)) if all(pieces) else None


def term_fields(term, value, row):
    """Physical fields recoverable from the observed term."""
    if "reference" in term:
        field = term["reference"]
        source = row[field]
        if source == str(value):
            return {field}
        if isinstance(value, Literal) and value.datatype in INTEGERS | {XSD.decimal} and (
                value.ill_typed is False and equal_number(source, str(value))):
            return {field}
    elif "template" in term:
        decoded = decoded_template(term["template"], str(value))
        if decoded is not None:
            expected = {f: quote(row[f], safe="") if isinstance(value, URIRef) else row[f]
                        for f in dependencies(term)}
            if decoded == expected:
                return set(decoded)
    elif "function_execution" in term:
        # An unchanged value is directly preserved. Case conversion that
        # changes the value is not generally reversible.
        fields = dependencies(term)
        if len(fields) == 1 and row[fields[0]] == str(value):
            return set(fields)
    return set()


def evaluate_cells(sources, ir, graph, *, required_fields=None, prepared=None,
                   retain_alternatives=False):
    """Compute all-field and optional required-field coverage on original CSVs."""
    prepared = prepared or {}
    sources = [Path(p) for p in sources]
    raw = {p.name: records(p) for p in sources}
    require(len(raw) == len(sources), "Duplicate original source basenames")
    require(all(p.suffix.lower() == ".csv" for p in sources), "Only CSV cells supported")
    units = {(t, n, col) for t, (header, rows) in raw.items()
             for n, row in enumerate(rows, 1) for col in header if row[col] != ""}
    if required_fields is not None:
        required_fields = set(required_fields)
        require(all(t in raw and c in raw[t][0] for t, c in required_fields),
                "Required source field absent")
    events = trace(ir)
    check = audit(events, graph)
    require(check["support_sets_equal"], "Assertion replay differs from materialized graph")
    lineage = original_lineage(ir, raw, prepared)
    maps = {tm["id"]: tm for tm in ir["triples_maps"]}
    physical = {s["id"]: records(Path(s["access"]))[1] for s in ir["sources"]
                if s["id"] in lineage}
    enum = {}
    for op in ir.get("source_transformations", []):
        if op["operation"] == "enum_iri_column":
            enum[(op["source"], op["derived_column"])] = op
    covered = {}
    alternatives = defaultdict(list)
    physical_witness = {}
    unsupported = defaultdict(int)

    def original_witness(source, rownum, field, eventnum, kind, key_event=None,
                         *, endpoint, key_endpoint=None):
        rows, aliases = lineage[source]
        physical_row = physical[source][rownum-1]
        physical_value = physical_row[field]
        col = aliases.get(field, field)
        op = enum.get((source, field))
        if op is not None:
            codebook = op["codebook"]
            # Require global injectivity of the declared codebook, not
            # just injectivity for the codes seen in this sample.
            if len(set(codebook.values())) != len(codebook):
                unsupported["noninjective_enum"] += 1
                return
            code = physical_row[op["input_column"]]
            if codebook.get(code) != physical_value:
                unsupported["unverified_enum"] += 1
                return
        for table, n, row in rows[rownum]:
            if not row.get(col):
                continue
            if op is not None:
                if row[col] != code:
                    continue
            elif row[col] != physical_value:
                # Only trusted integer-normalization aliases may
                # justify numeric conversion of original cells here.
                prep = prepared.get(source)
                if not prep or prep.aliases.get(field) != col or not equal_number(row[col], physical_value):
                    unsupported["nonrecoverable_preparation"] += 1
                    continue
            key = (table, n, col)
            require(key in units, "Witness outside original cell inventory")
            witness = {"event": eventnum, "kind": kind}
            if key_event is not None:
                witness["key_event"] = key_event
            covered.setdefault(key, witness)
            if retain_alternatives:
                candidate = {**witness, "endpoint": str(endpoint)}
                if key_endpoint is not None:
                    candidate["key_endpoint"] = str(key_endpoint)
                if candidate not in alternatives[key]:
                    alternatives[key].append(candidate)

    def register(source, rownum, field, eventnum, kind, endpoint):
        physical_witness.setdefault((source, rownum, field, endpoint), eventnum)
        original_witness(source, rownum, field, eventnum, kind, endpoint=endpoint)

    def inspect_term(source, rownum, term, value, eventnum, kind, endpoint):
        require(source in lineage, "Missing original source lineage")
        row = physical[source][rownum-1]
        fields = term_fields(term, value, row)
        for f in dependencies(term):
            if f not in fields:
                unsupported["term_not_recoverable"] += 1
        for f in fields:
            register(source, rownum, f, eventnum, kind, endpoint)

    joins = []
    for i, event in enumerate(events, 1):
        s, p, o = event.triple
        tm = maps[event.triples_map]
        obj = tm["predicate_object_maps"][event.pom-1]["object_map"]
        inspect_term(event.source, event.row, tm["subject_map"], s, i, "subject", s)
        if event.parent_source is not None:
            parent = maps[obj["parent_triples_map"]]
            inspect_term(event.parent_source, event.parent_row, parent["subject_map"], o, i, "parent_subject", o)
            joins.append((i,event))
        else:
            inspect_term(event.source, event.row, obj, o, i, "object", s)

    # Only propagate from an independently recoverable term of the
    # actual joined row and RDF endpoint. No arbitrary graph reachability or propagation
    # from other inferred joins. Exact physical join equality is checked.
    for i,event in joins:
        for child,parent in zip(event.object_fields,event.parent_fields):
            a = (event.source,event.row,child)
            b = (event.parent_source,event.parent_row,parent)
            require(physical[a[0]][a[1]-1][a[2]] == physical[b[0]][b[1]-1][b[2]],
                    "Join witness differs from physical key")
            s, _, o = event.triple
            for src,dst,endpoint,destination in ((a,b,s,o),(b,a,o,s)):
                key_event = physical_witness.get((*src,endpoint))
                if key_event is not None:
                    original_witness(*dst,i,"join_to_recoverable_value",key_event,
                                     endpoint=destination,key_endpoint=endpoint)

    def summarize(scope):
        by_field = defaultdict(list)
        for key in sorted(scope):
            by_field[(key[0],key[2])].append(key)
        per = [{"source":t,"column":c,"required":len(keys),
                "witnessed":sum(k in covered for k in keys),
                "score":sum(k in covered for k in keys)/len(keys)}
               for (t,c),keys in sorted(by_field.items())]
        n = len(scope & covered.keys())
        return {"required_cells":len(scope),"witnessed_cells":n,
                "unconfirmed_cells":len(scope)-n,
                "micro":n/len(scope) if scope else None,
                "macro":sum(p["score"] for p in per)/len(per) if per else None,
                "per_reference":per}

    result = {"policy":"csv-cell-preservation-v2","status":"partial",
              "all_fields":summarize(units),"audit":check,
              "unconfirmed_attempts":dict(sorted(unsupported.items())),
              "witnesses":[{"source":t,"record":n,"column":c,"value":raw[t][1][n-1][c],**w}
                           for (t,n,c),w in sorted(covered.items())],
              "unconfirmed":[{"source":t,"record":n,"column":c,"value":raw[t][1][n-1][c]}
                             for t,n,c in sorted(units-covered.keys())],
              "limitations":["Nonempty CSV cells; occurrence counts, not unique values.",
                             "Mapping-assisted value recovery, not reconstruction of the original table from RDF alone.",
                             "No entity identity, predicate correctness, or relationship correctness requirement.",
                             "Conservative inverses only; unconfirmed cells are not necessarily lost.",
                             "Join credit requires a key witness on the actual joined row and RDF endpoint.",
                             "Numeric equality only for supported typed numbers or verified normalization aliases.",
                             "Codebook injectivity is structural, not proof of semantic code correctness."]}
    if retain_alternatives:
        result["witness_candidates"] = [
            {"source":t,"record":n,"column":col,"candidates":ws}
            for (t,n,col),ws in sorted(alternatives.items())
            if required_fields is None or (t,col) in required_fields]
    if required_fields is not None:
        result["required_fields"] = summarize({u for u in units if (u[0],u[2]) in required_fields})
    return result
