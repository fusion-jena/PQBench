"""Mapping-implied assertion events for the supported CSV compiler fragment.

A replay of the executed IR, not an instrumented Morph-KGC execution.
Each POM/child-record/parent-record combination is a separate event.
The observed RDF graph is used only to audit the resulting support set,
never to discard predicted events or silently repair disagreement.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD
from kgc_eval.evaluation.source_identity import records, require, VARIABLE
from kgc_eval.blinkg_adapter.mapping_functions import GREL
from kgc_eval.evaluation.value_equivalence import value_key


@dataclass(frozen=True)
class Event:
    triple: tuple
    source: str
    row: int
    triples_map: str
    pom: int
    subject_fields: tuple
    object_fields: tuple
    parent_source: str | None = None
    parent_row: int | None = None
    parent_fields: tuple = ()

    def as_dict(self):
        return {"triple": [t.n3() for t in self.triple], "source": self.source,
                "row": self.row, "triples_map": self.triples_map, "pom": self.pom,
                "subject_fields": self.subject_fields, "object_fields": self.object_fields,
                "parent_source": self.parent_source, "parent_row": self.parent_row,
                "parent_fields": self.parent_fields}


def present(value):
    # Explicit CSV empty-cell policy. Any discrepancy with the materializer
    # (including other null tokens) must fail the support-set audit.
    return value is not None and value != ""


def dependencies(term):
    if "function_execution" in term:
        return tuple(x["reference"] for x in term["function_execution"]["inputs"])
    if "template" in term:
        return tuple(VARIABLE.findall(term["template"]))
    if "reference" in term:
        return (term["reference"],)
    return ()


def term_value(term, row):
    allowed = {"term_type", "reference", "template", "constant", "datatype",
               "language", "function_execution"}
    require(set(term) <= allowed, "Unsupported term-map features")
    kinds = [k for k in ("reference", "template", "constant", "function_execution") if k in term]
    require(len(kinds) == 1, "Expected exactly one supported term map")
    kind = kinds[0]
    fields = dependencies(term)
    require(all(c in row for c in fields), "Trace references a nonexistent physical column")
    if any(not present(row[c]) for c in fields):
        return None
    typ = term["term_type"]
    require(typ in {"iri", "literal"}, "Unsupported RDF term type")
    if kind == "constant":
        value = str(term[kind])
    elif kind == "reference":
        value = row[term[kind]]
    elif kind == "template":
        template = term[kind]
        require(not any(c in VARIABLE.sub("", template) for c in "{}"),
                "Unsupported template syntax")
        value = VARIABLE.sub(lambda m: quote(row[m[1]], safe="") if typ == "iri"
                             else row[m[1]], template)
    else:
        function = term[kind]
        require(function["function_iri"] == GREL + "toUpperCase"
                and len(fields) == 1, "Unsupported function execution")
        value = row[fields[0]].upper()
    if typ == "iri":
        require(value.startswith(("http://", "https://", "urn:")) and
                not any(c.isspace() or c in '<>"{}|\\^' for c in value), "Invalid generated IRI")
        return URIRef(value)
    require(not (term.get("datatype") and term.get("language")), "Conflicting literal metadata")
    # Use the same RDFLib term representation as the graph scorers. This
    # does not claim to preserve raw engine lexical spellings.
    datatype = URIRef(term["datatype"]) if term.get("datatype") else None
    # Morph-KGC's Turtle output represents RDF 1.1 xsd:string literals
    # without an explicit datatype. RDFLib distinguishes the two Python
    # term representations, so emit the same representation in replay.
    # Do not coerce any other datatype or remove language annotations.
    if datatype == XSD.string:
        datatype = None
    return Literal(value, datatype=datatype, lang=term.get("language"))


def trace(ir):
    """Return events with physical record and POM provenance (1-based records).

    Compiler-derived CSV files are the actual input to the compiled maps.
    Their lineage to original source cells is a separate obligation for CM2.
    """
    sources = {s["id"]: s for s in ir["sources"]}
    maps = {tm["id"]: tm for tm in ir["triples_maps"]}
    require(len(maps) == len(ir["triples_maps"]), "Duplicate TriplesMap identifiers")
    require(len(sources) == len(ir["sources"]), "Duplicate logical source identifiers")
    require(set(ir) <= {"prefixes", "source_transformations", "sources", "triples_maps"},
            "Unsupported IR features for assertion replay")
    for tm in maps.values():
        require(set(tm) <= {"id", "logical_source", "subject_map", "predicate_object_maps"},
                "Unsupported TriplesMap features for assertion replay")
        for pom in tm["predicate_object_maps"]:
            require(set(pom) <= {"predicate_constant", "object_map"},
                    "Unsupported predicate-object-map features for assertion replay")
    rows = {}
    subjects = {}
    for tm in maps.values():
        source = tm["logical_source"]
        if source not in rows:
            spec = sources[source]
            require(spec["format"] == "csv", "Trace currently supports CSV only")
            _, rows[source] = records(Path(spec["access"]))
        subjects[tm["id"]] = [term_value(tm["subject_map"], row) for row in rows[source]]
        require(all(v is None or isinstance(v, URIRef) for v in subjects[tm["id"]]),
                "Only IRI subjects supported")
    events = []
    indexes = {}
    for tm in maps.values():
        source = tm["logical_source"]
        sid = tm["id"]
        sfields = dependencies(tm["subject_map"])
        for pom_idx, pom in enumerate(tm["predicate_object_maps"], 1):
            predicate = URIRef(pom["predicate_constant"])
            obj = pom["object_map"]
            parent = obj.get("parent_triples_map")
            if parent:
                require(set(obj) <= {"term_type", "parent_triples_map", "join_conditions"}
                        and obj["term_type"] == "iri", "Unsupported parent object map")
                target = maps[parent]["logical_source"]
                conditions = obj["join_conditions"]
                require(bool(conditions), "Join without conditions")
                children = tuple(c["child"] for c in conditions)
                parents = tuple(c["parent"] for c in conditions)
                idx_key = (parent, parents)
                if idx_key not in indexes:
                    lookup = defaultdict(list)
                    for k, row in enumerate(rows[target]):
                        values = tuple(row[c] for c in parents)
                        if subjects[parent][k] is not None and all(map(present, values)):
                            lookup[values].append(k)
                    indexes[idx_key] = lookup
                for k, row in enumerate(rows[source]):
                    s = subjects[sid][k]
                    values = tuple(row[c] for c in children)
                    if s is None or not all(map(present, values)):
                        continue
                    for j in indexes[idx_key].get(values, ()):
                        events.append(Event((s, predicate, subjects[parent][j]), source, k+1,
                                            sid, pom_idx, sfields, children, target, j+1, parents))
            else:
                for k, row in enumerate(rows[source]):
                    s = subjects[sid][k]
                    if s is None:
                        continue
                    o = term_value(obj, row)
                    if o is not None:
                        events.append(Event((s, predicate, o), source, k+1, sid, pom_idx,
                                            sfields, dependencies(obj)))
    return events


def audit(events, graph: Graph):
    support = {e.triple for e in events}
    actual = set(graph)
    # Restrict existing typed-number equivalence to the SAME decimal datatype.
    # Preserve exact mismatch evidence and all original event terms. Counting
    # distinct terms per value prevents hiding extra lexical variants.
    def key(triple):
        subject, predicate, obj = triple
        if isinstance(obj, Literal) and obj.datatype == XSD.decimal:
            return (subject, predicate, XSD.decimal, value_key(obj, {}))
        return (subject, predicate, None, ("term", obj))
    replay_keys = Counter(key(triple) for triple in support)
    graph_keys = Counter(key(triple) for triple in actual)

    def sample(values):
        return sorted(tuple(t.n3() for t in triple) for triple in values)[:20]
    return {"events": len(events), "distinct_traced_assertions": len(support),
            "materialized_assertions": len(actual),
            "trace_only_count": len(support - actual), "graph_only_count": len(actual - support),
            "trace_only_examples": sample(support - actual),
            "graph_only_examples": sample(actual - support),
            "exact_support_sets_equal": support == actual,
            "support_sets_equal": replay_keys == graph_keys,
            "equivalent_trace_only_count": sum((replay_keys - graph_keys).values()),
            "equivalent_graph_only_count": sum((graph_keys - replay_keys).values()),
            "equivalence_policy": "same-datatype-well-typed-decimal-value-v1",
            "note": "Exact counts retain RDF term discrepancies. Support parity permits one-to-one same-datatype decimal value equivalence; no event multiplicities or RDF terms are changed."}


def cn4(events):
    counts = Counter(e.triple for e in events)
    n, distinct = len(events), len(counts)
    return {"score": distinct/n if n else None, "events": n,
            "policy": "compiled-csv-pom-record-join-multiset-v1",
            "identity": "RDFLib triple identity in default graph; no named graphs",
            "multiplicity_unit": "one POM/child-record/matching-parent-record combination",
            "distinct_assertions": distinct, "duplicate_events": n-distinct,
            "duplicate_statements": sum(v > 1 for v in counts.values()),
            "examples": [{"triple": [t.n3() for t in k], "events": v}
                         for k, v in sorted(counts.items(), key=lambda kv: tuple(t.n3() for t in kv[0]))
                         if v > 1][:20]}


def cn5_exact(triples):
    """CN5 aggregation with exact RDF-term equivalence only.

    Exclude rdf:type (a class assignment, not a mapped property value).
    E1 caller supplies a multiset; E2 caller supplies the distinct graph.
    Full benchmark equivalence (especially source-entity normalization)
    is not claimed here.
    """
    pairs = defaultdict(list)
    for s, p, o in triples:
        if p != RDF.type:
            pairs[(s, p)].append(o)
    by_property = defaultdict(lambda: {"pairs": 0, "concise_pairs": 0, "excess_values": 0})
    for (_, p), values in pairs.items():
        excess = len(values) - len(set(values))
        entry = by_property[str(p)]
        entry["pairs"] += 1
        entry["concise_pairs"] += int(excess == 0)
        entry["excess_values"] += excess
    for entry in by_property.values():
        entry["score"] = entry["concise_pairs"] / entry["pairs"]
    n = len(pairs)
    good = sum(e["concise_pairs"] for e in by_property.values())
    return {"micro": good/n if n else None,
            "macro": sum(e["score"] for e in by_property.values()) / len(by_property) if by_property else None,
            "applicable_pairs": n, "redundant_pairs": n-good,
            "excess_values": sum(e["excess_values"] for e in by_property.values()),
            "per_property": dict(sorted(by_property.items())),
            "equivalence": "exact RDFLib term identity only; no entity-identity normalization"}
