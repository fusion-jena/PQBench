"""Write a small GTFS submission for a task prepared by kgc-bench."""
import argparse
import csv
import json
from pathlib import Path

from kgc_eval.benchmark_contracts import TaskManifest, load_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path, help="Prepared task directory")
    parser.add_argument("output", type=Path, help="New submission directory or --json response file")
    parser.add_argument("--json", action="store_true", help="Write an example model response instead of a submission")
    args = parser.parse_args()
    task = load_manifest(args.task / "task.json", TaskManifest)
    task.verify_files(args.task)
    if (task.dataset_id, task.ontology_set) != ("gtfs_madrid_compact", "gtfs"):
        parser.error("Use the gtfs_madrid_compact task with the gtfs ontology set.")

    ns = "http://vocab.gtfs.org/terms#"
    agency = "https://example.org/agency/{agency_id}"
    route = "https://example.org/route/{route_id}"
    header = ["Data Reference", "Ontology Property", "Entity Class", "Related Entity Class",
              "Subject Generation", "Join", "Datatype", "Language Annotations",
              "Function Name", "Function Output"]
    rows = [
        ["agency.csv agency_id", ns+"id", ns+"Agency", "", agency, "", "xsd:string", "", "", ""],
        ["routes.csv route_id", ns+"id", ns+"Route", "", route, "", "xsd:string", "", "", ""],
        ["routes.csv agency_id", ns+"agency", ns+"Route", ns+"Agency", route,
         "routes.csv agency_id = agency.csv agency_id", "", "", "", ""],
    ]
    if args.json:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        objects = [dict(zip(header, row)) | {"Object Term Type": ""} for row in rows]
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(objects, stream, indent=2)
            stream.write("\n")
        return
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "mapping.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)

    submission = {
        "schema_version": "1.0", "system_id": "route-count-demo",
        "task_id": task.task_id, "task_sha256": task.fingerprint(),
        "mapping": "mapping.csv",
        "ontologies": {"source": "benchmark", "ontology_set": "gtfs",
                       "used": ["ontologies/ontology_complete.ttl"]},
    }
    (args.output / "submission.json").write_text(
        json.dumps(submission, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
