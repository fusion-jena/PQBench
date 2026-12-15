from __future__ import annotations

from pathlib import Path

from rdflib import Graph

from kgc_eval.materialization.precision_turtle import serialize_precision_turtle


class MaterializationError(RuntimeError):
    pass


def validate_turtle(path: Path) -> None:
    """Fail early if the generated RML is not valid Turtle/RDF."""
    graph = Graph()
    graph.parse(str(path), format="turtle")


def materialize_rml(
    mapping_path: Path,
    out_path: Path,
    *,
    rdf_format: str = "turtle",
) -> int:
    """
    Materialize an RML mapping with Morph-KGC and write the result to disk.

    The RML mapping itself contains rml:source, so the Morph-KGC config only
    needs to point to the mapping file.
    """
    try:
        import morph_kgc
    except ImportError as exc:
        raise MaterializationError(
            "Morph-KGC is not installed. Run: pip install morph-kgc"
        ) from exc

    mapping_path = mapping_path.resolve()
    out_path = out_path.resolve()

    if not mapping_path.exists():
        raise MaterializationError(f"Mapping file does not exist: {mapping_path}")

    validate_turtle(mapping_path)

    config = f"""
[DataSource1]
mappings = {mapping_path.as_posix()}
"""

    graph = morph_kgc.materialize(config)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if rdf_format == "turtle":
        serialize_precision_turtle(graph, out_path)
    else:
        graph.serialize(destination=str(out_path), format=rdf_format)

    return len(graph)