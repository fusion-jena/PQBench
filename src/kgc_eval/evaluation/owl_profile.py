"""Validate exactly the local reasoning input, preserving diagnostic evidence."""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from kgc_eval.cs2 import summarize_reasoning

PASS = "OWL 2 DL Profile Report: [Ontology and imports closure in profile]"
FAIL = "OWL 2 DL Profile Report: Ontology and imports closure NOT in profile. The following violations are present:"


def parse_profile(text, returncode):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] == FAIL and len(lines) > 1:
        # OWLAPI may render one annotation over multiple lines.
        categories = {}
        for line in lines[1:]:
            match = re.match(r"^(Use of undeclared (?:annotation property|data property|object property|class|datatype|individual)|"
                             r"Cannot pun between properties|Datatype IRI also used as Class IRI|"
                             r"Use of reserved vocabulary for [^:]+|"
                             r"Use of defined datatype in datatype restriction|"
                             r"Use of non-simple property[^:]*)(?:[: ]|$)", line)
            if match:
                key = match.group(1)
                categories[key] = categories.get(key, 0) + 1
        return {"status": "out_of_profile", "violations": None,
                "report_nonempty_lines": len(lines) - 1,
                "recognized_diagnostic_occurrences": sum(categories.values()),
                "diagnostic_categories": categories,
                "count_note": "Recognized diagnostic starts only; multiline text and unknown categories prevent an exact count."}
    if lines == [PASS] and returncode == 0:
        return {"status": "in_profile", "violations": 0}
    return {"status": "undetermined", "violations": None}


def validate_profile(run, timeout=600):
    """ROBOT loads the same serialized input as HermiT; never fetch imports."""
    result = {"status": "unavailable", "violations": None, "profile": "DL",
              "command": None, "returncode": None, "stdout": "", "stderr": "",
              "report": None, "input_sha256": None}
    if not run.robot_command or not run.reasoning_input:
        return result
    path = Path(run.reasoning_input)
    if not path.is_file():
        return result
    result["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    output = path.parent / "owl2dl_profile.txt"
    output.unlink(missing_ok=True)
    command = [*run.robot_command, "validate-profile", "--profile", "DL",
               "--input", str(path), "--output", str(output)]
    result["command"] = command
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        result.update(status="timeout", stdout=_text(exc.stdout), stderr=_text(exc.stderr))
        return result
    except OSError as exc:
        result.update(status="error", stderr=str(exc))
        return result
    result.update(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    if output.is_file():
        result["report"] = output.name
        result.update(parse_profile(output.read_text(encoding="utf-8", errors="replace"), proc.returncode))
    if run.robot_version != "ROBOT version 1.9.10":
        result["status"] = "undetermined"
    return result


def _text(value):
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def covered_reasoning(run, profile):
    """Conservative gate; profile conformance is necessary but not sufficient."""
    observed = summarize_reasoning(run)
    reasons = []
    if profile["status"] != "in_profile":
        reasons.append("OWL 2 DL profile: " + profile["status"])
    if run.reasoner.lower() != "hermit":
        reasons.append("Reasoner is not HermiT")
    if run.robot_version != "ROBOT version 1.9.10":
        reasons.append("ROBOT version not validated")
    if run.stripped_imports and (run.unresolved_imports is None or run.unresolved_imports):
        reasons.append("Import declarations removed; full import closure not verified")
    elif run.unresolved_imports:
        reasons.append("Unresolved or malformed import declarations")
    log = profile.get("stdout", "") + "\n" + profile.get("stderr", "")
    if observed["unparsed_triples"] or re.search(r"triple\(s\) that could not be parsed", log, re.I):
        reasons.append("Unparsed input triples")
    if observed["unsupported_messages"] or re.search(
            r"unsupported|not supported|incomplete reasoning|ignored axiom", log, re.I):
        reasons.append("Unsupported or incomplete reasoning reported")
    if observed["execution_status"] == "malformed_input":
        reasons.append("Reasoner rejected malformed typed literal input")
    if observed["RunSuccess"] != 1 or observed["observed_consistent"] is None:
        reasons.append("No completed logical verdict")
    preparation = getattr(run, "preparation", None)
    if preparation and profile.get("input_sha256") != preparation["input_sha256"]:
        reasons.append("Profile input differs from prepared reasoning input")
    observed.update(profile_validation=profile,
                    preparation=preparation,
                    unresolved_imports=run.unresolved_imports,
                    coverage="validated_local_owl2dl" if not reasons else "partial_or_unverified",
                    coverage_blockers=reasons,
                    CS2=int(observed["observed_consistent"]) if not reasons else None,
                    Nunsat=observed["Nunsat_observed"] if not reasons else None)
    observed["limitations"] = reasons or [
        "Validated local OWL 2 DL input with pinned ROBOT/HermiT diagnostics; no claim about unavailable external axioms."]
    return observed
