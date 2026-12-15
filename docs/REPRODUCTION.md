# Reproducing the benchmark

Start with the [installation and single prediction example](../README.md#try-one-archived-prediction). All commands below run from the checkout root. [Powered by CRTM](https://www.crtm.es/) · Madrid examples use processed historical data from CRTM, feed `20170629`.

## Check archived inputs

```sh
python replay/run.py --task exp1-gtfs_madrid_compact-cqs
```

This rebuilds one task in a temporary directory, compares it with its archived manifest and verifies each submission against that task. It makes no model calls. The original submission digest differs from the release digest because optional provider records are excluded. Mapping bytes and target-specific line endings are preserved.

| Task ID | Predictions | Additional local input |
|---|---:|---|
| `exp1-gtfs_madrid_compact-cqs` | 5 | None |
| `exp1-epo_ppds_curated-cqs` | 5 | None |
| `exp2-gtfs_madrid_compact-transmodel-cqs` | 5 | None |
| `exp3-epo_ppds_curated-context` | 2 | None |
| `exp3-gtfs_madrid_compact-context` | 5 | Linked GTFS context |

## Linked GTFS context

Check for `datasets/gtfs_compact/context/04_ontology_documentation.md`. The private migration copies the validated file locally and Git ignores it. A new clone needs this file for the enriched Madrid task, the all-task check and the complete test suite.

If the file is absent and you are permitted to adapt the [Open Transport specification](https://github.com/OpenTransport/linked-gtfs/blob/master/spec.md) locally, save the raw Markdown as `spec.md` outside the repository. The reviewed Git blob is `24db5d4d280720b678f89331bfbbbc5331c543ff`. The helper checks the input, extracts the original selection, adds the curator header and verifies the result. It cannot determine usage rights.

```sh
python scripts/restore_linked_gtfs.py ../spec.md
python replay/run.py
```

The expected result is `Verified 22 submission bundles`. A changed upstream revision is rejected. Keep the reconstructed document out of Git. The Linked GTFS ontology and the separate GTFS Schedule excerpt are already included.

## Run tests

A fresh checkout supports the fast and local profiles. Without the Linked GTFS document, pytest reports two skips for the enriched Madrid task. It still checks the mapping hashes and task bindings of all 22 submissions and rebuilds the four available tasks. An incorrect document fails verification.

For a complete release check, [restore the context](#linked-gtfs-context), run `python replay/run.py` and then run the full local profile. Expect 22 verified bundles and 883 local tests with zero skips. The full local profile includes the fast tests.

| Command | Coverage |
|---|---|
| `python -m pytest -q -rs` | Fast checks |
| `python -m pytest -q -m integration` | Local integration checks |
| `python -m pytest -q -rs -m "not external"` | All local tests |
| `python -m pytest -q -m external -rs` | 14 Java checks and 4 Transmodel checks with saved runs |

Use JDK 25.0.1, Apache Jena 6.3.0 and ROBOT 1.9.10 to match the Windows validation. Set `JENA_HOME` to the Jena installation directory and both `KGC_ROBOT_JAR` and `KGC_TEST_ROBOT_JAR` to the same ROBOT JAR. After a full replay set `KGC_TRANSMODEL_EVALUATION` to the directory containing the five Experiment 2 system folders. Check the skip summary before claiming external coverage.

## Score saved mappings

The runner verifies every selected task and submission before creating a scoring directory. If any input is missing or has changed, it stops before scoring. Use `--task` to select an available task when you have only a partial setup.

Supply local tool paths and a new output directory. The full replay can take hours. Add `--task exp1-gtfs_madrid_compact-cqs --system glm52` to score just the example, using a separate output directory.

```sh
python replay/run.py --out out/replay --robot /path/to/robot.jar --jena-home /path/to/apache-jena-6.3.0
```

Replay uses the strict M1 profile, lexical similarity and HermiT. The timeouts are 600 seconds for reasoning, 120 seconds for RIOT and 180 seconds per question. Enriched tasks use the registrations in `replay/context/`. For a new submission, run `kgc-bench evaluate --help` and supply the trusted task, submission, run ID and output path.

### Interpret the comparison

The runner updates `out/replay/comparison.json` after each submission. It exits nonzero for any differences, including additional metric keys. Confirm all 22 rows are present. Check each difference against the matching task and system in [expected.json](../replay/expected.json). Investigate changes to M1, missing archived metrics and changed statuses or scores separately from newly computed variants. For CS2 the comparison checks selected verdict fields.

The validated Windows run retained all 1,509 archived entries. Four successful enriched runs gained 60 additional E2 diagnostics because the evaluator now includes the Madrid sampling report and PPDS prefixes. The additions comprised 32 SA2, 12 SA3 and 16 SA4 entries. A matching count alone cannot establish equivalence. Keep the original denominators and report additional diagnostics separately.

Of 22 submissions, 14 materialized and eight had recorded M1 errors. Preserve those outcomes. Experiment 1 includes a recovered Apertus GTFS extraction and Experiment 2 an assisted Qwen 27B extraction. Keep these conditions distinct from strict predictions. The enriched DeepSeek PPDS mapping comes from the earlier successful retry.

The optional upstream [BLINKG comparison](https://github.com/citiususc/blinkg/tree/3ba9b5c3f1d01337cf975ee1b9efd988385125ff) requires a separate environment. Embedding comparisons require `all-mpnet-base-v2`.
