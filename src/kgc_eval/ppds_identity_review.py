"""Verification of pinned PPDS resources."""
import hashlib


def verify_blob(path, expected):
    """Check pinned repository content, allowing only Git checkout EOL conversion."""
    raw = path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    for candidate in (raw, lf, lf.replace(b"\n", b"\r\n")):
        blob = b"blob " + str(len(candidate)).encode("ascii") + b"\0" + candidate
        if hashlib.sha1(blob).hexdigest() == expected:
            return hashlib.sha256(candidate).hexdigest()
    raise ValueError(f"Pinned PPDS artifact differs: {path}")
