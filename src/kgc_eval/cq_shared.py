"""Common CQ mapping provenance, graph-pattern IR, SPARQL and answer execution.

This module is deliberately independent of Q01/Q07 and of GTFS vocabulary.
The strategy modules still determine *which* mapping paths satisfy a CQ.
A successful provenance match is not proof of information recoverability.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import csv
import json
from pathlib import Path
import re
from typing import Any, Literal as TypeLiteral
from urllib.parse import urlsplit

from rdflib import Graph, Literal, URIRef

from kgc_eval.blinkg_adapter.prefixes import build_prefix_registry, expand_curie
from kgc_eval.blinkg_adapter.references import parse_data_reference
from kgc_eval.blinkg_adapter.enum_preprocessing import ENUM_NAME, ENUM_IRI
from kgc_eval.evaluation.source_identity import subject_iri
from kgc_eval.evaluation.source_equivalence import (
    equivalent_key_partitions, verified_alternative_key, verified_superkey,
)
from kgc_eval.benchmark_contracts import ContractError

PREFIX = re.compile(r"@prefix\s+([A-Za-z][\w.-]*):\s*<([^>]+)>\s*\.")
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"
VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TEMPLATE = re.compile(r"\{([^{}]+)\}")


class QueryPlanError(ValueError):
    """The query IR or RDF evidence is not supported by this implementation."""


def is_enum_function(name: str) -> bool:
    return name in (ENUM_NAME, ENUM_IRI)


def enum_codebook(function: str, output: str, *, datatype="", language="",
                  term_type="", join="") -> dict[str, str]:
    """Validate direct IRI enum lowering and a uniquely reversible codebook.

    Related Entity Class is deliberately not required: enumIRI emits IRIs
    directly, not via a parent TriplesMap. Reversibility is an extra planner
    requirement, not a condition for compiling a many-to-one codebook.
    """
    if not is_enum_function(function):
        raise QueryPlanError("Expected explicitly declared enumIRI")
    if datatype or language or join or term_type not in ("", "rr:IRI"):
        raise QueryPlanError("Incompatible enumIRI term type or join")
    try:
        codes = json.loads(output)
    except (TypeError, ValueError) as exc:
        raise QueryPlanError("Invalid enumIRI codebook JSON") from exc
    if not isinstance(codes, dict) or not codes or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in codes.items()):
        raise QueryPlanError("enumIRI needs a nonempty string-to-IRI codebook")
    if len(codes) != len(set(codes.values())):
        raise QueryPlanError("enumIRI codebook is not injective")
    for value in codes.values():
        try:
            parts = urlsplit(value)
        except ValueError as exc:
            raise QueryPlanError("Invalid enumIRI absolute HTTP(S) IRI") from exc
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise QueryPlanError("Invalid enumIRI absolute HTTP(S) IRI")
        iri(value)
    return codes


def mapping_rows(path: Path) -> list[dict[str, str]]:
    """Read the same BLINKG rows for all CQ strategies, keeping CSV line provenance."""
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        header = stream.readline()
        stream.seek(0)
        try:
            delimiter = csv.Sniffer().sniff(header, delimiters=",;\t").delimiter
        except csv.Error as exc:
            raise QueryPlanError(f"Cannot read mapping table header in {path}") from exc
        reader = csv.DictReader(stream, delimiter=delimiter)
        expected = {"Data Reference", "Ontology Property", "Entity Class",
                    "Related Entity Class", "Subject Generation", "Join",
                    "Function Name", "Function Output"}
        if reader.fieldnames is None or not expected.issubset(reader.fieldnames):
            raise QueryPlanError("Expected BLINKG mapping table columns: " + ", ".join(sorted(expected)))
        return [{**row, "_line": line} for line, row in enumerate(reader, start=2)]


def rdf_prefixes(path: Path) -> dict[str, str]:
    declarations = dict(PREFIX.findall(Path(path).read_text(encoding="utf-8")))
    if not declarations:
        raise QueryPlanError(f"No @prefix declarations in {path}")
    return build_prefix_registry(extra_prefixes=declarations)


def rdf_iri(curie: str, prefixes: dict[str, str]) -> str:
    return expand_curie(curie, prefixes, field_name="candidate mapping term")


def data_reference(row: dict[str, str]) -> tuple[str, str] | None:
    """A direct source provenance reference; transformed sources are handled by strategies."""
    try:
        parsed = parse_data_reference((row.get("Data Reference") or "").strip())
    except ValueError:
        return None
    if parsed.kind == "reference":
        return parsed.source, parsed.value
    return None


@dataclass(frozen=True)
class Term:
    kind: TypeLiteral["variable", "iri", "rdf_type", "literal"]
    value: str
    datatype: str | None = None


@dataclass(frozen=True)
class Triple:
    subject: Term
    predicate: Term
    object: Term
    mapping_line: int | None = None


@dataclass(frozen=True)
class LexicalEquality:
    variable: str
    text: str


@dataclass(frozen=True)
class AliasBinding:
    """BIND(?source AS ?target), e.g. for an omitted intermediary resource."""
    source: str
    target: str


@dataclass(frozen=True)
class IntegerConstant:
    """An integer SPARQL expression constant (not an RDF IRI or variable)."""
    value: int


@dataclass(frozen=True)
class ScalarCall:
    """Small allowlisted scalar function AST; no raw SPARQL expressions."""
    function: TypeLiteral["str", "strbefore", "strafter", "integer", "substr", "decimal", "blank_as_zero_decimal",
                          "datatype", "lang", "iso_midnight", "coalesce"]
    args: tuple["ScalarExpr", ...]


@dataclass(frozen=True)
class Arithmetic:
    left: "ScalarExpr"
    operator: TypeLiteral["+", "-", "*", "/"]
    right: "ScalarExpr"


ScalarExpr = Term | IntegerConstant | ScalarCall | Arithmetic


@dataclass(frozen=True)
class ComputedBinding:
    target: str
    expression: ScalarExpr


@dataclass(frozen=True)
class RegexFilter:
    expression: ScalarExpr
    pattern: str


@dataclass(frozen=True)
class Aggregate:
    """One scalar aggregate. Further grouping operators may be added later."""
    output: str
    function: TypeLiteral["count"]
    operand: str
    distinct: bool = False


@dataclass(frozen=True)
class GroupedCount:
    """GROUP BY with COUNT over an entity-variable operand."""
    group_by: tuple[str, ...]
    operand: str
    output: str
    distinct: bool = True


@dataclass(frozen=True)
class GroupAggregate:
    """One grouped aggregate with a typed variable operand and output."""
    output: str
    function: TypeLiteral["min", "max"]
    operand: str
    expression: ScalarExpr | None = None


@dataclass(frozen=True)
class GroupedSubquery:
    """Reusable grouped SELECT inside a query's WHERE clause."""
    triples: tuple[Triple, ...]
    group_by: tuple[str, ...]
    aggregates: tuple[GroupAggregate, ...]
    regex_filters: tuple[RegexFilter, ...] = ()
    optional_triples: tuple[Triple, ...] = ()


