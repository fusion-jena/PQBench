from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Iterable

from rdflib import BNode, Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from kgc_eval.blinkg_adapter.ontology_validation import (
    _rdf_format,
    load_ontology_index,
)
from kgc_eval.blinkg_adapter.validation import MappingValidationError


def _add_edge(edges: dict[str, set[str]], child: URIRef, parent: URIRef) -> None:
    edges.setdefault(str(child), set()).add(str(parent))


def _freeze_map(values: dict[str, set[str]]) -> dict[str, frozenset[str]]:
    return {key: frozenset(items) for key, items in values.items() if items}


def _sorted_map(values: dict[str, frozenset[str]]) -> dict[str, list[str]]:
    """Return a deterministic JSON-friendly representation of a closure mapping."""
    return {
        key: sorted(items)
        for key, items in sorted(values.items())
        if items
    }


def _transitive_super_closure(
    direct: dict[str, set[str]],
    *,
    nodes: Iterable[str] = (),
) -> dict[str, frozenset[str]]:
    """Return non-reflexive transitive super-node closure for a directed hierarchy."""
    all_nodes = set(nodes) | set(direct)
    for parents in direct.values():
        all_nodes.update(parents)

    closure: dict[str, frozenset[str]] = {}
    for node in all_nodes:
        visited: set[str] = set()
        stack = list(direct.get(node, set()))
        while stack:
            parent = stack.pop()
            if parent in visited:
                continue
            visited.add(parent)
            stack.extend(direct.get(parent, set()) - visited)
        visited.discard(node)
        if visited:
            closure[node] = frozenset(visited)
    return closure


def _pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left <= right else (right, left)


def _named_list_members(graph: Graph, head: object) -> list[str]:
    if not isinstance(head, (BNode, URIRef)):
        return []
    try:
        values = list(graph.items(head))
    except ValueError:
        return []
    return [str(value) for value in values if isinstance(value, URIRef)]


def _inherit_property_kind(
    declared: set[str],
    properties: set[str],
    superproperties: dict[str, frozenset[str]],
) -> frozenset[str]:
    """Propagate an explicitly declared property kind through subproperty closure."""
    effective = set(declared)
    for prop in properties:
        lineage = {prop} | set(superproperties.get(prop, frozenset()))
        if lineage & declared:
            effective.add(prop)
    return frozenset(effective)


