# Reproducing the benchmark

Start with the [installation instructions](../README.md#install). All commands below run from the checkout root. [Powered by CRTM](https://www.crtm.es/) · Madrid examples use processed historical data from CRTM, feed `20170629`.

## Check archived inputs

```sh
python replay/run.py --task exp1-gtfs_madrid_compact-cqs
```

This rebuilds one task in a temporary directory, compares it with its archived manifest and verifies each submission against that task. It makes no model calls. The original submission digest differs from the release digest because optional provider records are excluded. Compare a new report with `submission_sha256` in the archive. The field `archived_submission_sha256` records the historic bundle. Mapping bytes and target-specific line endings are preserved.

| Task ID | Predictions | Additional local input |
|---|---:|---|
| `exp1-gtfs_madrid_compact-cqs` | 5 | None |
| `exp1-epo_ppds_curated-cqs` | 5 | None |
| `exp2-gtfs_madrid_compact-transmodel-cqs` | 5 | None |
| `exp3-epo_ppds_curated-context` | 2 | None |
| `exp3-gtfs_madrid_compact-context` | 5 | Linked GTFS context |

## Linked GTFS context

Check for `datasets/gtfs_compact/context/04_ontology_documentation.md`. Git ignores this local file. A new clone needs this file for the enriched Madrid task, the all-task check and the complete test suite.

If the file is absent and you are permitted to adapt the [Open Transport specification](https://github.com/OpenTransport/linked-gtfs/blob/67f77a62508a1c4954695153af17ff6bbbb09cca/spec.md) locally, save the raw Markdown as `spec.md` in the parent directory of the checkout. Use the linked revision and preserve the original bytes. Saving the HTML page or adding a byte order mark changes the hash. The reviewed Git blob is `24db5d4d280720b678f89331bfbbbc5331c543ff`. The helper checks the input, extracts the original selection, adds the curator header and verifies the result. It cannot determine usage rights.

```sh
python scripts/restore_linked_gtfs.py ../spec.md
python replay/run.py
```

The reconstructed file has SHA-256 `56cf19126c88da358c9b5f53a7acf55c727f19a5de9f5e8916f17f408415ac4f`. The expected result is `Verified 22 submission bundles`. A change to the expected source content is rejected. Keep the reconstructed document out of Git. The Linked GTFS ontology and the separate GTFS Schedule excerpt are already included.

## Run tests

A fresh checkout supports the fast and local profiles. Without the Linked GTFS document, pytest reports two skips for the enriched Madrid task. It still checks the mapping hashes and task bindings of all 22 submissions and rebuilds the four available tasks. An incorrect document fails verification.

For a complete release check, [restore the context](#linked-gtfs-context), run `python replay/run.py` and then run the full local profile. Expect 22 verified bundles and 883 local tests with zero skips. The full local profile includes the fast tests.

| Command | Coverage |
|---|---|
| `python -m pytest -q -rs` | Fast checks |
| `python -m pytest -q -m integration` | Local integration checks |
| `python -m pytest -q -rs -m "not external"` | All local tests |
| `python -m pytest -q -m external -rs` | 14 Java checks and 4 Transmodel checks with saved runs |

## Score saved mappings

The [runner](../replay/run.py) verifies every selected task and submission before creating a scoring directory. Without `--out` it only verifies inputs. With `--out` it recomputes scores. Each scoring run needs a fresh directory. If you have only the bundled resources, select a task other than enriched Madrid.

Use JDK 25.0.1, Apache Jena 6.3.0 and ROBOT 1.9.10 to match the Windows validation. Put the JDK on `PATH`, extract the Jena binary distribution and obtain the standalone ROBOT JAR. Adjust the two tool paths below. The Jena directory must contain `lib/jena-arq-*.jar`. Use a short path for the checkout.

### Windows PowerShell

```powershell
java -version
$env:JENA_HOME = "$HOME\tools\apache-jena-6.3.0"
$env:KGC_ROBOT_JAR = "$HOME\tools\robot\robot.jar"
$env:KGC_TEST_ROBOT_JAR = $env:KGC_ROBOT_JAR
Get-Item "$env:JENA_HOME\lib\jena-arq-*.jar", "$env:KGC_ROBOT_JAR"
python replay/run.py --task exp1-gtfs_madrid_compact-cqs --system glm52 --out out/one --robot "$env:KGC_ROBOT_JAR" --jena-home "$env:JENA_HOME"
```

For the complete run, [restore the context](#linked-gtfs-context) first. You can skip the single-system run above if you already set the variables.

```powershell
python replay/run.py --out out/replay --robot "$env:KGC_ROBOT_JAR" --jena-home "$env:JENA_HOME"
```

### POSIX shell

```sh
java -version
export JENA_HOME="$HOME/tools/apache-jena-6.3.0"
export KGC_ROBOT_JAR="$HOME/tools/robot/robot.jar"
export KGC_TEST_ROBOT_JAR="$KGC_ROBOT_JAR"
ls "$JENA_HOME"/lib/jena-arq-*.jar "$KGC_ROBOT_JAR"
python replay/run.py --task exp1-gtfs_madrid_compact-cqs --system glm52 --out out/one --robot "$KGC_ROBOT_JAR" --jena-home "$JENA_HOME"
```

For the complete run, [restore the context](#linked-gtfs-context) first.

```sh
python replay/run.py --out out/replay --robot "$KGC_ROBOT_JAR" --jena-home "$JENA_HOME"
```

### Checkpoints

The single-system example should materialize, pass strict RIOT, and give PQ4 F1 of 98.2% and PQ5 of 13/17. Inspect `out/one/exp1-gtfs_madrid_compact-cqs/glm52/report.json`. To run one whole task, omit `--system` and choose a new directory. For a new [submission](SUBMISSIONS.md), pass the same `--robot` and `--jena-home` arguments to `kgc-bench evaluate`.

The full replay can take hours. Verification messages precede scoring. The runner writes `out/replay/comparison.json` after each finished evaluation. To check progress in a second PowerShell window at the same checkout root, run `(Get-Content out/replay/comparison.json -Raw | ConvertFrom-Json).Count` after the first result appears. A slow run can spend a long time on one system. An interrupted run requires a fresh output directory.

Replay uses strict M1, lexical similarity with threshold 0.8 and HermiT. The timeouts are 600 seconds for reasoning, 120 seconds for RIOT and 180 seconds per question. Enriched tasks use [separate registrations](../replay/context/).

### Interpret the comparison

The runner exits nonzero for **any** difference, including a new metric key. A missing or incomplete comparison file means the full replay has not been verified. For the complete run expect 22 distinct task/system pairs. Run the [Table 2 script](REVIEWER_GUIDE.md#reconstruct-table-2) with `--reports out/replay` to summarize differences on standard error and extract the scores.

- Investigate every `M1` difference and every key already in [expected.json](../replay/expected.json) for the corresponding task and system. These can mean a missing entry, a status change or a value change. Numeric comparisons use relative tolerance `1e-10` and absolute tolerance `1e-12`. CS2 reasoning compares only the archived verdict fields.
- A difference for a key absent from that archived row is an addition. Check its status and evidence before using it. Retain the published scope for comparisons.
- The previous Windows validation matched all 1,509 archived entries. Four successful enriched runs gained 60 E2 diagnostics after the evaluator gained access to the Madrid sampling report and PPDS prefixes. These comprised 32 SA2, 12 SA3 and 16 SA4 entries, including four OWL SA3 entries. Matching the count alone cannot establish equivalence.
- Expect 14 successful materializations and eight recorded M1 errors. An expected failure can reproduce exactly. The [reviewer guide](REVIEWER_GUIDE.md#read-the-columns) explains the extraction conditions and denominators.

### Run external checks after replay

Point the Transmodel checks to the directory containing the five Experiment 2 system folders. Keep the tool variables set. In PowerShell use

```powershell
$env:KGC_TRANSMODEL_EVALUATION = (Resolve-Path "out/replay/exp2-gtfs_madrid_compact-transmodel-cqs").Path
python -m pytest -q -m external -rs
```

In a POSIX shell use

```sh
export KGC_TRANSMODEL_EVALUATION="$PWD/out/replay/exp2-gtfs_madrid_compact-transmodel-cqs"
python -m pytest -q -m external -rs
```

Expect 14 Java checks and four Transmodel checks. Inspect the skip summary before claiming external coverage. Record the repository revision, tool versions, selected tasks and comparison output alongside any reported results.