@dataclass(frozen=True)
class Comparison:
    """Typed SPARQL comparison; not a textual FILTER fragment."""
    left: ScalarExpr
    operator: TypeLiteral["=", "!=", "<", ">", "<=", ">="]
    right: ScalarExpr


@dataclass(frozen=True)
class GraphPattern:
    """Locally scoped graph pattern, including optional correlated checks."""
    triples: tuple[Triple, ...]
    comparisons: tuple[Comparison, ...] = ()
    where_conditions: tuple["ConditionalExpr", ...] = ()
    regex_filters: tuple[RegexFilter, ...] = ()


@dataclass(frozen=True)
class Exists:
    pattern: GraphPattern
    negate: bool = False


@dataclass(frozen=True)
class AllOf:
    clauses: tuple["ConditionalExpr", ...]


@dataclass(frozen=True)
class AnyOf:
    clauses: tuple["ConditionalExpr", ...]


ConditionalExpr = Exists | AllOf | AnyOf


@dataclass
class QueryIR:
    """Shared graph-pattern query IR for Q1/Q7 conjunctive and Q11 conditional CQs.

    The indexed conjunctive evaluator intentionally rejects conditional plans.
    A separate SPARQL adapter can execute their rendered queries with a timeout.
    """
    select: list[str]
    triples: list[Triple] = field(default_factory=list)
    distinct: bool = False
    lexical_filters: list[LexicalEquality] = field(default_factory=list)
    order_by: list[tuple[str, str]] = field(default_factory=list)
    bindings: list[AliasBinding] = field(default_factory=list)
    condition: ConditionalExpr | None = None
    where_conditions: list[ConditionalExpr] = field(default_factory=list)
    regex_filters: list[RegexFilter] = field(default_factory=list)
    calculations: list[ComputedBinding] = field(default_factory=list)
    comparisons: list[Comparison] = field(default_factory=list)
    aggregate: Aggregate | None = None
    subqueries: list[GroupedSubquery] = field(default_factory=list)
    grouped_count: GroupedCount | None = None
    optional_patterns: list[GraphPattern] = field(default_factory=list)
    optional_select: list[str] = field(default_factory=list)
    datatype_filters: dict[str, str] = field(default_factory=dict)
    post_optional_calculations: list[ComputedBinding] = field(default_factory=list)


def var(name: str) -> Term:
    if not VARIABLE.fullmatch(name):
        raise QueryPlanError(f"Invalid SPARQL variable name: {name!r}")
    return Term("variable", name)


def iri(value: str) -> Term:
    if not value.startswith(("http://", "https://", "urn:")):
        raise QueryPlanError(f"Not an absolute RDF IRI: {value!r}")
    if any(c in value for c in '<>"{}|^\\\r\n\t '):
        raise QueryPlanError(f"Unsafe RDF IRI: {value!r}")
    return Term("iri", value)


def rdf_type() -> Term:
    return Term("rdf_type", "a")


def literal(value: str, datatype: str | None = None) -> Term:
    """Safe lexical RDF literal, optionally typed with a full datatype IRI."""
    if not isinstance(value, str):
        raise QueryPlanError("RDF literal lexical value must be a string")
    if datatype is not None:
        iri(datatype)
    return Term("literal", value, datatype)


def to_report(ir: QueryIR) -> dict[str, Any]:
    """JSON-serializable intermediate plan for human inspection and reproducibility."""
    return asdict(ir)


def optimize_bound_type_constraints(ir: QueryIR) -> int:
    """Replace RDF type BGP triples with correlated EXISTS checks when safe.

    RDFLib tends to prioritize patterns with fewer unbound terms, which can
    cause independent rdf:type scans to produce Cartesian intermediates
    before a connected relationship path is evaluated. A type pattern
    constraining a variable already bound by *another mandatory triple*
    can instead be evaluated as a correlated FILTER EXISTS after the BGP.

    This preserves answer multiplicities (RDF graphs contain unique triples).
    A type-only variable is never rewritten, since FILTER EXISTS would not
    bind it. We do not enter OPTIONAL, nested subqueries or conditional
    patterns. The caller must apply this only to shared top-level BGPs.
    Returns the number of safely rewritten type constraints.
    """
    mandatory_bindings = {
        term.value
        for triple in ir.triples
        if triple.predicate.kind != "rdf_type"
        for term in (triple.subject, triple.predicate, triple.object)
        if term.kind == "variable"
    }
    remaining: list[Triple] = []
    guarded: list[Triple] = []
    for triple in ir.triples:
        if (triple.predicate.kind == "rdf_type"
                and triple.subject.kind == "variable"
                and triple.subject.value in mandatory_bindings
                and triple.object.kind == "iri"):
            guarded.append(triple)
        else:
            remaining.append(triple)
    if not guarded:
        return 0
    # Do not accidentally turn an all-type-only query into a SELECT without
    # a mandatory binding pattern.
    if not remaining:
        raise QueryPlanError("Cannot remove every mandatory BGP triple")
    ir.triples = remaining
    ir.where_conditions.extend(
        Exists(pattern=GraphPattern(triples=(triple,)))
        for triple in guarded
    )
    return len(guarded)


