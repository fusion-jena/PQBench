"""Isolated, domain-independent RDFLib SELECT executor for shared QueryIR.

The parent process supplies a safely rendered SPARQL query, owns the hard
timeout, and performs source-identity normalization. This worker knows neither
GTFS nor BLINKG mappings. It returns RDF terms with explicit kinds.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from rdflib import BNode, Literal, URIRef
from kgc_eval import cq_shared as shared


def encode_term(term):
    if term is None:
        return {"kind": "unbound", "value": None}
    if isinstance(term, URIRef):
        return {"kind": "iri", "value": str(term)}
    if isinstance(term, Literal):
        return {
            "kind": "literal",
            "value": str(term),
            "datatype": str(term.datatype) if term.datatype else None,
            "language": term.language,
        }
    if isinstance(term, BNode):
        return {"kind": "bnode", "value": str(term)}
    raise ValueError(f"Unbound or unsupported RDF term: {term!r}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, required=True)
    p.add_argument("--query", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--select", nargs="+", required=True)
    a = p.parse_args()
    for name in a.select:
        shared.var(name)
    graph = shared.load_graph(str(a.graph.resolve()))
    results = graph.query(a.query.read_text(encoding="utf-8"))
    if results.type != "SELECT":
        raise ValueError("Shared QueryIR requires SELECT results")
    columns = [str(var) for var in results.vars]
    if columns != a.select:
        raise ValueError(f"Unexpected projection: {columns!r}, expected {a.select!r}")
    records = []
    for row in results:
        if len(row) != len(columns):
            raise ValueError("Inconsistent SELECT row width")
        records.append([encode_term(term) for term in row])
    a.out.write_text(
        json.dumps({"columns": columns, "rows": records}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
