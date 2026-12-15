"""Turtle output that preserves the lexical precision of xsd:double literals.

RDFLib's default Turtle serializer abbreviates xsd:double numbers to six
fractional places in scientific notation. For GTFS geographic coordinates this
silently changes numeric values. Explicit typed literals retain their original
lexical representation while remaining valid Turtle.
"""
from pathlib import Path

from rdflib import Graph, Literal
from rdflib.namespace import XSD
from rdflib.plugins.serializers.turtle import TurtleSerializer


class PrecisionTurtleSerializer(TurtleSerializer):
    """Use full-precision explicit typed literals for xsd:double values."""

    def label(self, node, position):
        if isinstance(node, Literal) and node.datatype == XSD.double:
            return node.n3()
        return super().label(node, position)


def serialize_precision_turtle(graph: Graph, out_path: Path) -> None:
    """Write a Turtle graph without RDFLib's lossy numeric abbreviation."""
    with Path(out_path).open("wb") as output:
        PrecisionTurtleSerializer(graph).serialize(output)
