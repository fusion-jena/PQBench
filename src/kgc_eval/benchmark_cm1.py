"""CM1 integration independent of M1 and target ontology selection."""
from kgc_eval.benchmark_contracts import MetricResult, checked_file, load_manifest, sha256_file
from kgc_eval.benchmark_quality import dump, error
from kgc_eval.evaluation.source_identity import require
from kgc_eval.evaluation.source_references import ReferenceRequirements, evaluate_cm1


def run_cm1(*, report, root, out, dataset, mapping, sources, preparation=None):
    path = dataset.evaluation.source_reference_spec
    if not path:
        return
    report.metrics[:] = [m for m in report.metrics if not (m.stage == "E1" and m.metric_id == "CM1")]
    try:
        spec_path = checked_file(root, path)
        spec = load_manifest(spec_path, ReferenceRequirements)
        require((spec.dataset_id, spec.dataset_version) == (dataset.id, dataset.version),
                "Source-reference inventory differs from dataset")
        result = evaluate_cm1(mapping, sources, spec, preparation=preparation)
        artifact = "evaluation/E1/cm1.json"
        result.update(policy="declared-source-reference-v1",
                      requirements_sha256=sha256_file(spec_path),
                      mapping_sha256=sha256_file(mapping),
                      source_sha256={p.name: sha256_file(p) for p in sources},
                      explicit_preparation=preparation is not None)
        dump(out / artifact, result)
        for variant in ("micro", "macro"):
            report.metrics.append(MetricResult(stage="E1", metric_id="CM1",
                variant=variant, status=result["status"], value=result[variant]["score"],
                reason="Declared field coverage; required inventory " + spec.status
                       + ("; unsupported clauses may hide field uses" if result["status"] == "partial" else ""),
                artifacts=[artifact]))
    except Exception as exc:
        error(report, out, "E1", "CM1", ["micro", "macro"], exc)
