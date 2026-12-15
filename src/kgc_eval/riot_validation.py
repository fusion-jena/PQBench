"""SV2: strict RIOT validation on the original RDF serialization."""
from __future__ import annotations

import base64
import binascii
import json
import os
import shutil
import subprocess
import time
from importlib.resources import as_file, files
from pathlib import Path

SYNTAXES = {"ttl", "nt", "trig", "nq"}
PREFIX = "KGC_SV2\t"


def configured_jena_home(value: str | Path | None = None) -> str | None:
    home = value if value is not None else os.environ.get("JENA_HOME")
    return str(Path(home).expanduser().resolve()) if home else None


def parse_protocol(stdout: str) -> tuple[list[dict], str, str]:
    """Decode only the bridge's structured callbacks, never log severities."""
    diagnostics: list[dict] = []
    java_version = None
    completion = None
    for line in stdout.splitlines():
        if not line.startswith(PREFIX):
            continue
        if completion is not None:
            raise ValueError("Unexpected callback after completion")
        fields = line[len(PREFIX):].split("\t")
        if len(fields) == 5 and fields[0] == "DIAG":
            _, severity, row, col, encoded = fields
            if severity not in {"warning", "error", "fatal"}:
                raise ValueError("Unknown RIOT severity")
            diagnostics.append({
                "severity": severity,
                "line": int(row) if int(row) > 0 else None,
                "column": int(col) if int(col) > 0 else None,
                "message": base64.b64decode(encoded, validate=True).decode("utf-8"),
            })
        elif len(fields) == 2 and fields[0] == "JAVA" and java_version is None and fields[1]:
            java_version = fields[1]
        elif len(fields) == 2 and fields[0] == "DONE" and fields[1] in {"complete", "aborted"}:
            completion = fields[1]
        else:
            raise ValueError("Invalid RIOT bridge record")
    if java_version is None or completion is None:
        raise ValueError("Missing RIOT bridge completion or Java version")
    if completion == "aborted" and not diagnostics:
        raise ValueError("Aborted without a RIOT diagnostic")
    if completion == "complete" and any(d["severity"] != "warning" for d in diagnostics):
        raise ValueError("Completion conflicts with aborting diagnostic")
    return diagnostics, completion, java_version


def _text(value: str | bytes | None) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else (value or "")


def validate_rdf(graph: Path, *, jena_home: str | Path | None = None,
                 timeout: int = 120) -> dict:
    """Return a metric artifact, including null scores for infrastructure failures."""
    if timeout <= 0:
        raise ValueError("RIOT timeout must be positive")
    graph = Path(graph).resolve()
    home = configured_jena_home(jena_home)
    result = {
        "metric": "SV2", "validator": "Apache Jena RIOT",
        "strict": True, "checking": True,
        "graph": str(graph), "syntax": graph.suffix.lower().lstrip("."),
        "jena_home": home, "jena_arq_jar": None, "java_version": None,
        "timeout_seconds": timeout, "elapsed_seconds": None,
        "status": "blocked", "reason": None, "SV2": None,
        "Nwarn": None, "Nerr": None, "Nfatal": None, "Nissue": None,
        "diagnostics": [], "parse_completed": None,
        "returncode": None, "stdout": "", "stderr": "",
    }

    def stop(status, reason):
        result.update(status=status, reason=reason)
        return result

    if not graph.is_file():
        return stop("blocked", "RDF file not available")
    if result["syntax"] not in SYNTAXES:
        return stop("blocked", "Unsupported RDF syntax in the local RIOT profile")
    if home is None:
        return stop("blocked", "Apache Jena not configured; supply --jena-home or JENA_HOME")
    lib = Path(home) / "lib"
    arq = sorted(lib.glob("jena-arq-*.jar"))
    if len(arq) != 1:
        return stop("error", "Expected exactly one jena-arq JAR in JENA_HOME/lib")
    result["jena_arq_jar"] = arq[0].name
    java = shutil.which("java")
    if java is None:
        return stop("error", "Java JDK launcher not found on PATH")
    started = time.monotonic()
    try:
        with as_file(files("kgc_eval").joinpath("RiotValidator.java")) as bridge:
            # Java source-file mode, no Maven or persistent compilation required.
            command = [java, "-cp", str(lib / "*"), str(bridge),
                       str(graph), result["syntax"]]
            result["command"] = command
            completed = subprocess.run(command, capture_output=True, encoding="utf-8",
                                       errors="replace", timeout=timeout, check=False)
        result.update(returncode=completed.returncode, stdout=completed.stdout,
                      stderr=completed.stderr)
        if completed.returncode != 0:
            return stop("error", "RIOT bridge process failed; no trusted verdict")
        try:
            diagnostics, completion, java_version = parse_protocol(completed.stdout)
        except (ValueError, binascii.Error) as exc:
            return stop("error", f"Invalid RIOT bridge output: {exc}")
        counts = {key: sum(d["severity"] == severity for d in diagnostics)
                  for key, severity in (("Nwarn", "warning"), ("Nerr", "error"),
                                        ("Nfatal", "fatal"))}
        total = sum(counts.values())
        result.update(counts, Nissue=total, SV2=int(total == 0),
                      diagnostics=diagnostics, java_version=java_version,
                      parse_completed=completion == "complete", status="computed")
        return result
    except subprocess.TimeoutExpired as exc:
        result.update(stdout=_text(exc.stdout), stderr=_text(exc.stderr))
        return stop("error", "RIOT validation timed out")
    except OSError as exc:
        return stop("error", f"RIOT launch failed: {exc}")
    finally:
        result["elapsed_seconds"] = round(time.monotonic() - started, 6)


def write_sv2_report(result: dict, out: Path) -> None:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                   encoding="utf-8")