@dataclass(frozen=True)
class OntologyClosure:
    """RDFS/OWL schema closure needed by criterion-level mapping consistency.

    Only named classes and properties are included. Anonymous class expressions in
    domain/range axioms are counted separately so downstream consistency checks can
    report them as unsupported/unknown instead of silently treating them as named
    constraints. Remote ``owl:imports`` are deliberately not followed.
    """

    files: tuple[Path, ...]
    classes: frozenset[str]
    properties: frozenset[str]
    direct_superclasses: dict[str, frozenset[str]]
    superclasses: dict[str, frozenset[str]]
    direct_superproperties: dict[str, frozenset[str]]
    superproperties: dict[str, frozenset[str]]
    declared_domains: dict[str, frozenset[str]]
    declared_ranges: dict[str, frozenset[str]]
    effective_domains: dict[str, frozenset[str]]
    effective_ranges: dict[str, frozenset[str]]
    direct_disjoint_pairs: frozenset[tuple[str, str]]
    declared_object_properties: frozenset[str]
    declared_datatype_properties: frozenset[str]
    declared_annotation_properties: frozenset[str]
    effective_object_properties: frozenset[str]
    effective_datatype_properties: frozenset[str]
    effective_annotation_properties: frozenset[str]
    anonymous_domain_axioms: int = 0
    anonymous_range_axioms: int = 0

    def ancestors(self, class_iri: str, *, include_self: bool = True) -> frozenset[str]:
        values = set(self.superclasses.get(class_iri, frozenset()))
        if include_self:
            values.add(class_iri)
        return frozenset(values)

    def superproperty_set(
        self,
        property_iri: str,
        *,
        include_self: bool = True,
    ) -> frozenset[str]:
        values = set(self.superproperties.get(property_iri, frozenset()))
        if include_self:
            values.add(property_iri)
        return frozenset(values)

    def domains(self, property_iri: str) -> frozenset[str]:
        return self.effective_domains.get(property_iri, frozenset())

    def ranges(self, property_iri: str) -> frozenset[str]:
        return self.effective_ranges.get(property_iri, frozenset())

    def property_kinds(self, property_iri: str) -> frozenset[str]:
        """Return effective OWL property kinds known for ``property_iri``.

        Generic ``rdf:Property`` declarations intentionally yield an empty set: they
        do not establish whether values are entities or literals.
        """
        kinds: set[str] = set()
        if property_iri in self.effective_object_properties:
            kinds.add("object")
        if property_iri in self.effective_datatype_properties:
            kinds.add("datatype")
        if property_iri in self.effective_annotation_properties:
            kinds.add("annotation")
        return frozenset(kinds)

    def disjoint_witnesses(self, left_class: str, right_class: str) -> frozenset[tuple[str, str]]:
        """Return disjoint ancestor pairs that make two named classes incompatible."""
        left_ancestors = self.ancestors(left_class)
        right_ancestors = self.ancestors(right_class)
        witnesses = {
            _pair(left, right)
            for left in left_ancestors
            for right in right_ancestors
            if left != right and _pair(left, right) in self.direct_disjoint_pairs
        }
        return frozenset(witnesses)

    def are_disjoint(self, left_class: str, right_class: str) -> bool:
        return bool(self.disjoint_witnesses(left_class, right_class))

    def to_dict(self) -> dict[str, object]:
        """Serialize the actual named-term closure as a deterministic JSON object.

        Transitive hierarchy maps are non-reflexive. Effective domains and ranges
        include axioms inherited from superproperties. Disjointness is intentionally
        stored only as its explicit/named basis; inherited descendant incompatibility
        is reconstructed with :meth:`are_disjoint` from the class closure rather than
        materializing the potentially very large descendant cross-product.
        """
        return {
            "format_version": 2,
            "files": [path.name for path in self.files],
            "classes": sorted(self.classes),
            "properties": sorted(self.properties),
            "direct_superclasses": _sorted_map(self.direct_superclasses),
            "transitive_superclasses": _sorted_map(self.superclasses),
            "direct_superproperties": _sorted_map(self.direct_superproperties),
            "transitive_superproperties": _sorted_map(self.superproperties),
            "declared_domains": _sorted_map(self.declared_domains),
            "effective_domains": _sorted_map(self.effective_domains),
            "declared_ranges": _sorted_map(self.declared_ranges),
            "effective_ranges": _sorted_map(self.effective_ranges),
            "property_kinds": {
                "declared_object_properties": sorted(self.declared_object_properties),
                "declared_datatype_properties": sorted(self.declared_datatype_properties),
                "declared_annotation_properties": sorted(self.declared_annotation_properties),
                "effective_object_properties": sorted(self.effective_object_properties),
                "effective_datatype_properties": sorted(self.effective_datatype_properties),
                "effective_annotation_properties": sorted(self.effective_annotation_properties),
            },
            "direct_disjoint_pairs": [
                [left, right]
                for left, right in sorted(self.direct_disjoint_pairs)
            ],
            "unsupported_axioms": {
                "anonymous_domain_axioms": self.anonymous_domain_axioms,
                "anonymous_range_axioms": self.anonymous_range_axioms,
            },
            "semantics": {
                "transitive_hierarchies_are_non_reflexive": True,
                "effective_domain_range_inherit_from_superproperties": True,
                "effective_property_kinds_inherit_from_superproperties": True,
                "generic_rdf_property_kind": "unknown",
                "disjointness_materialization": "direct_named_pairs_only",
                "inherited_disjointness": "computed from class ancestors at evaluation time",
                "remote_owl_imports_followed": False,
            },
        }

    def summary(self) -> dict[str, object]:
        return {
            "files": [path.name for path in self.files],
            "classes": len(self.classes),
            "properties": len(self.properties),
            "direct_subclass_relations": sum(len(values) for values in self.direct_superclasses.values()),
            "subclass_closure_relations": sum(len(values) for values in self.superclasses.values()),
            "direct_subproperty_relations": sum(len(values) for values in self.direct_superproperties.values()),
            "subproperty_closure_relations": sum(len(values) for values in self.superproperties.values()),
            "declared_domain_assignments": sum(len(values) for values in self.declared_domains.values()),
            "effective_domain_assignments": sum(len(values) for values in self.effective_domains.values()),
            "declared_range_assignments": sum(len(values) for values in self.declared_ranges.values()),
            "effective_range_assignments": sum(len(values) for values in self.effective_ranges.values()),
            "declared_object_properties": len(self.declared_object_properties),
            "declared_datatype_properties": len(self.declared_datatype_properties),
            "declared_annotation_properties": len(self.declared_annotation_properties),
            "effective_object_properties": len(self.effective_object_properties),
            "effective_datatype_properties": len(self.effective_datatype_properties),
            "effective_annotation_properties": len(self.effective_annotation_properties),
            "direct_disjoint_pairs": len(self.direct_disjoint_pairs),
            "anonymous_domain_axioms": self.anonymous_domain_axioms,
            "anonymous_range_axioms": self.anonymous_range_axioms,
        }


