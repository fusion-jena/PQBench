"""Pure source-snapshot equivalence proofs shared by evaluator stages.

Callers must supply the complete verified ORIGINAL lexical relation, never
a filtered answer set or only materialized rows. These functions establish
source evidence, not ontology equivalence, RDF identity, or graph existence.
Metric-specific context, emission, ambiguity and path checks remain separate.
"""
from __future__ import annotations


def unique_nonempty_index(rows, key):
    """Original single-column key index; never infer uniqueness from RDF."""
    keys = [row.get(key) for row in rows]
    if not keys or not all(keys) or len(keys) != len(set(keys)):
        return None
    return dict(zip(keys, rows))


def verified_fk_agreement(child_rows, direct_fk, via_fk, via_index,
                          intermediate_fk, parent_index):
    """Verify a composed FK on the entire original child relation.

    A candidate path is eligible only if it preserves the annotated source
    constraint, independently of filters or materialized graph answers.
    Indexes must come from unique_nonempty_index.
    """
    return bool(child_rows and via_index and parent_index) and all(
        row.get(direct_fk) and row[direct_fk] in parent_index
        and row.get(via_fk) in via_index
        and via_index[row[via_fk]].get(intermediate_fk) == row[direct_fk]
        for row in child_rows)


def functional_key_projection(rows, left, right, *, nonblank=False):
    """Return a total lexical left-to-right key function, or None.

    Distinct left keys may share a right key. Blank values are retained
    unless a caller explicitly requests nonblank keys (e.g. attachment).
    """
    left, right = tuple(left), tuple(right)
    if (not rows or not left or not right
            or len(set(left)) != len(left) or len(set(right)) != len(right)
            or not all((set(left) | set(right)) <= row.keys() for row in rows)):
        return None
    forward = {}
    for row in rows:
        a = tuple(row[k] for k in left)
        b = tuple(row[k] for k in right)
        if nonblank and (not all(a) or not all(b)):
            return None
        if a in forward and forward[a] != b:
            return None
        forward[a] = b
    return forward


def key_partition_bijection(rows, left, right):
    """Return a lexical translation iff both full-source partitions coincide."""
    forward = functional_key_projection(rows, left, right)
    if forward is None or len(set(forward.values())) != len(forward):
        return None
    return forward


def equivalent_key_partitions(rows, left, right):
    return key_partition_bijection(rows, left, right) is not None


def verified_alternative_key(rows, template_columns, identity_columns):
    """Nonidentical same-source keys with identical lexical partitions."""
    actual, expected = set(template_columns), set(identity_columns)
    return (actual != expected
            and equivalent_key_partitions(rows, sorted(actual), sorted(expected)))


def verified_superkey(rows, template_columns, identity_columns):
    """Strict superset that does not split an original identity partition."""
    return (set(identity_columns) < set(template_columns)
            and verified_alternative_key(rows, template_columns, identity_columns))


def lexical_column_equivalence(rows, annotated, mapped):
    """Proof of row-wise identical nonblank lexical values across a table.

    Stricter than partition equivalence: a bijective code conversion is not
    a substitute for a join equality. Missing fields and blanks fail closed.
    """
    if annotated == mapped or not rows or not all(
            isinstance(row.get(annotated), str) and bool(row[annotated])
            and row[annotated] == row.get(mapped) for row in rows):
        return None
    return {"policy": "identical_nonblank_lexical_columns_full_snapshot_v1",
            "annotated_column": annotated, "mapped_column": mapped,
            "checked_rows": len(rows)}


def source_pair(file1, column1, file2, column2):
    """Unoriented pair of source-column references."""
    return frozenset(((file1, column1), (file2, column2)))