def optimize_optional_bound_type_constraints(ir: QueryIR) -> int:
    """Guard type constraints for resources bound by an OPTIONAL's own edges.

    RDFLib's OPTIONAL BGP optimizer can evaluate several unselective rdf:type
    scans before the relationship joins. Correlated FILTER EXISTS checks
    avoid that explosion while retaining OPTIONAL's left-join semantics.

    Only a type pattern whose subject is bound by another non-type triple
    in the *same* optional group may be rewritten. Isolated type patterns,
    groups without relationship bindings, and other graph scopes are
    unchanged. The check stays *inside* OPTIONAL, never in the outer WHERE.
    Returns the number of rewritten constraints.
    """
    changed = 0
    rewritten = []
    for pattern in ir.optional_patterns:
        locally_bound = {
            term.value
            for triple in pattern.triples
            if triple.predicate.kind != "rdf_type"
            for term in (triple.subject, triple.predicate, triple.object)
            if term.kind == "variable"
        }
        base = []
        guards = []
        for triple in pattern.triples:
            if (triple.predicate.kind == "rdf_type"
                    and triple.subject.kind == "variable"
                    and triple.subject.value in locally_bound
                    and triple.object.kind == "iri"):
                guards.append(Exists(pattern=GraphPattern(triples=(triple,))))
            else:
                base.append(triple)
        if guards:
            if not base:
                raise QueryPlanError(
                    "OPTIONAL type optimization cannot remove all binding triples"
                )
            changed += len(guards)
            rewritten.append(GraphPattern(
                triples=tuple(base),
                comparisons=pattern.comparisons,
                regex_filters=pattern.regex_filters,
                where_conditions=pattern.where_conditions + tuple(guards),
            ))
        else:
            rewritten.append(pattern)
    if changed:
        ir.optional_patterns = rewritten
    return changed


def template_pattern(template: str) -> str:
    """Match the fixed parts of a mapping template; substitutions are encoded IRI components."""
    parts = TEMPLATE.split(template)
    return "^" + "".join("[^/]+" if i % 2 else re.escape(part)
                         for i, part in enumerate(parts)) + "$"


def literal_guard(name: str, datatype: str | None, language: str = "") -> Comparison:
    """Select the declared literal representation when a predicate is reused."""
    value = var(name)
    if language:
        return Comparison(ScalarCall("lang", (value,)), "=", literal(language.lower()))
    return Comparison(ScalarCall("datatype", (value,)), "=",
                      iri(datatype or "http://www.w3.org/2001/XMLSchema#string"))


