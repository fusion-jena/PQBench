from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Mapping

import yaml

from kgc_eval.blinkg_adapter.validation import MappingValidationError


DEFAULT_PREFIXES: dict[str, str] = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "owl": "http://www.w3.org/2002/07/owl#",
}

_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_CURIE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_.-]*):(.*)$")


def _validate_prefix_mapping(raw: object, *, source: str) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise MappingValidationError(
            f"Prefix registry {source} must contain a JSON/YAML object of prefix-to-IRI mappings."
        )

    if "prefixes" in raw and isinstance(raw["prefixes"], dict):
        raw = raw["prefixes"]

    prefixes: dict[str, str] = {}
    for prefix, namespace in raw.items():
        prefix = str(prefix).strip()
        namespace = str(namespace).strip()

        if not _PREFIX_RE.fullmatch(prefix):
            raise MappingValidationError(
                f"Invalid prefix name {prefix!r} in {source}."
            )
        if not namespace.startswith(("http://", "https://", "urn:")):
            raise MappingValidationError(
                f"Prefix {prefix!r} in {source} must map to an absolute namespace IRI, "
                f"got {namespace!r}."
            )
        prefixes[prefix] = namespace

    return prefixes


def load_prefixes(path: Path) -> dict[str, str]:
    """Load a prefix registry from JSON or YAML."""
    suffix = path.suffix.lower()
    try:
        with path.open("r", encoding="utf-8") as handle:
            if suffix == ".json":
                raw = json.load(handle)
            elif suffix in {".yaml", ".yml"}:
                raw = yaml.safe_load(handle)
            else:
                raise MappingValidationError(
                    f"Unsupported prefix registry format {path.suffix!r}; use JSON or YAML."
                )
    except (OSError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise MappingValidationError(f"Could not read prefix registry {path}: {exc}") from exc

    return _validate_prefix_mapping(raw, source=str(path))


def build_prefix_registry(
    *,
    base_prefix: str = "http://example.org/",
    extra_prefixes: Mapping[str, str] | None = None,
) -> dict[str, str]:
    prefixes = dict(DEFAULT_PREFIXES)
    prefixes["ex"] = base_prefix
    if extra_prefixes:
        prefixes.update(
            _validate_prefix_mapping(dict(extra_prefixes), source="provided prefix mapping")
        )
    return prefixes


def expand_curie(value: str, prefixes: Mapping[str, str], *, field_name: str) -> str:
    """Expand an absolute IRI or CURIE into an absolute IRI."""
    text = value.strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()

    if text.startswith(("http://", "https://", "urn:")):
        return text

    match = _CURIE_RE.fullmatch(text)
    if not match:
        raise MappingValidationError(
            f"{field_name} value {value!r} is neither an absolute IRI nor a CURIE."
        )

    prefix, local = match.groups()
    if prefix not in prefixes:
        raise MappingValidationError(
            f"Unknown prefix {prefix!r} in {field_name} value {value!r}. "
            "Declare it in prefixes.json/prefixes.yaml or via --prefixes."
        )
    if not local:
        raise MappingValidationError(f"CURIE {value!r} has an empty local part.")

    return prefixes[prefix] + local


def expand_iri_template(value: str, prefixes: Mapping[str, str]) -> str:
    """Expand a leading CURIE in an IRI template while preserving template variables."""
    text = value.strip()

    # A single source reference such as {gbif_uri} is not a CURIE template.
    if re.fullmatch(r"\{[^{}]+\}", text):
        return text

    if text.startswith("<") and text.endswith(">"):
        return text[1:-1].strip()

    if text.startswith(("http://", "https://", "urn:")):
        return text

    match = _CURIE_RE.match(text)
    if not match:
        # Preserve legacy relative templates. URI-template validation can decide
        # later whether these are acceptable for a particular benchmark run.
        return text

    prefix = match.group(1)
    local = match.group(2)
    if prefix not in prefixes:
        raise MappingValidationError(
            f"Unknown prefix {prefix!r} in Subject Generation value {value!r}. "
            "Declare it in prefixes.json/prefixes.yaml or via --prefixes."
        )
    return prefixes[prefix] + local
