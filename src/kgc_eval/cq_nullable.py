"""Recognize blanks encoded by absent RDF literals on an existing subject."""
from pathlib import Path

from rdflib import Literal, RDF, URIRef
from rdflib.exceptions import ParserError
from rdflib.plugins.parsers.notation3 import BadSyntax

from kgc_eval import cq_shared as shared
from kgc_eval.benchmark_contracts import ContractError
from kgc_eval.blinkg_adapter.validation import MappingValidationError
from kgc_eval.evaluation.source_identity import subject_iri


def blank_omission_evidence(
    row: dict, mapping_rows: list[dict], prefixes: dict, records: list[dict], graph_path: Path,
) -> dict | None:
    """Certify one direct attribute on the observed materialization.

    The proof concerns field presence only. It never supplies source values,
    per-subject exceptions or missing entities to the generated query.
    """
    reference = shared.data_reference(row)
    if not reference or any(row.get(k, "").strip() for k in (
            "Join", "Related Entity Class", "Function Name", "Function Output",
            "Language Annotations")) or row.get("Object Term Type", "").strip() not in {"", "rr:Literal"}:
        return None
    _, column = reference
    template = row["Subject Generation"]
    fields = shared.TEMPLATE.findall(template)
    if not fields or column in fields:
        return None

    predicate = shared.rdf_iri(row["Ontology Property"], prefixes)
    owner_prefix = template.partition("{")[0]
    for other in mapping_rows:
        if other["_line"] == row["_line"] or not other["Ontology Property"]:
            continue
        try:
            other_predicate = shared.rdf_iri(other["Ontology Property"], prefixes)
        except MappingValidationError:
            return None
        if other_predicate != predicate:
            continue
        # Disjoint fixed IRI prefixes prove another producer cannot supply
        # this property on one of our owners. Otherwise stay conservative.
        other_prefix = other["Subject Generation"].partition("{")[0]
        if owner_prefix.startswith(other_prefix) or other_prefix.startswith(owner_prefix):
            return None

    owners = {}
    for record in records:
        if not isinstance(record.get(column), str):
            return None
        try:
            owner = URIRef(subject_iri({"term_type": "iri", "template": template}, record))
        except ContractError:
            return None
        if owner in owners:
            return None
        owners[owner] = record[column] == ""
    if not any(owners.values()):
        return None

    try:
        graph = shared.load_graph(graph_path)
    except (OSError, ParserError, BadSyntax, UnicodeError):
        # The regular execution path reports unreadable or malformed graphs.
        return None
    cls = URIRef(shared.rdf_iri(row["Entity Class"], prefixes))
    if set(graph.subjects(RDF.type, cls)) != owners.keys():
        return None
    prop = URIRef(predicate)
    datatype = row.get("Datatype", "").strip()
    expected_type = shared.rdf_iri(datatype, prefixes) if datatype else shared.XSD_STRING
    omitted = 0
    for owner, blank in owners.items():
        terms = list(graph.objects(owner, prop))
        if not terms:
            if not blank:
                return None
            omitted += 1
            continue
        if len(terms) != 1 or not isinstance(terms[0], Literal):
            return None
        term = terms[0]
        if term.language or str(term.datatype or shared.XSD_STRING) != expected_type:
            return None
    if omitted:
        return {"policy": "direct-literal-blank-omission-v1", "mapping_line": row["_line"],
                "verified_owners": len(owners), "omitted_blanks": omitted}
    return None


def blank_if_unbound(term):
    """Decode a certified absent literal without replacing a bound RDF term."""
    return shared.ScalarCall("coalesce", (term, shared.literal("")))