def render_query(ir: QueryIR, *, comment: str = "") -> str:
    if not ir.select or len(ir.select) != len(set(ir.select)):
        raise QueryPlanError("SELECT must list unique projected variables")
    for name in ir.select:
        var(name)
    if not ir.triples:
        raise QueryPlanError("Empty graph-pattern query")
    def render(term: Term) -> str:
        if term.kind == "variable":
            return "?" + var(term.value).value
        if term.kind == "iri":
            return "<" + iri(term.value).value + ">"
        if term.kind == "rdf_type":
            return "a"
        if term.kind == "literal":
            lexical = json.dumps(term.value, ensure_ascii=False)
            return (lexical + "^^" + render(iri(term.datatype))
                    if term.datatype is not None else lexical)
        raise QueryPlanError(f"Unrecognized SPARQL term kind: {term.kind!r}")

    def render_expr(expression: ScalarExpr) -> str:
        if isinstance(expression, Term):
            if expression.kind == "rdf_type":
                raise QueryPlanError("Cannot use rdf:type shorthand as a scalar expression")
            return render(expression)
        if isinstance(expression, IntegerConstant):
            if isinstance(expression.value, bool) or not isinstance(expression.value, int):
                raise QueryPlanError("IntegerConstant requires an integer")
            return str(expression.value)
        if isinstance(expression, Arithmetic):
            if expression.operator not in {"+", "-", "*", "/"}:
                raise QueryPlanError("Unsupported arithmetic operator")
            return "(" + render_expr(expression.left) + " " + expression.operator + " " + render_expr(expression.right) + ")"
        if isinstance(expression, ScalarCall):
            if expression.function == "iso_midnight":
                if len(expression.args) != 1:
                    raise QueryPlanError("iso_midnight expects one date operand")
                arg = render_expr(expression.args[0])
                return '<http://www.w3.org/2001/XMLSchema#dateTime>(CONCAT(STR(' + arg + '), "T00:00:00"))'
            if expression.function == "blank_as_zero_decimal":
                if len(expression.args) != 1:
                    raise QueryPlanError("blank_as_zero_decimal expects one argument")
                arg = render_expr(expression.args[0])
                return 'IF(STR(' + arg + ') = "", 0, <http://www.w3.org/2001/XMLSchema#decimal>(STR(' + arg + ')))'
            allowed = {
                "datatype": ("DATATYPE", 1), "lang": ("LANG", 1),
                "coalesce": ("COALESCE", 2), "str": ("STR", 1), "strbefore": ("STRBEFORE", 2),
                "strafter": ("STRAFTER", 2), "substr": ("SUBSTR", 3),
                "integer": ("<http://www.w3.org/2001/XMLSchema#integer>", 1),
                "decimal": ("<http://www.w3.org/2001/XMLSchema#decimal>", 1),
            }
            if expression.function not in allowed:
                raise QueryPlanError("Unsupported scalar function")
            function, arity = allowed[expression.function]
            if len(expression.args) != arity:
                raise QueryPlanError(f"{expression.function} expects {arity} arguments")
            return function + "(" + ", ".join(render_expr(a) for a in expression.args) + ")"
        raise QueryPlanError("Unrecognized scalar expression")

    def render_regex(criterion: RegexFilter) -> str:
        if not isinstance(criterion.pattern, str) or len(criterion.pattern) > 512:
            raise QueryPlanError("Unsafe regex pattern")
        return "FILTER(REGEX(" + render_expr(criterion.expression) + ", " + json.dumps(criterion.pattern) + "))"

    lines = []
    if comment:
        lines.append("# " + comment.replace("\n", " "))
    if ir.grouped_count is not None:
        group = ir.grouped_count
        if (ir.aggregate is not None or ir.distinct or not group.group_by
                or len(group.group_by) != len(set(group.group_by))
                or group.operand in group.group_by
                or group.output in group.group_by
                or group.operand == group.output
                or ir.select != [*group.group_by, group.output]):
            raise QueryPlanError(
                "Grouped COUNT requires group identities followed by one aggregate output")
        bound = {
            term.value for triple in ir.triples
            for term in (triple.subject, triple.predicate, triple.object)
            if term.kind == "variable"
        }
        optional_bound = {
            term.value
            for pattern in ir.optional_patterns
            for triple in pattern.triples
            for term in (triple.subject, triple.predicate, triple.object)
            if term.kind == "variable"
        }
        # The GROUP BY domain must be bound by a mandatory pattern. A
        # COUNT operand may be bound inside OPTIONAL: unbound rows then
        # correctly contribute zero to COUNT(DISTINCT ?member).
        if (not set(group.group_by) <= bound or
                group.operand not in (bound | optional_bound)):
            raise QueryPlanError(
                "Grouped COUNT requires mandatory graph-pattern group bindings and a graph-bound operand")
        expr = "(COUNT(" + ("DISTINCT " if group.distinct else "") + (
            render(var(group.operand)) + ") AS " + render(var(group.output)) + ")")
        lines.append("SELECT " +
                     " ".join(render(var(label)) for label in group.group_by) +
                     " " + expr)
    elif ir.aggregate is not None:
        aggregate = ir.aggregate
        if aggregate.function != "count":
            raise QueryPlanError("Unsupported aggregate function")
        if aggregate.output == aggregate.operand:
            raise QueryPlanError("Aggregate output must differ from input binding")
        if ir.distinct or ir.order_by or ir.select != [aggregate.output]:
            raise QueryPlanError("Scalar aggregates require only their output variable")
        expression = (
            "(COUNT(" + ("DISTINCT " if aggregate.distinct else "") +
            render(var(aggregate.operand)) + ") AS " +
            render(var(aggregate.output)) + ")"
        )
        lines.append("SELECT " + expression)
    else:
        lines.append("SELECT " + ("DISTINCT " if ir.distinct else "") +
                     " ".join("?" + name for name in ir.select))
    def render_triple(pattern: Triple) -> str:
        if pattern.subject.kind not in {"iri", "variable"} or pattern.object.kind == "rdf_type":
            raise QueryPlanError("Invalid subject/object term in graph triple")
        if pattern.predicate.kind not in {"iri", "variable", "rdf_type"}:
            raise QueryPlanError("Invalid predicate term in graph triple")
        return " ".join((
            render(pattern.subject), render(pattern.predicate),
            render(pattern.object))) + " ."

    lines.append("WHERE {")
    for query in ir.subqueries:
        if not query.triples or not query.group_by or not query.aggregates:
            raise QueryPlanError("Grouped subquery requires triples, grouping, and aggregates")
        group = list(query.group_by)
        outputs = [item.output for item in query.aggregates]
        if len(group) != len(set(group)) or len(outputs) != len(set(outputs)):
            raise QueryPlanError("Duplicate grouped subquery variables")
        bindings = {
            term.value for triple in (*query.triples, *query.optional_triples)
            for term in (triple.subject, triple.predicate, triple.object)
            if term.kind == "variable"
        }
        if not set(group).issubset(bindings):
            raise QueryPlanError("GROUP BY variable is not bound by subquery triples")
        items = []
        for item in query.aggregates:
            if item.function not in {"min", "max"}:
                raise QueryPlanError("Unsupported grouped aggregate function")
            if item.operand not in bindings:
                raise QueryPlanError("Grouped aggregate operand is not bound")
            if item.output in bindings or item.output in group:
                raise QueryPlanError("Grouped aggregate output shadows an input variable")
            items.append("(" + item.function.upper() + "(" +
                         render_expr(item.expression if item.expression is not None else var(item.operand)) + ") AS " +
                         render(var(item.output)) + ")")
        lines.append("  {")
        lines.append("    SELECT " + " ".join(render(var(name)) for name in group) +
                     " " + " ".join(items))
        lines.append("    WHERE {")
        for triple in query.triples:
            lines.append("      " + render_triple(triple))
        for triple in query.optional_triples:
            lines.append("      OPTIONAL { " + render_triple(triple) + " }")
        for criterion in query.regex_filters:
            lines.append("      " + render_regex(criterion))
        lines.append("    }")
        lines.append("    GROUP BY " + " ".join(render(var(name)) for name in group))
        lines.append("  }")
    for pattern in ir.triples:
        lines.append("  " + render_triple(pattern))
    for name, datatype in ir.datatype_filters.items():
        lines.append("  FILTER(DATATYPE(" + render(var(name)) + ") = " + render(iri(datatype)) + ")")
    for item in ir.lexical_filters:
        lines.append("  FILTER(STR(" + render(var(item.variable)) + ") = " +
                     json.dumps(str(item.text), ensure_ascii=False) + ")")

    # Render aliases after their source variables are bound by the main BGP.
    for binding in ir.bindings:
        if binding.source == binding.target:
            raise QueryPlanError("An alias cannot bind a variable to itself")
        lines.append("  BIND(" + render(var(binding.source)) +
                     " AS " + render(var(binding.target)) + ")")

    def render_comparison(comparison: Comparison) -> str:
        if comparison.operator not in {"=", "!=", "<", ">", "<=", ">="}:
            raise QueryPlanError("Unsupported comparison operator")
        return render_expr(comparison.left) + " " + comparison.operator + " " + render_expr(comparison.right)

    def render_pattern(pattern: GraphPattern) -> str:
        if not pattern.triples:
            raise QueryPlanError("EXISTS patterns must contain at least one triple")
        parts = []
        for triple in pattern.triples:
            if triple.subject.kind in {"rdf_type", "literal"} or triple.object.kind == "rdf_type":
                raise QueryPlanError("Invalid subject/object in conditional triple")
            if triple.predicate.kind not in {"iri", "variable", "rdf_type"}:
                raise QueryPlanError("Invalid predicate in conditional triple")
            parts.append(" ".join(render(term) for term in (
                triple.subject, triple.predicate, triple.object)) + " .")
        for criterion in pattern.regex_filters:
            parts.append(render_regex(criterion))
        for comparison in pattern.comparisons:
            parts.append("FILTER(" + render_comparison(comparison) + ")")
        for condition in pattern.where_conditions:
            parts.append("FILTER(" + render_condition(condition) + ")")
        return "\n".join("      " + part for part in parts)

    def render_condition(expr: ConditionalExpr) -> str:
        if isinstance(expr, Exists):
            return ("NOT EXISTS" if expr.negate else "EXISTS") + " {\n" + (
                render_pattern(expr.pattern)) + "\n    }"
        if isinstance(expr, (AllOf, AnyOf)):
            if not expr.clauses:
                raise QueryPlanError("Empty conditional conjunction/disjunction")
            operator = " && " if isinstance(expr, AllOf) else " || "
            return "(" + operator.join(render_condition(clause)
                                         for clause in expr.clauses) + ")"
        raise QueryPlanError(f"Unknown conditional expression: {type(expr).__name__}")

    if ir.condition is not None:
        lines.append("  FILTER(" + render_condition(ir.condition) + ")")
    for condition in ir.where_conditions:
        lines.append("  FILTER(" + render_condition(condition) + ")")
    for criterion in ir.regex_filters:
        lines.append("  " + render_regex(criterion))
    for comparison in ir.comparisons:
        lines.append("  FILTER(" + render_comparison(comparison) + ")")
    for binding in ir.calculations:
        lines.append("  BIND(" + render_expr(binding.expression) + " AS " +
                     render(var(binding.target)) + ")")
    if len(ir.optional_select) != len(set(ir.optional_select)):
        raise QueryPlanError("Duplicate OPTIONAL output bindings")
    if not set(ir.optional_select) <= set(ir.select):
        raise QueryPlanError("OPTIONAL outputs must be projected variables")
    optional_bound = {
        t.value for pattern in ir.optional_patterns for triple in pattern.triples
        for t in (triple.subject, triple.predicate, triple.object)
        if t.kind == "variable"
    }
    if not set(ir.optional_select) <= optional_bound:
        raise QueryPlanError("OPTIONAL projected variables require optional graph patterns")
    for pattern in ir.optional_patterns:
        lines.append("  OPTIONAL {")
        lines.append(render_pattern(pattern))
        lines.append("  }")
    for binding in ir.post_optional_calculations:
        lines.append("  BIND(" + render_expr(binding.expression) + " AS " +
                     render(var(binding.target)) + ")")
    lines.append("}")
    if ir.grouped_count is not None:
        lines.append("GROUP BY " + " ".join(
            render(var(label)) for label in ir.grouped_count.group_by))
    if ir.order_by:
        terms = []
        for name, direction in ir.order_by:
            if direction.lower() not in {"asc", "desc"}:
                raise QueryPlanError(f"Invalid ORDER BY direction: {direction!r}")
            terms.append(direction.upper() + "(" + render(var(name)) + ")")
        lines.append("ORDER BY " + " ".join(terms))
    return "\n".join(lines) + "\n"


