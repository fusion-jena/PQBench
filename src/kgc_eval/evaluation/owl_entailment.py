"""Full OWL entailment for the existing named-assertion SA3 denominator.

Translate queries into the opposite *original* reasoning input instead of
renaming its individuals. Reuse GTFS full_graphs' injective correspondence
tokens and the existing SA3 precision/recall/F1 formula. Never turn a
failed entailment query into a negative answer.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
from pathlib import Path

from rdflib import Graph, URIRef, Literal, RDF, OWL, XSD
from kgc_eval.evaluation.entailment import _prf


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def query_rows(source, target, ontology, scope, side):
    other = "reference" if side == "candidate" else "candidate"
    maps = scope["entity_tokens"]
    mapping = maps[side]
    reverse = {token: iri for iri, token in maps[other].items()}
    protected = {str(n) for triple in ontology for n in triple if isinstance(n, URIRef)}
    used = protected | {str(n) for graph in (source, target) for triple in graph
                        for n in triple if isinstance(n, URIRef)}
    subjects = {str(s) for s in source.subjects() if isinstance(s, URIRef)}
    target_subjects = {str(s) for s in target.subjects() if isinstance(s, URIRef)}
    translated = {}
    for iri, token in sorted(mapping.items()):
        counterpart = reverse.get(token)
        if iri in protected or counterpart in protected:
            # An ontology-defined identity must not be renamed or confused
            # with a generated identity. Object-only named terms stay intact.
            if counterpart is not None and counterpart != iri:
                raise ValueError("Correspondence would rename an ontology-defined term")
            if counterpart is None and (iri in subjects or iri in target_subjects):
                raise ValueError("Unresolved ontology-defined subject correspondence")
            translated[iri] = iri
        elif counterpart is not None:
            translated[iri] = counterpart
        else:
            fresh = "urn:kgc:sa3:fresh:" + side + ":" + hashlib.sha256(iri.encode()).hexdigest()
            while fresh in used:
                fresh += ":fresh"
            used.add(fresh)
            translated[iri] = fresh
    if len(set(translated.values())) != len(translated):
        raise ValueError("Noninjective entailment query translation")
    rows = []
    for s,p,o in sorted(source, key=lambda t: tuple(n.n3() for n in t)):
        if not isinstance(s, URIRef) or not isinstance(p, URIRef):
            raise ValueError("SA3 named assertion backend does not support anonymous/schema subjects")
        ss = str(s)
        if p == RDF.type:
            if not isinstance(o, URIRef):
                raise ValueError("Anonymous class expression unsupported")
            kind, predicate, obj = "type", str(o), ""
        elif isinstance(o, Literal):
            kind, predicate, obj = "data", str(p), ""
        elif isinstance(o, URIRef):
            kind = "same" if p == OWL.sameAs else "different" if p == OWL.differentFrom else "object"
            predicate, obj = str(p), str(o)
        else:
            raise ValueError("Anonymous object unsupported")
        # OWLAPI verifies exact original axiom membership. Non-logical
        # annotations or declarations fail closed instead of being omitted.
        lexical = str(o) if kind == "data" else ""
        language = (o.language or "") if kind == "data" else ""
        datatype = str(o.datatype or XSD.string) if kind == "data" else ""
        rows.append((kind, predicate, ss, obj, translated[ss],
                     translated[obj] if obj else "", lexical, language, datatype))
    return rows


def encode(value):
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def parse_results(stdout, n):
    results, done = {}, []
    for line in stdout.splitlines():
        if not line.startswith("KGC_SA3\t"):
            continue
        parts = line.split("\t")
        if len(parts) == 4 and parts[1] == "RESULT" and parts[3] in ("0", "1"):
            idx = int(parts[2])
            if idx in results:
                raise ValueError("Duplicate entailment result")
            results[idx] = int(parts[3])
        elif len(parts) == 3 and parts[1] == "DONE":
            done.append(int(parts[2]))
        else:
            raise ValueError("Malformed entailment result")
    if done != [n] or set(results) != set(range(n)):
        raise ValueError("Incomplete entailment results")
    return results


def probe(source_input, target_input, rows, robot, folder, timeout, *, schema=False):
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "queries.tsv"
    file.write_text("".join(str(i)+"\t"+r[0]+"\t"+"\t".join(map(encode, r[1:]))+"\n"
                           for i,r in enumerate(rows)), encoding="utf-8")
    # Use the same ROBOT distribution as CS2, not a separately resolved
    # OWLAPI/HermiT version. A jar and JDK source launcher are required.
    command = [*robot[:1], "-cp", robot[2], str(Path(__file__).parents[1]/"EntailmentProbe.java"),
               str(source_input), str(target_input), str(file)]
    if schema:
        command.append("schema")
    (folder/"command.json").write_text(json.dumps(command, indent=2), encoding="utf-8")
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        from kgc_eval.evaluation.owl_profile import _text
        (folder/"stdout.txt").write_text(_text(exc.stdout), encoding="utf-8")
        (folder/"stderr.txt").write_text(_text(exc.stderr), encoding="utf-8")
        raise ValueError("OWL entailment probe timed out") from exc
    (folder/"stdout.txt").write_text(result.stdout, encoding="utf-8")
    (folder/"stderr.txt").write_text(result.stderr, encoding="utf-8")
    if result.returncode or re.search(r"triple\(s\) that could not be parsed|unsupported|not supported|ignored axiom|incomplete reasoning",
                                     result.stdout+"\n"+result.stderr, re.I):
        raise ValueError("Entailment execution failed or reported incomplete coverage; see probe logs")
    answers = parse_results(result.stdout, len(rows))
    return {"total": len(rows), "entailed": sum(answers.values()),
            "unentailed_indices": [i for i,v in sorted(answers.items()) if not v]}


def verify_reasoning_side(observed, name, expected, *, allow_inconsistent=False):
    """Reusable strict gate for the exact prepared CS2 input."""
    prep = observed.get("preparation") or {}
    acceptable = (0,1) if allow_inconsistent else (1,)
    if (observed.get("CS2") not in acceptable
            or observed.get("coverage") != "validated_local_owl2dl"
            or observed.get("robot_version") != "ROBOT version 1.9.10"
            or str(observed.get("reasoner", "")).lower() != "hermit"
            or not prep.get("reasoning_input")
            or sha(prep["reasoning_input"]) != prep.get("input_sha256")
            or observed.get("profile_validation", {}).get("status") != "in_profile"
            or observed.get("profile_validation", {}).get("input_sha256") != prep.get("input_sha256")
            or prep.get("unresolved_imports") != []):
        raise ValueError("Strict consistency/coverage or input fingerprint unavailable: "+name)
    documents = prep.get("ontology_inventory") or []
    if not documents or any(sha(doc["path"]) != doc["sha256"] for doc in documents):
        raise ValueError("Ontology document fingerprint unavailable: "+name)
    if (prep.get("data_sha256") != expected
            or (expected is not None and sha(prep["data_graph"]) != expected)
            or (expected is None and prep.get("data_graph") is not None)):
        raise ValueError("Reasoned graph differs from expected graph: "+name)
    return (sorted(doc["sha256"] for doc in documents), prep.get("import_registry_sha256"))


def verify_inputs(scope, evidence):
    """Require the same ontology snapshot and original graph bytes in all runs."""
    signatures = []
    for name in ("baseline", "candidate", "reference"):
        expected = None if name == "baseline" else scope[name+"_graph_sha256"]
        signatures.append(verify_reasoning_side(evidence.get(name, {}), name, expected,
                                                allow_inconsistent=name=="candidate"))
    if any(s != signatures[0] for s in signatures[1:]):
        raise ValueError("Reasoning ontology snapshots differ")


def evaluate_owl(predicted, reference, ontology, scope, evidence, work, robot_command, timeout):
    """Use exactly the CS2-prepared and profile-checked reasoning inputs."""
    verify_inputs(scope, evidence)
    if evidence["candidate"]["CS2"] == 0:
        scores = _prf(0, len(predicted), 0, len(reference))
        scores.update(precision=0.0, recall=0.0, f1=0.0,
                      policy="hermit-directed-named-assertions-v1",
                      outcome="zero_due_to_strict_candidate_inconsistency",
                      limitations=["Inconsistent candidate; entailment explosion not scored."])
        return scores
    if not (robot_command and len(robot_command) == 3 and robot_command[1] == "-jar"):
        raise ValueError("SA3 requires the pinned ROBOT jar and JDK")
    c, r = (evidence[x]["preparation"] for x in ("candidate","reference"))
    # Reuse the full-denominator projection, without actually renaming the
    # source ontology or adding query axioms to the target.
    cq = query_rows(predicted, reference, ontology, scope, "candidate")
    rq = query_rows(reference, predicted, ontology, scope, "reference")
    p = probe(c["reasoning_input"], r["reasoning_input"], cq, robot_command, work/"precision", timeout)
    g = probe(r["reasoning_input"], c["reasoning_input"], rq, robot_command, work/"recall", timeout)
    return {**_prf(p["entailed"], p["total"], g["entailed"], g["total"]),
            "policy": "hermit-directed-named-assertions-v1",
            "outcome": "completed",
            "precision_evidence": p, "recall_evidence": g,
            "reasoning_inputs": {x: evidence[x]["preparation"]["input_sha256"]
                                 for x in ("baseline","candidate","reference")},
            "limitations": ["Full OWL DL entailment for explicit named logical assertions only.",
                            "Alignment is evidence-based; unresolved correspondence remains a limitation."]}
