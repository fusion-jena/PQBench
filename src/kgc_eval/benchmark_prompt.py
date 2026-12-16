"""Build a user message from the candidate files only."""
import json

from kgc_eval.benchmark_contracts import checked_file
from kgc_eval.prompt_ontology import annotation_protection_v2, compact_v2, parse_turtle

# Original Turtle labels for the only file with two auto-generated prefixes.
PREFIXES = {
    "ontologies/tm-organisations.ttl": {
        "ns1": "http://creativecommons.org/ns#",
        "ns2": "https://w3id.org/transmodel/organisations#",
    }
}


def render(task, directory, version, template_path):
    template = template_path.read_text(encoding="utf-8")
    if version == "target-json-pilot-v5-compact":
        start = template.index("=== BEGIN ADDITIONAL_CONTEXT_INSTRUCTIONS")
        end = template.index("=== BEGIN CQ_INSTRUCTIONS")
        template = template[:start] + template[end:]
    elif version != "target-json-pilot-v6-context":
        raise ValueError(f"Unknown prompt version {version}")

    inputs = task.inputs
    if not inputs.competency_questions:
        start = template.index("=== BEGIN CQ_INSTRUCTIONS")
        template = template[:start] + template[template.index("=== BEGIN OUTPUT_INSTRUCTIONS"):]
    if task.scenario == "arbitrary":
        # No target files are supplied. Keep the synthetic mapping example.
        intro = """=== BEGIN TASK ===
Construct a knowledge graph mapping for the supplied source records.
Choose existing vocabularies yourself. Use absolute IRIs and preserve meaningful
source data and relationships. Return mapping instructions only. The submitting
system must separately supply the local ontology files used by the mapping.
=== END TASK ===

"""
        template = intro + template[template.index("{{MAPPING_SPECIFICATION}}"):]
        template = template.replace("their supplied meaning", "their documented meaning")
        template = template.replace("about the source data and target ontology", "about the source data")
        template = template.replace("source records, target ontology and mapping specification",
                                    "source records and mapping specification")

    groups = {
        "MAPPING_SPECIFICATION": [task.mapping_specification],
        "SOURCE_DATA": inputs.data,
        "TARGET_ONTOLOGY": inputs.ontologies,
        "METADATA": inputs.metadata,
        "PUBLICATION": inputs.publications,
        "ONTOLOGY_DOCUMENTATION": inputs.ontology_documentation,
        "COMPETENCY_QUESTIONS": [inputs.competency_questions] if inputs.competency_questions else [],
    }
    files = {f.path: checked_file(directory, f.path).read_bytes()
             for group in groups.values() for f in group}
    graphs = {f.path: parse_turtle(files[f.path], "urn:kgc:ontology:" + f.path)
              for f in inputs.ontologies}
    annotations, protection = annotation_protection_v2(graphs.values())
    for kind, group in groups.items():
        if not group:
            template = template.replace("{{" + kind + "}}\n\n", "")
    pieces = []
    for line in template.splitlines(keepends=True):
        if not line.startswith("{{"):
            pieces.append(line)
            continue
        kind = line.strip()[2:-2]
        sections = []
        for item in groups[kind]:
            raw = files[item.path]
            if kind == "TARGET_ONTOLOGY":
                body, _ = compact_v2(raw, graphs[item.path], annotations, protection,
                                     prefixes=PREFIXES.get(item.path))
            else:
                body = raw.decode("utf-8")
            label = kind + " " + json.dumps(item.path, ensure_ascii=False)
            sections.append(f"=== BEGIN {label} ===\n{body}\n=== END {label} ===\n")
        pieces.append("\n".join(sections))
    return "".join(pieces).encode("utf-8")
