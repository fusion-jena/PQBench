"""Conservative source-FK subject co-reference proofs.

This is identity evidence only. Never change compiler IR, RDF assertions,
join targets, source obligations, or CQ answers. A foreign-key subject map
may supply additional types and repeat the target's identifier literal on
a subject already minted by a verified target-record constructor. No
class-name or property-name matching heuristic is used.
"""
from collections import Counter
from pathlib import Path

from rdflib import Literal, RDF, URIRef
from rdflib.namespace import XSD

from kgc_eval.benchmark_contracts import checked_file
from kgc_eval.evaluation.source_identity import VARIABLE, records, subject_iri
from kgc_eval.evaluation.source_equivalence import unique_nonempty_index


def subject_aliases(spec, source_root, ir, *, graph=None, prepared=None,
                    foreign_keys=None):
    """Return map-level proofs for direct, single-key, type/identifier-only aliases.

    By default use the existing GTFS source relationship declarations, not
    the reference mapping. Other schemas can supply explicit declarations.
    Reject derived/prepared keys, dangling foreign keys, ambiguous target
    roles, incompatible constructors and missing observed type witnesses.
    """
    if spec is None:
        return {}
    if foreign_keys is None:
        from kgc_eval.evaluation.information_units import RELATIONS, ROLES
        foreign_keys = {
            field: target for field, target in RELATIONS.items()
            if any(r.id == ROLES.get(field[0]) and field[0] in r.tables
                   and r.cardinality == "record" for r in spec.roles)
        }
    if any(op.get("operation") != "enum_iri_column"
           for op in ir.get("source_transformations", [])):
        return {}
    prepared = prepared or {}
    root = Path(source_root)
    roles = {r.id: r for r in spec.roles}
    paths = {s["id"]: Path(s["access"]) for s in ir["sources"]}
    maps = ir["triples_maps"]
    verified = {}
    derived = {(op["source"], op["derived_column"])
               for op in ir.get("source_transformations", [])}

    def rows(source):
        if source in prepared:
            raise ValueError("Prepared alias source")
        if source not in verified:
            header, original = records(checked_file(root, source))
            actual_header, actual = records(paths[source])
            if not set(header) <= set(actual_header):
                raise ValueError("Missing original fields")
            def projected(items):
                return Counter(tuple(r[c] for c in header) for r in items)
            if projected(original) != projected(actual):
                raise ValueError("Changed original rows")
            verified[source] = (header, original)
        return verified[source]

    def constructor(tm):
        sm = tm["subject_map"]
        template = sm.get("template", "")
        fields = VARIABLE.findall(template)
        if (sm.get("term_type") != "iri" or len(fields) != 1
                or any(k in sm for k in ("constant", "reference", "function_execution"))
                or any(c in VARIABLE.sub("", template) for c in "{}")
                or (tm["logical_source"], fields[0]) in derived):
            return None
        # A tuple of the literal segments preserves exact constructor shape.
        return fields[0], tuple(VARIABLE.split(template)[::2])

    def types(tm):
        return {URIRef(p["object_map"]["constant"])
                for p in tm["predicate_object_maps"]
                if p["predicate_constant"] == str(RDF.type)
                and p["object_map"].get("term_type") == "iri"
                and "constant" in p["object_map"]}

    def witnessed(iri, classes):
        return bool(classes) and (graph is None or all(
            (URIRef(iri), RDF.type, cls) in graph for cls in classes))

    def identifier_signature(pom, field):
        """Only direct lexical key literals, no child attributes or functions."""
        obj = pom["object_map"]
        if (pom["predicate_constant"] == str(RDF.type)
                or obj.get("term_type") != "literal"
                or obj.get("reference") != field
                or set(obj) - {"term_type", "reference", "datatype"}
                or obj.get("datatype") not in (None, str(XSD.string))):
            return None
        return pom["predicate_constant"], obj.get("datatype")

    def identifier_witnessed(iri, signatures, value):
        if graph is None:
            return True
        # RDF 1.1 plain and xsd:string literals have the same term meaning.
        return all(any((URIRef(iri), URIRef(pred), literal) in graph
                       for literal in (Literal(value), Literal(value, datatype=XSD.string)))
                   for pred, _ in signatures)

    proofs = {}
    for tm in maps:
        source = tm["logical_source"]
        try:
            shape = constructor(tm)
            if not shape or source in prepared:
                continue
            fk, segments = shape
            role = roles.get(foreign_keys.get((source, fk)))
            if (role is None or role.cardinality != "record"
                    or len(role.tables) != 1 or len(role.key) != 1
                    or any(r.cardinality == "record" and source in r.tables
                           and list(r.key) == [fk] for r in spec.roles)):
                continue
            target, = role.tables
            pk, = role.key
            # Additional assertions may be types or exact repetitions of
            # the target's own key literal. No arbitrary child fields,
            # object relationships, or transformed identifiers are admitted.
            poms = tm["predicate_object_maps"]
            alias_types = types(tm)
            identifier_signatures = set()
            valid = bool(alias_types)
            for pom in poms:
                if pom["predicate_constant"] == str(RDF.type):
                    if (pom["object_map"].get("term_type") != "iri"
                            or "constant" not in pom["object_map"]):
                        valid = False
                else:
                    signature = identifier_signature(pom, fk)
                    if signature is None:
                        valid = False
                    else:
                        identifier_signatures.add(signature)
            if not valid:
                continue
            header, original = rows(source)
            target_header, target_rows = rows(target)
            if fk not in header or pk not in target_header:
                continue
            index = unique_nonempty_index(target_rows, pk)
            if index is None or not index:
                continue
            values = {r[fk] for r in original if r[fk]}
            if not values or not values <= index.keys():
                continue
            anchors = [a for a in maps if a["id"] != tm["id"]
                       and a["logical_source"] == target
                       and constructor(a) == (pk, segments) and types(a)
                       and identifier_signatures <= {
                           identifier_signature(p, pk)
                           for p in a["predicate_object_maps"]}]
            if not anchors:
                continue
            # All anchor maps must use the identical constructor. Only
            # accept values whose two actual type emissions are witnessed.
            by_value = {}
            for value in sorted(values):
                iri = subject_iri(tm["subject_map"], {fk: value})
                if (not witnessed(iri, alias_types)
                        or not identifier_witnessed(iri, identifier_signatures, value)
                        or not any(
                    subject_iri(a["subject_map"], index[value]) == iri
                    and witnessed(iri, types(a)) for a in anchors)):
                    break
                by_value[value] = iri
            if len(by_value) != len(values):
                continue
            proofs[tm["id"]] = {
                "source": source, "foreign_key": fk, "target_source": target,
                "target_key": pk, "target_role": role.id,
                "anchor_maps": sorted(a["id"] for a in anchors),
                "repeated_identifier_literals": [
                    {"predicate": pred, "datatype": dtype}
                    for pred, dtype in sorted(identifier_signatures,
                                              key=lambda x: (x[0], x[1] or ""))
                ],
                "checked_source_rows": len(original),
                "checked_target_rows": len(target_rows),
                "values": by_value,
            }
        except (ValueError, KeyError, OSError):
            # Leave unsupported maps to the ordinary conservative path.
            continue
    return proofs
