"""Direct-witness CM2 diagnostics on an independently declared source inventory.

The reference KG is not consulted. Full path-based CM2 remains unavailable.
Original records are matched by retained columns, not physical row offsets
across preparation or enum lowering. Only observed assertions earn credit.
"""
from collections import Counter, defaultdict
from pathlib import Path
from decimal import Decimal, InvalidOperation
import re

from rdflib import URIRef, Literal, RDF
from rdflib.namespace import XSD
from kgc_eval.evaluation.source_identity import records, key_for, require
from kgc_eval.evaluation.assertion_trace import audit, trace

# Source-schema choices for the compact GTFS fixture. Each field receives
# a record role; foreign keys are entity-valued rather than literal-valued.
# No ontology term or reference mapping predicate is used here.
ROLES = {
    "agency.csv": "agency", "routes.csv": "route", "trips.csv": "trip",
    "calendar.csv": "calendar_rule", "calendar_dates.csv": "calendar_date_rule",
    "frequencies.csv": "frequency", "stop_times.csv": "stop_time",
    "stops.csv": "location", "shapes.csv": "shape_point",
}
RELATIONS = {
    ("routes.csv", "agency_id"): "agency",
    ("trips.csv", "route_id"): "route",
    ("trips.csv", "service_id"): "service",
    ("trips.csv", "shape_id"): "shape",
    ("stop_times.csv", "trip_id"): "trip",
    ("stop_times.csv", "stop_id"): "location",
    ("frequencies.csv", "trip_id"): "trip",
    ("stops.csv", "parent_station"): "location",
    ("shapes.csv", "shape_id"): "shape",
    ("calendar.csv", "service_id"): "service",
    ("calendar_dates.csv", "service_id"): "service",
}
NUMERIC = {
    "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence", "shape_dist_traveled",
    "stop_lat", "stop_lon", "stop_sequence", "headway_secs",
}
# Exact numeric value comparison only for fields declared numeric.
# Date formats and categorical codes are not arbitrarily coerced.
def normalized(column, value):
    if column in NUMERIC:
        try:
            d = Decimal(value)
            if d.is_finite():
                return ("number", str(d.normalize()))
        except InvalidOperation:
            pass
    return ("text", value)


def obligations(spec, requirements, source_root):
    roles = {r.id:r for r in spec.roles}
    raw = {t: records(Path(source_root)/t) for t in ROLES}
    units = set()
    dangling = []
    identities = {key_for(role,row) for role in spec.roles for table in role.tables
                  for row in records(Path(source_root)/table)[1]}
    for req in requirements.references:
        table, column = req.source, req.column
        require(table in ROLES and column in raw[table][0], "Unregistered information field")
        for row in raw[table][1]:
            value = row[column]
            if value == "":
                continue
            owner = key_for(roles[ROLES[table]], row)
            target_role = RELATIONS.get((table,column))
            if target_role:
                target = (target_role,(value,))
                if target not in identities:
                    dangling.append((table,column,owner,value))
                    continue
                units.add((table,column,owner,"relation",target))
            else:
                units.add((table,column,owner,"value",normalized(column,value)))
    return units, raw, dangling


def original_lineage(ir, raw, prepared):
    """Return physical row -> original row candidates and column aliases.

    The trusted prepared-source adapter verifies the preparation report.
    Match full retained original columns (or group projection) and audit
    the physical multiset; never infer lineage by equal row position.
    """
    enum = defaultdict(dict)
    for op in ir.get("source_transformations", []):
        require(op["operation"] == "enum_iri_column", "Unsupported compiler lineage")
        enum[op["source"]][op["derived_column"]] = op["input_column"]
    result = {}
    for source in ir["sources"]:
        name = source["id"]
        if name not in raw and name not in prepared:
            continue
        lineage = prepared.get(name)
        header, expected = (lineage.fields, lineage.rows) if lineage else raw[name]
        actual_header, actual = records(Path(source["access"]))
        require(set(header) <= set(actual_header), "Missing retained columns")
        def projected(rows):
            return Counter(tuple(r[c] for c in header) for r in rows)
        require(projected(expected) == projected(actual), "Physical source differs from trusted rows")
        origins = sorted(lineage.tables) if lineage else [name]
        aliases = {**(lineage.aliases if lineage else {}), **enum[name]}
        lookup = {}
        for table in origins:
            if table not in raw:
                continue
            cols = tuple(c for c in header if c in raw[table][0])
            require(bool(cols), "No original retained columns")
            index = defaultdict(list)
            for n,row in enumerate(raw[table][1],1):
                index[tuple(row[c] for c in cols)].append((table,n,row))
            lookup[table] = (cols,index)
        rows = {}
        for n,row in enumerate(actual,1):
            matches = []
            for cols,index in lookup.values():
                matches.extend(index.get(tuple(row[c] for c in cols),[]))
            require(bool(matches), "Prepared row has no original source witness")
            rows[n] = matches
        result[name] = (rows,aliases)
    return result


