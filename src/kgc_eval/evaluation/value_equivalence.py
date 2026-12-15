"""Conservative CN5 equivalence over exact values and source identities."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re
from datetime import datetime, timezone, timedelta
from rdflib import Literal, URIRef, BNode, RDF
from rdflib.namespace import XSD

INTEGERS = {XSD.integer, XSD.long, XSD.int, XSD.short, XSD.byte,
            XSD.nonNegativeInteger, XSD.positiveInteger, XSD.nonPositiveInteger,
            XSD.negativeInteger, XSD.unsignedLong, XSD.unsignedInt,
            XSD.unsignedShort, XSD.unsignedByte}


_DATETIME = re.compile(
    r"(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})T"
    r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
    r"(?P<fraction>\.[0-9]+)?(?P<tz>Z|[+-][0-9]{2}:[0-9]{2})?"
)


def datetime_key(value):
    """Exact fractional seconds, no Python microsecond rounding.
    
    Support four-digit positive years and ordinary clock times. Leave
    unsupported years, 24:00:00 and other unusual forms as RDF terms.
    A timezone-less value is never equated with a timezone-aware value.
    """
    match = _DATETIME.fullmatch(str(value))
    if not match:
        return None
    parts = match.groupdict()
    try:
        local = datetime(*(int(parts[k]) for k in ("year","month","day","hour","minute","second")))
        fraction = (parts["fraction"] or "").rstrip("0").rstrip(".")
        tz = parts["tz"]
        if tz is None:
            if value.datatype == XSD.dateTimeStamp:
                return None
            return ("datetime_local", local, fraction)
        offset = timedelta(0)
        if tz != "Z":
            hours, minutes = int(tz[1:3]), int(tz[4:6])
            if hours > 14 or minutes > 59 or (hours == 14 and minutes):
                return None
            offset = timedelta(hours=hours, minutes=minutes)
            if tz[0] == "-":
                offset = -offset
        return ("datetime_utc", local-offset, fraction)
    except (ValueError, OverflowError):
        return None


def value_key(value, isolated):
    if isinstance(value, URIRef) and str(value) in isolated:
        return ("source_entity",isolated[str(value)])
    if isinstance(value, Literal):
        if value.datatype in INTEGERS | {XSD.decimal} and value.ill_typed is False:
            try:
                d=Decimal(str(value))
                if d.is_finite():
                    return ("exact_number",d)
            except InvalidOperation:
                pass
        if value.datatype in {None,XSD.string} and not value.language:
            return ("string",str(value))
        if value.language:
            return ("language_string", str(value), value.language.lower())
        if value.datatype == XSD.boolean and value.ill_typed is False:
            lexical = str(value).strip()
            if lexical in {"true","1","false","0"}:
                return ("boolean", lexical in {"true","1"})
        if value.datatype in {XSD.dateTime, XSD.dateTimeStamp} and value.ill_typed is not True:
            key = datetime_key(value)
            if key is not None:
                return key
    return ("term",value)


def comparison_blockers(values, isolated, external):
    """Coverage of the fixed benchmark equivalence relation, per (s,p).
    
    One value, or repeated copies of one canonical key, requires no
    additional identity comparison. Distinct resource keys need positive
    identity evidence; supported literal canonical keys are exact, while
    unhandled datatypes cannot certify distinctness. Keep all occurrences
    in the score and report uncertainty rather than deleting values.
    """
    literals = {value_key(o, isolated) for o in values if isinstance(o, Literal)}
    resources = {value_key(o, isolated) for o in values if isinstance(o, (URIRef, BNode))}
    reasons = []
    if len(literals) > 1 and any(k[0] == "term" for k in literals):
        reasons.append("unsupported_literal_comparison")
    if len(resources) > 1 and any(
            isinstance(o, BNode) or
            (isinstance(o, URIRef) and str(o) not in isolated and str(o) not in external)
            for o in values if isinstance(o, (URIRef, BNode))):
        reasons.append("unresolved_resource_comparison")
    return reasons


def score_equivalent(triples, edges, *, population_evidence=None):
    by_iri=defaultdict(set)
    for iri,key in edges:
        by_iri[iri].add(key)
    isolated={iri:next(iter(keys)) for iri,keys in by_iri.items() if len(keys)==1}
    evidence = population_evidence or {}
    # Do not let an uncertain/colliding entity acquire a canonical key.
    # Supporting components are not primary source entities and are not
    # collapsed merely because they share an owning source key.
    uncertain = set(evidence.get("unresolved_subjects", []))
    isolated = {iri:key for iri,key in isolated.items() if iri not in uncertain}
    external = set(evidence.get("external_object_only_iris", [])) - uncertain
    pairs=defaultdict(list)
    for s,p,o in triples:
        if p!=RDF.type:
            pairs[(s,p)].append(o)
    props=defaultdict(lambda:{"pairs":0,"concise_pairs":0,"excess_values":0,"unresolved_pairs":0})
    unresolved = []
    for (s,p),values in sorted(pairs.items(), key=lambda item: tuple(x.n3() for x in item[0])):
        keys = [value_key(o,isolated) for o in values]
        excess=len(keys)-len(set(keys))
        blockers=comparison_blockers(values,isolated,external)
        v=props[str(p)]
        v["pairs"]+=1
        v["concise_pairs"]+=int(excess==0)
        v["excess_values"]+=excess
        v["unresolved_pairs"]+=int(bool(blockers))
        if blockers:
            unresolved.append({"subject":s.n3(),"property":p.n3(),
                               "reasons":blockers,"values":sorted({o.n3() for o in values})})
    for v in props.values():
        v["score"]=v["concise_pairs"]/v["pairs"]
    n=len(pairs)
    good=sum(v["concise_pairs"] for v in props.values())
    return {"micro":good/n if n else None,"macro":sum(v["score"] for v in props.values())/len(props) if props else None,
            "applicable_pairs":n,"redundant_pairs":n-good,
            "excess_values":sum(v["excess_values"] for v in props.values()),
            "per_property":dict(sorted(props.items())),
            "coverage_complete_under_policy": not unresolved,
            "unresolved_pairs": len(unresolved),
            "unresolved_comparisons": unresolved,
            "verified_external_iris": sorted(external),
            "policy":"exact-term, RDF 1.1 strings, language-tag identity, well-typed decimal/integer and boolean values, exact supported dateTime values, single-source-identity objects",
            "scope":"Object equivalence only; subjects and predicates remain unchanged. External objects use exact IRI identity under the frozen policy; unsupported comparisons remain unresolved."}
