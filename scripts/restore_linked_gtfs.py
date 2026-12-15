"""Build the frozen context from OpenTransport spec.md when local adaptation is permitted.
For local reproduction only. This utility grants no redistribution rights.
"""
import argparse
from hashlib import sha256
from pathlib import Path

SOURCE = "16093a73b6191ea45a0cfddf5a631b05f110fb7076dd85328847e2b821f7b8c1"
TARGET = "56cf19126c88da358c9b5f53a7acf55c727f19a5de9f5e8916f17f408415ac4f"
HEADER = b'# Upstream Linked GTFS specification\n\nSource: https://github.com/OpenTransport/linked-gtfs/blob/master/spec.md\nScreened Git blob: 24db5d4d280720b678f89331bfbbbc5331c543ff\n\nMapping-assisted guidance, from an upstream version that may differ from the supplied target. The registered ontology remains authoritative. Do not use any class, property or controlled value merely because it appears in this document; verify it against the supplied target vocabulary.\n\n'


def restore(source, dest):
    raw = source.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != SOURCE:
        raise SystemExit("Unexpected source. Check the reviewed OpenTransport spec.md revision.")
    lines = raw.splitlines(keepends=True)
    data = HEADER + b"".join(lines[:180] + lines[212:241])
    if sha256(data).hexdigest() != TARGET:
        raise SystemExit("Unexpected output. No file written.")
    if dest.exists():
        if dest.is_file() and dest.read_bytes() == data:
            print("Already verified", TARGET)
            return
        raise SystemExit("Existing output differs. Refusing to overwrite it.")
    with dest.open("xb") as f:
        f.write(data)
    print("Verified", TARGET)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("new_output", type=Path, nargs="?",
                        default=Path(__file__).resolve().parents[1] /
                        "datasets/gtfs_compact/context/04_ontology_documentation.md")
    args = parser.parse_args()
    restore(args.spec, args.new_output)