def build_ontology_closure(
    ontology_paths: list[Path] | tuple[Path, ...],
) -> OntologyClosure:
    """Build the named-class/property closure required by CS1.

    The closure includes:
    - transitive ``rdfs:subClassOf`` and ``rdfs:subPropertyOf`` relations;
    - named ``owl:equivalentClass`` / ``owl:equivalentProperty`` as mutual edges;
    - domains and ranges inherited from superproperties;
    - explicit OWL object/datatype/annotation property kinds inherited through
      the subproperty hierarchy;
    - explicit disjointness from ``owl:disjointWith``, ``owl:AllDisjointClasses``
      and named members of ``owl:disjointUnionOf``.

    Disjointness inheritance is evaluated lazily through class ancestors by
    :meth:`OntologyClosure.are_disjoint`, avoiding a potentially very large
    materialized cross-product of descendant classes.
    """
    paths = tuple(sorted({Path(path).resolve() for path in ontology_paths}, key=str))
    if not paths:
        raise MappingValidationError("No ontology files were supplied for closure construction.")

    index = load_ontology_index(paths)

    direct_superclasses: dict[str, set[str]] = {}
    direct_superproperties: dict[str, set[str]] = {}
    declared_domains: dict[str, set[str]] = {}
    declared_ranges: dict[str, set[str]] = {}
    disjoint_pairs: set[tuple[str, str]] = set()
    declared_object_properties: set[str] = set()
    declared_datatype_properties: set[str] = set()
    declared_annotation_properties: set[str] = set()
    anonymous_domain_axioms = 0
    anonymous_range_axioms = 0

    for path in paths:
        graph = Graph()
        try:
            graph.parse(path, format=_rdf_format(path))
        except Exception as exc:
            raise MappingValidationError(f"Could not parse ontology {path}: {exc}") from exc

        for prop in graph.subjects(RDF.type, OWL.ObjectProperty):
            if isinstance(prop, URIRef):
                declared_object_properties.add(str(prop))
        for prop in graph.subjects(RDF.type, OWL.DatatypeProperty):
            if isinstance(prop, URIRef):
                declared_datatype_properties.add(str(prop))
        for prop in graph.subjects(RDF.type, OWL.AnnotationProperty):
            if isinstance(prop, URIRef):
                declared_annotation_properties.add(str(prop))

        for child, parent in graph.subject_objects(RDFS.subClassOf):
            if isinstance(child, URIRef) and isinstance(parent, URIRef):
                _add_edge(direct_superclasses, child, parent)

        for left, right in graph.subject_objects(OWL.equivalentClass):
            if isinstance(left, URIRef) and isinstance(right, URIRef):
                _add_edge(direct_superclasses, left, right)
                _add_edge(direct_superclasses, right, left)

        for child, parent in graph.subject_objects(RDFS.subPropertyOf):
            if isinstance(child, URIRef) and isinstance(parent, URIRef):
                _add_edge(direct_superproperties, child, parent)

        for left, right in graph.subject_objects(OWL.equivalentProperty):
            if isinstance(left, URIRef) and isinstance(right, URIRef):
                _add_edge(direct_superproperties, left, right)
                _add_edge(direct_superproperties, right, left)

        for prop, domain in graph.subject_objects(RDFS.domain):
            if not isinstance(prop, URIRef):
                continue
            if isinstance(domain, URIRef):
                declared_domains.setdefault(str(prop), set()).add(str(domain))
            else:
                anonymous_domain_axioms += 1

        for prop, range_class in graph.subject_objects(RDFS.range):
            if not isinstance(prop, URIRef):
                continue
            if isinstance(range_class, URIRef):
                declared_ranges.setdefault(str(prop), set()).add(str(range_class))
            else:
                anonymous_range_axioms += 1

        for left, right in graph.subject_objects(OWL.disjointWith):
            if isinstance(left, URIRef) and isinstance(right, URIRef) and left != right:
                disjoint_pairs.add(_pair(str(left), str(right)))

        for node in graph.subjects(RDF.type, OWL.AllDisjointClasses):
            members_head = graph.value(node, OWL.members)
            if members_head is None:
                members_head = graph.value(node, OWL.distinctMembers)
            members = _named_list_members(graph, members_head)
            for left, right in combinations(members, 2):
                disjoint_pairs.add(_pair(left, right))

        for _union_class, members_head in graph.subject_objects(OWL.disjointUnionOf):
            members = _named_list_members(graph, members_head)
            for left, right in combinations(members, 2):
                disjoint_pairs.add(_pair(left, right))

    classes = set(index.classes)
    properties = set(index.properties)

    subclass_closure = _transitive_super_closure(
        direct_superclasses,
        nodes=classes,
    )
    subproperty_closure = _transitive_super_closure(
        direct_superproperties,
        nodes=properties,
    )

    effective_domains: dict[str, set[str]] = {}
    effective_ranges: dict[str, set[str]] = {}
    all_properties = properties | set(direct_superproperties) | set(declared_domains) | set(declared_ranges)

    for prop in all_properties:
        lineage = {prop} | set(subproperty_closure.get(prop, frozenset()))
        domains: set[str] = set()
        ranges: set[str] = set()
        for candidate in lineage:
            domains.update(declared_domains.get(candidate, set()))
            ranges.update(declared_ranges.get(candidate, set()))
        if domains:
            effective_domains[prop] = domains
        if ranges:
            effective_ranges[prop] = ranges

    effective_object_properties = _inherit_property_kind(
        declared_object_properties,
        all_properties,
        subproperty_closure,
    )
    effective_datatype_properties = _inherit_property_kind(
        declared_datatype_properties,
        all_properties,
        subproperty_closure,
    )
    effective_annotation_properties = _inherit_property_kind(
        declared_annotation_properties,
        all_properties,
        subproperty_closure,
    )

    return OntologyClosure(
        files=paths,
        classes=frozenset(classes),
        properties=frozenset(properties),
        direct_superclasses=_freeze_map(direct_superclasses),
        superclasses=subclass_closure,
        direct_superproperties=_freeze_map(direct_superproperties),
        superproperties=subproperty_closure,
        declared_domains=_freeze_map(declared_domains),
        declared_ranges=_freeze_map(declared_ranges),
        effective_domains=_freeze_map(effective_domains),
        effective_ranges=_freeze_map(effective_ranges),
        direct_disjoint_pairs=frozenset(disjoint_pairs),
        declared_object_properties=frozenset(declared_object_properties),
        declared_datatype_properties=frozenset(declared_datatype_properties),
        declared_annotation_properties=frozenset(declared_annotation_properties),
        effective_object_properties=effective_object_properties,
        effective_datatype_properties=effective_datatype_properties,
        effective_annotation_properties=effective_annotation_properties,
        anonymous_domain_axioms=anonymous_domain_axioms,
        anonymous_range_axioms=anonymous_range_axioms,
    )