@lru_cache(maxsize=3)
def _cached_graph(path: str, modified_ns: int, size: int) -> Graph:
    """Cache only immutable snapshots identified by resolved path and file metadata."""
    return Graph().parse(path, format="turtle")


def load_graph(path: str) -> Graph:
    """Reuse a graph across routes, but reload when tests overwrite its file."""
    file = Path(path).resolve()
    stat = file.stat()
    return _cached_graph(str(file), stat.st_mtime_ns, stat.st_size)


def _indexed_temporal_value(value: str, datatype: str):
    """Parse only the canonical, timezone-free temporal comparison fragment."""
    try:
        if datatype == "http://www.w3.org/2001/XMLSchema#date":
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        elif datatype == "http://www.w3.org/2001/XMLSchema#dateTime":
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None and parsed.isoformat(timespec="seconds") == value:
                return parsed
    except ValueError:
        pass
    raise QueryPlanError(
        "Indexed temporal comparisons require canonical timezone-free date "
        "or seconds-precision dateTime literals")


def _indexed_temporal_filters(ir: QueryIR):
    """Compile and validate all indexed comparison expressions before joining."""
    filters = []
    variables = {term.value for triple in ir.triples
                 for term in (triple.subject, triple.predicate, triple.object)
                 if term.kind == "variable"}
    for comparison in ir.comparisons:
        left, right = comparison.left, comparison.right
        if (not isinstance(left, Term) or left.kind != "variable"
                or left.value not in variables
                or not isinstance(right, Term) or right.kind != "literal"
                or comparison.operator not in {">=", "<"}
                or right.datatype not in {
                    "http://www.w3.org/2001/XMLSchema#date",
                    "http://www.w3.org/2001/XMLSchema#dateTime",
                }):
            raise QueryPlanError("Indexed comparisons support only variable >= or < typed temporal bounds")
        filters.append((left.value, comparison.operator, right.datatype,
                        _indexed_temporal_value(right.value, right.datatype)))
    return filters


