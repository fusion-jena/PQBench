from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal


_CONSTANT_RE = re.compile(r"^constant\s*:\s*(.+)$", re.IGNORECASE)


@dataclass(frozen=True)
class SourceField:
    source: str
    reference: str


@dataclass(frozen=True)
class DataReference:
    source: str
    kind: Literal["reference", "constant_literal", "constant_iri"]
    value: str


def _split_source_and_value(raw: str, *, default_source: str | None = None) -> tuple[str, str]:
    text = raw.strip()
    if not text:
        raise ValueError("Empty BLINKG data reference")

    if " " in text:
        source, value = text.split(None, 1)
        return source.strip(), value.strip()

    if default_source:
        return default_source, text

    raise ValueError(
        f"Data reference {raw!r} is not source-qualified. "
        "Use '<filename> <column>' or provide exactly one source file."
    )


def parse_source_field(raw: str, *, default_source: str | None = None) -> SourceField:
    source, reference = _split_source_and_value(raw, default_source=default_source)
    if not reference:
        raise ValueError(f"Missing source reference in {raw!r}")
    return SourceField(source=source, reference=reference)


def parse_data_reference(raw: str, *, default_source: str | None = None) -> DataReference:
    source, value = _split_source_and_value(raw, default_source=default_source)

    constant_match = _CONSTANT_RE.match(value)
    if not constant_match:
        return DataReference(source=source, kind="reference", value=value)

    constant = constant_match.group(1).strip()
    if constant.startswith("<") and constant.endswith(">"):
        iri = constant[1:-1].strip()
        if not iri:
            raise ValueError(f"Empty IRI constant in {raw!r}")
        return DataReference(source=source, kind="constant_iri", value=iri)

    if constant.startswith('"'):
        try:
            literal = json.loads(constant)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid quoted constant in {raw!r}") from exc
        if not isinstance(literal, str):
            raise ValueError(f"Only string literal constants are currently supported: {raw!r}")
        return DataReference(source=source, kind="constant_literal", value=literal)

    raise ValueError(
        f"Invalid constant syntax in {raw!r}. "
        'Use constant:"literal" or constant:<http://example.org/resource>.'
    )
