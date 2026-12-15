"""Conservative adapter for ROBOT 1.9.10 logical-validation diagnostics.

ROBOT exits nonzero for both inconsistency and incoherence. Its exact
ReasonerHelper messages distinguish these cases. Unknown messages fail closed.
No profile validation is performed, so the full-input CS2 remains undefined;
the engine's finding is reported separately with its coverage limitations.
"""
from __future__ import annotations

import re

from kgc_eval.reasoner import ReasonerRun


def summarize_reasoning(run: ReasonerRun) -> dict:
    log = run.stdout + "\n" + run.stderr
    parse_counts = re.findall(r"Input ontology contains (\d+) triple\(s\) that could not be parsed", log)
    unparsed = max(map(int, parse_counts), default=0)
    unsupported = [line for line in log.splitlines() if re.search(r"unsupported|not supported|incomplete reasoning|incompleteness|ignored axiom", line, re.I)]
    known_version = run.robot_version == "ROBOT version 1.9.10"
    # ROBOT 1.9.10/HermiT emits this diagnostic for malformed typed literals.
    # It establishes a rejected input, not a logical inconsistency verdict.
    malformed = [line.strip() for line in log.splitlines() if re.search(
        r'\bLiteral\s+.+\^\^<[^>]+>\s+is malformed\s*\.?\s*$', line)]
    outcome = "undetermined"
    observed = None
    n_unsat = None
    unsat_classes = []
    execution = run.status
    if "OutOfMemoryError" in log:
        execution = "out_of_memory"
    elif run.status in {"timeout", "unavailable"}:
        execution = run.status
    elif known_version and run.status == "failed" and run.returncode not in (None, 0) and malformed:
        execution = "malformed_input"
    elif re.search(r"UnsupportedOperationException|UnsupportedDatatypeException", log):
        execution = "unsupported_input"
    elif known_version:
        if re.search(r"ReasonerHelper\s+- The ontology is inconsistent\.", log):
            outcome, observed, execution = "inconsistent", False, "completed"
        elif match := re.search(r"ReasonerHelper\s+- There are (\d+) unsatisfiable classes in the ontology\.", log):
            # ReasonerHelper reaches this branch only AFTER isConsistent().
            outcome, observed, execution = "consistent_with_unsatisfiable_classes", True, "completed"
            n_unsat = int(match.group(1))
            unsat_classes = sorted(set(re.findall(r"ReasonerHelper\s+-\s+unsatisfiable: (\S+)", log)))
        elif re.search(r"ReasonerHelper\s+- There are \d+ unsatisfiable properties in the ontology\.", log):
            outcome, observed, execution, n_unsat = "consistent_with_unsatisfiable_properties", True, "completed", 0
        elif run.status == "ok" and run.returncode == 0:
            outcome, observed, execution, n_unsat = "consistent", True, "completed", 0
    limitations = ["Input OWL profile has not been validated; no full-input CS2 score is assigned."]
    if run.reasoner.lower() == "elk":
        limitations.append("ELK checks its supported fragment; unsupported axioms may be ignored even without a warning.")
    if unparsed:
        limitations.append(f"OWLAPI did not parse {unparsed} input triples into OWL axioms.")
    if unsupported:
        limitations.append("The log reports unsupported features or incomplete reasoning.")
    if execution == "malformed_input":
        limitations.append("Reasoner rejected a malformed typed literal; no logical verdict was produced.")
    if not known_version:
        limitations.append("Logical diagnostic parsing is validated only for ROBOT 1.9.10.")
    return {
        "execution_status": execution,
        "RunSuccess": int(execution == "completed"),
        "CS2": None,
        "reasoner_outcome": outcome,
        "observed_consistent": observed,
        "Nunsat_observed": n_unsat,
        "unsatisfiable_classes_observed": unsat_classes,
        "coverage": "partial_or_unverified",
        "unparsed_triples": unparsed,
        "unsupported_messages": unsupported,
        "malformed_literal_messages": malformed if execution == "malformed_input" else [],
        "limitations": limitations,
        "reasoner": run.reasoner,
        "robot_version": run.robot_version,
        "elapsed_seconds": run.elapsed_seconds,
    }


def compare_baseline(baseline: dict, candidate: dict) -> str:
    if baseline["observed_consistent"] is False:
        return "Baseline already reports inconsistency; candidate attribution is undetermined."
    if baseline["observed_consistent"] is True and candidate["observed_consistent"] is False:
        return "Inconsistency was observed only after adding the candidate graph, within the recorded reasoning coverage."
    if baseline["observed_consistent"] is True and candidate["observed_consistent"] is True:
        return "No inconsistency detected in either run within the recorded reasoning coverage."
    return "Baseline/candidate comparison is undetermined because a logical finding is unavailable."