def _indexed_temporal_matches(term, operator, datatype, bound):
    # A missing, nonliteral or incomparable datatype cannot satisfy the
    # supported typed FILTER. Do not silently coerce strings to dates.
    if not isinstance(term, Literal) or str(term.datatype) != datatype:
        return False
    actual = _indexed_temporal_value(str(term), datatype)
    return actual >= bound if operator == ">=" else actual < bound


def execute_indexed_ir(
    graph_path: Path,
    ir: QueryIR,
    role_lookups: dict[str, dict[str, tuple[str, ...]]],
    *,
    max_intermediate_bindings: int = 100_000,
    value_lookups: dict[str, dict[str, str]] | None = None,
) -> tuple[list[tuple], list[dict]]:
    """Execute the *conjunctive, positive* QueryIR fragment using RDF graph indexes.

    RDFLib's generic SPARQL evaluator can materialize enormous intermediate
    joins for deep paths with several typed intermediary resources. This
    evaluator is deliberately limited to BGP, lexical equality, canonical
    timezone-free temporal bounds, projection, DISTINCT, ORDER BY and
    one scalar COUNT(DISTINCT variable).
    The generated SPARQL is still preserved and can be executed externally.

    Matching is exact RDF term unification, not substring/term similarity.
    The variable binding cap fails explicitly rather than appearing to hang.
    """
    from rdflib.namespace import RDF

    if (ir.condition is not None or ir.bindings or ir.where_conditions
            or ir.regex_filters or ir.calculations or ir.post_optional_calculations
            or ir.subqueries or ir.grouped_count is not None
            or ir.optional_patterns or ir.optional_select):
        raise QueryPlanError(
            "Conditional queries/alias bindings or computed/aggregate expressions "
            "require a SPARQL-capable executor; indexed BGP executor is conjunctive only")
    if max_intermediate_bindings < 1:
        raise QueryPlanError("max_intermediate_bindings must be positive")
    temporal_filters = _indexed_temporal_filters(ir)
    aggregate = ir.aggregate
    if aggregate is not None:
        variables = {term.value for triple in ir.triples
                     for term in (triple.subject, triple.predicate, triple.object)
                     if term.kind == "variable"}
        if (aggregate.function != "count" or not aggregate.distinct
                or aggregate.operand not in variables
                or aggregate.output in variables
                or ir.select != [aggregate.output] or ir.distinct or ir.order_by
                or aggregate.output in role_lookups
                or aggregate.output in (value_lookups or {})):
            raise QueryPlanError(
                "Indexed aggregation requires a single scalar COUNT(DISTINCT bound variable)")
    graph = load_graph(str(Path(graph_path).resolve()))
    remaining = list(ir.triples)
    bound_rows: list[dict[str, Any]] = [{}]

    def slot(term: Term, bound: dict[str, Any]):
        if term.kind == "variable":
            return bound.get(term.value)
        if term.kind == "iri":
            return URIRef(term.value)
        if term.kind == "rdf_type":
            return RDF.type
        raise QueryPlanError(f"Unsupported term kind {term.kind!r}")

    def matches(triple: Triple, bound: dict[str, Any]):
        return graph.triples((
            slot(triple.subject, bound),
            slot(triple.predicate, bound),
            slot(triple.object, bound),
        ))

    def sample_cost(pattern: Triple) -> float:
        """Estimate produced bindings, using the *current* row bindings."""
        sample = bound_rows[:min(8, len(bound_rows))]
        if not sample:
            return 0
        count = 0
        for bound in sample:
            count += sum(1 for _ in matches(pattern, bound))
        return (count / len(sample)) * len(bound_rows)

    while remaining and bound_rows:
        # The cheapest eligible join first: a bound constant route/accessibility
        # edge typically costs O(1) while an unbound rdf:type scan may cost
        # thousands of rows. Re-evaluate selectivity after each binding step.
        index = min(range(len(remaining)), key=lambda i: (
            sample_cost(remaining[i]), i))
        pattern = remaining.pop(index)
        updated = []
        for bound in bound_rows:
            for triple_terms in matches(pattern, bound):
                candidate = dict(bound)
                valid = True
                for term, value in zip(
                        (pattern.subject, pattern.predicate, pattern.object),
                        triple_terms):
                    if term.kind == "variable":
                        if term.value in candidate and candidate[term.value] != value:
                            valid = False
                            break
                        candidate[term.value] = value
                if valid and all(name not in candidate or (
                        isinstance(candidate[name], Literal) and not candidate[name].language
                        and str(candidate[name].datatype or XSD_STRING) == dtype)
                        for name, dtype in ir.datatype_filters.items()):
                    updated.append(candidate)
                    if len(updated) > max_intermediate_bindings:
                        raise QueryPlanError(
                            "Indexed QueryIR execution exceeded "
                            f"{max_intermediate_bindings} intermediate bindings; "
                            "query needs a more selective plan or a proper SPARQL engine")
        bound_rows = updated
        # Apply supported filters once their variable is bound, before the
        # next join. Invalid lexical forms outside the bounded fragment fail
        # explicitly rather than being interpreted as an empty result.
        for name, operator, datatype, bound in temporal_filters:
            if bound_rows and name in bound_rows[0]:
                bound_rows = [row for row in bound_rows if
                              _indexed_temporal_matches(row[name], operator, datatype, bound)]

    for criterion in ir.lexical_filters:
        bound_rows = [
            row for row in bound_rows
            if criterion.variable in row
            and str(row[criterion.variable]) == str(criterion.text)
        ]

    if aggregate is not None:
        # SPARQL counts distinct *RDF terms*, not source identifiers or
        # normalized lexical values. An empty solution sequence still yields
        # exactly one scalar result, zero. No source answer contributes.
        count = len({row[aggregate.operand] for row in bound_rows
                     if aggregate.operand in row})
        term = Literal(count)
        row = (normalized_literal(term),)
        return [row], [{"rdf_bindings": {aggregate.output: str(term)},
                        "normalized_row": row}]

    def rdf_sort_key(node: Any):
        if isinstance(node, Literal):
            try:
                return (0, Decimal(str(node)))
            except (ValueError, InvalidOperation):
                return (1, str(node))
        return (1, str(node))

    for name, direction in reversed(ir.order_by):
        if direction.lower() not in {"asc", "desc"}:
            raise QueryPlanError(f"Unknown ORDER BY direction: {direction!r}")
        bound_rows.sort(
            key=lambda row: rdf_sort_key(row[name]),
            reverse=direction.lower() == "desc")

    if ir.distinct:
        observed = set()
        unique = []
        for row in bound_rows:
            signature = tuple(row[name] for name in ir.select)
            if signature not in observed:
                observed.add(signature)
                unique.append(row)
        bound_rows = unique

    value_lookups = value_lookups or {}
    normalized: list[tuple] = []
    details: list[dict] = []
    for bound in bound_rows:
        row = []
        source_lexical = {}
        for name in ir.select:
            if name not in bound:
                raise QueryPlanError(f"Unbound query projection variable {name!r}")
            value = bound[name]
            if name in role_lookups:
                if not isinstance(value, URIRef):
                    raise QueryPlanError(f"Identity {name} is not an RDF IRI")
                row.append(role_lookups[name].get(
                    str(value), ("__unmatched_candidate_iri__", str(value))))
            elif name in value_lookups:
                row.append(_decode_enum_value(name, value, value_lookups, source_lexical))
            else:
                if not isinstance(value, Literal):
                    raise QueryPlanError(f"Value {name} is not an RDF literal")
                row.append(normalized_literal(value))
        normalized.append(tuple(row))
        details.append({
            "rdf_bindings": {name: str(bound[name]) for name in ir.select},
            "normalized_row": tuple(row),
            **({"source_lexical_values": source_lexical} if source_lexical else {}),
        })
    return normalized, details


