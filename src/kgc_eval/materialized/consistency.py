"""Criterion-level diagnostics on RDF assertions, independent of reasoner execution.

These checks use the documented named-term closure, not complete OWL reasoning.
Counts are per (assertion, criterion); an assertion can violate several criteria.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pandas as pd
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from kgc_eval.blinkg_adapter.mapping_consistency import (
    CRITERION_NAMES, _class_constraint_status, _datatype_constraint_status,
    _entity_range_status, _literal_ranges, _property_kind_status, summarize_cs1,
)
from kgc_eval.blinkg_adapter.ontology_closure import OntologyClosure
from kgc_eval.blinkg_adapter.ontology_validation import _rdf_format


def assertion_consistency_report(graph_path: Path, closure: OntologyClosure) -> pd.DataFrame:
    graph = Graph().parse(graph_path, format=_rdf_format(graph_path))
    # Include ontology individuals as context, but report only candidate assertions.
    context = Graph()
    for path in closure.files:
        context.parse(path, format=_rdf_format(path))
    context += graph
    types = defaultdict(set)
    for subject, cls in context.subject_objects(RDF.type):
        if isinstance(cls, URIRef):
            types[subject].update(closure.ancestors(str(cls)))
    # Named domain/range entailments contribute to type-clash checks. They are
    # not used to declare a domain/range mapping choice semantically correct.
    for subject, prop, obj in context:
        types[subject].update(c for c in closure.domains(str(prop)) if not _literal_ranges(frozenset({c})))
        if not isinstance(obj, Literal):
            types[obj].update(c for c in closure.ranges(str(prop)) if not _literal_ranges(frozenset({c})))
    for node in list(types):
        types[node] = set().union(*(closure.ancestors(c) for c in types[node]))

    rows = []
    columns = ["Assertion ID", "Subject", "Predicate", "Object", "Criterion ID", "Criterion", "Status", "Detail"]

    def add(triple, criterion, status, detail):
        s, p, o = triple
        assertion = " ".join(term.n3() for term in triple) + " ."
        rows.append(dict(zip(columns, [assertion, s.n3(), p.n3(), o.n3(), criterion, CRITERION_NAMES[criterion], status, detail])))

    def conflict(node):
        known = types[node]
        return sorted((a, b) for a, b in closure.direct_disjoint_pairs if a in known and b in known)

    for triple in sorted(graph, key=lambda t: tuple(term.n3() for term in t)):
        s, p, o = triple
        if p == RDF.type and isinstance(o, URIRef):
            witnesses = conflict(s)
            status = "incompatible" if witnesses else "compatible" if str(o) in closure.classes else "unknown"
            add(triple, "CS-disjoint", status, f"Named type-closure conflicts: {witnesses}" if witnesses else "No named disjointness conflict detected; full OWL satisfiability is not established.")
            continue
        mode = "literal" if isinstance(o, Literal) else "entity"
        add(triple, "CS-pkind", *_property_kind_status(str(p), mode, closure))
        domains = closure.domains(str(p))
        # All known subject types must be considered: one matching type cannot
        # conceal a second type disjoint with the required domain.
        domain_checks = [_class_constraint_status(c, domains, closure) for c in sorted(types[s])]
        selected = next((check for status in ("incompatible", "compatible", "unknown") for check in domain_checks if check[0] == status), ("unknown", "No named subject type available."))
        add(triple, "CS-domain", *selected)
        if isinstance(o, Literal):
            dtype = str(RDF.langString if o.language else o.datatype or XSD.string)
            if getattr(o, "ill_typed", False):
                add(triple, "CS-dtype", "incompatible", f"Invalid lexical form for {dtype}.")
            else:
                add(triple, "CS-dtype", *_datatype_constraint_status(dtype, closure.ranges(str(p))))
            if o.language:
                add(triple, "CS-lang", "compatible", "Language annotation is attached to an RDF language-tagged literal.")
        else:
            add(triple, "CS-range", *_entity_range_status(types[o], closure.ranges(str(p)), closure))
    return pd.DataFrame(rows, columns=columns)


def summarize_assertions(report: pd.DataFrame) -> dict:
    summary = summarize_cs1(report)
    incompatible = report[report["Status"] == "incompatible"]
    summary.update({
        "Ninc_total": len(incompatible),
        "Naffected": int(incompatible["Assertion ID"].nunique()),
        "Nassertions_checked": int(report["Assertion ID"].nunique()),
        "scope": "Named-term closure diagnostics on candidate assertions; not a logical consistency verdict. Blank-node IDs are local to this report.",
    })
    return summary