def evaluate_information(spec, requirements, source_root, ir, graph, edges, *, prepared=None):
    units,raw,dangling = obligations(spec,requirements,source_root)
    events = trace(ir)
    check = audit(events,graph)
    require(check["support_sets_equal"], "Assertion replay differs from materialized graph")
    lineage = original_lineage(ir,raw,prepared or {})
    roles = {r.id:r for r in spec.roles}
    by_iri = defaultdict(set)
    for iri,key in edges:
        by_iri[iri].add(key)
    # A colliding anchor is not sufficient evidence of correct attachment.
    single = {iri:next(iter(keys)) for iri,keys in by_iri.items() if len(keys)==1}
    covered = {}
    for index,event in enumerate(events,1):
        s,p,o = event.triple
        if p == RDF.type or event.source not in lineage:
            continue
        owner = single.get(str(s))
        if owner is None:
            continue
        rows,aliases = lineage[event.source]
        for table,n,row in rows[event.row]:
            record_owner = key_for(roles[ROLES[table]],row)
            for field in event.object_fields:
                col = aliases.get(field,field)
                if col not in row or row[col]=="":
                    continue
                value = row[col]
                target_role = RELATIONS.get((table,col))
                if target_role:
                    target = (target_role,(value,))
                    # Direct relation in either direction, with both endpoints
                    # established; reverse witnesses need the original field
                    # on the joined parent, handled below.
                    if owner==record_owner and isinstance(o,URIRef) and single.get(str(o))==target:
                        unit = (table,col,record_owner,"relation",target)
                    else:
                        continue
                else:
                    if owner!=record_owner:
                        continue
                    if isinstance(o,Literal):
                        if normalized(col,str(o))!=normalized(col,value):
                            continue
                    elif not (isinstance(o,URIRef) and str(o)==value):
                        continue
                    unit = (table,col,record_owner,"value",normalized(col,value))
                if unit in units:
                    covered.setdefault(unit,index)
        if event.parent_source in lineage:
            parent_rows,parent_aliases = lineage[event.parent_source]
            for table,n,row in parent_rows[event.parent_row]:
                record_owner = key_for(roles[ROLES[table]],row)
                for field in event.parent_fields:
                    col = parent_aliases.get(field,field)
                    target_role = RELATIONS.get((table,col))
                    if not target_role or not row.get(col):
                        continue
                    target = (target_role,(row[col],))
                    unit = (table,col,record_owner,"relation",target)
                    if single.get(str(o))==record_owner and owner==target and unit in units:
                        covered.setdefault(unit,index)
    groups=defaultdict(list)
    for u in units:
        groups[u[:2]].append(u)
    per=[{"source":s,"column":c,"required":len(us),
          "witnessed":sum(u in covered for u in us),
          "score":sum(u in covered for u in us)/len(us)}
         for (s,c),us in sorted(groups.items())]
    relation_units = {u for u in units if u[3]=="relation"}
    relation_groups = defaultdict(list)
    for u in relation_units:
        relation_groups[u[:2]].append(u)
    relation_per = [{"source":s,"column":c,"required":len(us),
                     "witnessed":sum(u in covered for u in us),
                     "score":sum(u in covered for u in us)/len(us)}
                    for (s,c),us in sorted(relation_groups.items())]
    relation_count = len(relation_units & covered.keys())
    return {"relationships":{"required_units":len(relation_units),
                             "witnessed_units":relation_count,
                             "micro":relation_count/len(relation_units) if relation_units else None,
                             "macro":sum(x["score"] for x in relation_per)/len(relation_per) if relation_per else None,
                             "per_reference":relation_per},
            "policy":"gtfs-direct-witness-v1","status":"partial",
            "required_units":len(units),"witnessed_units":len(covered),
            "unconfirmed_units":len(units)-len(covered),
            "micro":len(covered)/len(units) if units else None,
            "macro":sum(x["score"] for x in per)/len(per) if per else None,
            "per_reference":per,"dangling_source_links":sorted(set(dangling)),
            "witnesses":[{"unit":u,"trace_event":covered[u]} for u in sorted(covered)],
            "unconfirmed":sorted(units-covered.keys()),
            "audit":check,
            "limitations":["Provisional nonempty source-cell obligations; dangling links excluded and reported.",
                           "Direct field and joined reverse witnesses only; no arbitrary-length paths.",
                           "No case-folding, enum interpretation, date conversion or decoding concatenated/IRI keys.",
                           "Only isolated source-identity anchors; unconfirmed units are not proven missing."]}