def normalized_literal(value: Any) -> str | Decimal:
    """Provisional source/RDF literal equivalence policy, NOT a CQ datatype."""
    try:
        return Decimal(str(value))
    except (ValueError, InvalidOperation):
        return str(value)


def superkey_iri_lookup(records, template, keys):
    """Legacy strict-superkey contract; preserve the existing public helper."""
    if not verified_superkey(records, TEMPLATE.findall(template), keys):
        raise QueryPlanError("Unverified source identity superkey")
    return alternative_key_iri_lookup(records, template, keys)


def alternative_key_iri_lookup(records, template, keys):
    """Align emitted-capable subjects without supplying absent RDF bindings."""
    columns = set(TEMPLATE.findall(template))
    if not verified_alternative_key(records, columns, keys):
        raise QueryPlanError("Unverified alternative source identity key")
    result, suppressed = {}, 0
    for row in records:
        if any(row[c] == "" for c in columns):
            suppressed += 1
            continue
        try:
            subject = subject_iri({"term_type": "iri", "template": template}, row)
        except ContractError as exc:
            raise QueryPlanError(str(exc)) from exc
        identity = tuple(row[k] for k in keys)
        if subject in result and result[subject] != identity:
            raise QueryPlanError("IRI template collision for source identity: " + subject)
        result[subject] = identity
    return result, suppressed


def verified_template_identity_lookup(records, template, keys):
    """Same-source exact-key identity with compiler-compatible rendering."""
    columns = set(TEMPLATE.findall(template))
    if not keys or columns != set(keys) or not records:
        raise QueryPlanError("Template does not express an exact source identity")
    result, reverse, suppressed = {}, {}, 0
    for row in records:
        if not columns <= row.keys():
            raise QueryPlanError("Missing source identity column")
        if any(not row[key] for key in columns):
            suppressed += 1
            continue
        try:
            subject = subject_iri({"term_type": "iri", "template": template}, row)
        except ContractError as exc:
            raise QueryPlanError(str(exc)) from exc
        identity = tuple(row[key] for key in keys)
        if ((subject in result and result[subject] != identity)
                or (identity in reverse and reverse[identity] != subject)):
            raise QueryPlanError("IRI template collision or split for source identity")
        result[subject] = identity
        reverse[identity] = subject
    if not result:
        raise QueryPlanError("No nonblank source identities")
    return result, suppressed


def role_iri_lookup(records: list[dict[str, str]], template: str,
                    keys: list[str]) -> dict[str, tuple[str, ...]]:
    """Align candidate subject IRIs with independent source identity tuples.

    Render template variables from the source only for alignment, not for
    constructing the SPARQL graph patterns or the source gold answer.
    """
    result: dict[str, tuple[str, ...]] = {}
    for record in records:
        missing = set(TEMPLATE.findall(template)) - set(record)
        if missing:
            raise QueryPlanError(f"Subject template requires missing columns: {sorted(missing)}")
        subject = TEMPLATE.sub(lambda hit: record[hit.group(1)], template)
        iri(subject)
        identity = tuple(record[name] for name in keys)
        if subject in result and result[subject] != identity:
            raise QueryPlanError(f"IRI template collision for source identity: {subject}")
        result[subject] = identity
    return result


def _decode_enum_value(name: str, term: Any, value_lookups: dict,
                       source_lexical: dict) -> Any:
    """Invert only an observed IRI with a validated candidate codebook.

    Preserve exact spelling for the contract-based E3 scorer; the legacy
    generic comparison uses the same literal normalization as its oracle.
    """
    if not isinstance(term, URIRef):
        raise QueryPlanError(f"Mapped code {name} is not an RDF IRI")
    code = value_lookups[name].get(str(term))
    if code is None:
        return ("__unmapped_candidate_code_iri__", str(term))
    source_lexical[name] = code
    return normalized_literal(code)


def execute_rows(graph_path: Path, sparql: str, select: list[str],
                 role_lookups: dict[str, dict[str, tuple[str, ...]]],
                 *, value_lookups: dict[str, dict[str, str]] | None = None
                 ) -> tuple[list[tuple], list[dict]]:
    """One common RDF result normalizer for typed identity roles and values."""
    value_lookups = value_lookups or {}
    normalized, details = [], []
    for bound in load_graph(str(Path(graph_path).resolve())).query(sparql):
        named = dict(zip(select, bound))
        row = []
        source_lexical = {}
        for field_name in select:
            term = named[field_name]
            if field_name in role_lookups:
                if not isinstance(term, URIRef):
                    raise QueryPlanError(f"Identity {field_name} is not bound to an RDF IRI")
                row.append(role_lookups[field_name].get(
                    str(term), ("__unmatched_candidate_iri__", str(term))))
            elif field_name in value_lookups:
                row.append(_decode_enum_value(field_name, term, value_lookups, source_lexical))
            else:
                if not isinstance(term, Literal):
                    raise QueryPlanError(f"Value {field_name} is not bound to an RDF literal")
                row.append(normalized_literal(term))
        normalized.append(tuple(row))
        details.append({"rdf_bindings": {k: str(v) for k, v in named.items()},
                        "normalized_row": tuple(row),
                        **({"source_lexical_values": source_lexical} if source_lexical else {})})
    return normalized, details


def compare_ordered_ties(
    gold: list[tuple], candidate: list[tuple], *,
    key_fn, distinct: bool,
) -> dict[str, Any]:
    """Compare answer bags and ordered keys without ordering tied rows.

    The candidate result must already be sorted on the requested source-
    aligned key. Rows having equal keys may be in arbitrary order.
    Crucially, this does not sort or rewrite candidate answers and still
    checks answer multiplicities independently.
    """
    result = compare_rows(gold, candidate, distinct=distinct)
    try:
        actual = [key_fn(row) for row in candidate]
        expected = [key_fn(row) for row in gold]
        ordered = actual == sorted(actual)
        same_keys = sorted(actual) == sorted(expected)
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        ordered = False
        same_keys = False
        actual = []
    ok = ordered and same_keys and result["status"] == "exact_match"
    result["ordered_rows_equal"] = ok
    result["ties_unordered"] = True
    result["global_key_nondecreasing"] = ordered
    result["global_key_multiset_equal"] = same_keys
    result["status"] = "exact_match" if ok else "mismatch"
    result["first_order_mismatch"] = next((
        index for index in range(1, len(actual))
        if actual[index] < actual[index - 1]
    ), None)
    result["comparison_policy"] += "; global key order, ties unordered"
    return result


def compare_ordered_rows(
    gold: list[tuple], candidate: list[tuple], *, distinct: bool,
) -> dict[str, Any]:
    """Validate source-aligned answer multiplicities AND their exact order.

    This differs from an orderedness-only test: a candidate can be sorted
    internally yet omit, duplicate or reorder records relative to the
    independently established source order. No candidate sorting is applied.
    """
    result = compare_rows(gold, candidate, distinct=distinct)
    equal_order = gold == candidate
    result["ordered_rows_equal"] = equal_order
    result["first_order_mismatch"] = next((
        index for index, (left, right) in enumerate(zip(gold, candidate))
        if left != right
    ), min(len(gold), len(candidate)) if len(gold) != len(candidate) else None)
    if not equal_order:
        result["status"] = "mismatch"
    result["comparison_policy"] += "; exact source-aligned order"
    return result


def compare_rows(gold: list[tuple], candidate: list[tuple], *,
                 distinct: bool, order_by: list[tuple[int, str]] | None = None
                 ) -> dict[str, Any]:
    """Share the semantics of DISTINCT vs multiset and source-aligned ordering."""
    if distinct:
        # OPTIONAL results may mix unbound None and source-aligned identity
        # tuples in the same column. Python cannot order these directly;
        # sorting by their stable representation is diagnostic only.
        missing = sorted(set(gold) - set(candidate), key=repr)
        extra = sorted(set(candidate) - set(gold), key=repr)
    else:
        missing = list((Counter(gold) - Counter(candidate)).elements())
        extra = list((Counter(candidate) - Counter(gold)).elements())
    ordering = order_by or []
    if ordering:
        if any(direction.lower() != "asc" for _, direction in ordering):
            raise QueryPlanError("Only ascending source-key ordering validation is supported")
        sort_key = lambda row: tuple(row[index] for index, _ in ordering)
        correctly_ordered = [sort_key(r) for r in candidate] == sorted(sort_key(r) for r in candidate)
    else:
        correctly_ordered = True
    return {
        "status": "exact_match" if not missing and not extra and correctly_ordered else "mismatch",
        "missing": missing, "extra": extra, "order_correct": correctly_ordered,
        "source_count": len(set(gold)) if distinct else len(gold),
        "candidate_count": len(candidate),
        "comparison_policy": "source-aligned identities, normalized literals; DISTINCT" if distinct
                             else "source-aligned identities, normalized literals; multiset",
    }
