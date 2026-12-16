# Expanded results

[Experiment 1](#experiment-1) · [Experiment 2](#experiment-2) · [Experiment 3](#experiment-3) · [Column guide](#column-guide) · [Export all variants](#export-all-variants)

These tables cover all 22 selected predictions in the [paper archive](../replay/expected.json).
The mapping tables include every prediction. The graph and answer tables include the 14 successful materializations.
Select a system in the mapping table to inspect its submitted mapping.

**Reading the scores.** Values are percentages rounded to one decimal, except for verdicts, counts and fractions.
A dagger (†) marks a partial result. A dash (—) means no score is available. N/A means the measure does not apply.
Measured zeroes are included in the tables. All materializations use strict M1. The labels *recovered* and *assisted*
describe [response extraction](PROMPTS.md) before M1.

**Why the extra columns matter.** In Experiment 2, GLM and DeepSeek both answer 14 of 17 questions exactly.
GLM matches 365 of 1,180 expected tuples and DeepSeek matches 1,143. PQ3 weights questions equally,
whereas PQ4 pools tuples. Inspect both before drawing conclusions about answer quality.

## Experiment 1

**Baseline.** GTFS and ePO are the supplied targets. The two references are provisional. 6 of 10 mappings materialized.

### Mapping checks

| Dataset | System | SV1 | SA1 | CS1 I/U | CN4 | CM1 | M1 |
|---|---|---:|---:|---:|---:|---:|---:|
| Madrid | [GLM](../replay/submissions/exp1-gtfs_madrid_compact-cqs/glm52/mapping.csv) | 100.0† | 55.6† | 2.0/26.3† | 82.6 | 98.5 | Pass |
| Madrid | [Qwen 27B](../replay/submissions/exp1-gtfs_madrid_compact-cqs/qwen38-27b/mapping.csv) | 99.7† | 53.6† | 1.9/27.6† | 93.2 | 98.5 | Pass |
| Madrid | [Qwen 125B](../replay/submissions/exp1-gtfs_madrid_compact-cqs/qwen38-flash-next-125b/mapping.csv) | 100.0† | 54.6† | 0.6/26.6† | 96.8 | 100.0 | Pass |
| Madrid | [DeepSeek](../replay/submissions/exp1-gtfs_madrid_compact-cqs/deepseek-v41-flash/mapping.csv) | 100.0† | 56.3† | 0.3/26.9† | 95.9 | 100.0 | Pass |
| Madrid | [Apertus](../replay/submissions/exp1-gtfs_madrid_compact-cqs/apertus70b/mapping.csv) *recovered* | 35.9† | 8.1† | 0.0/49.8† | — | 0.0 | Fail |
| PPDS | [GLM](../replay/submissions/exp1-epo_ppds_curated-cqs/glm52/mapping.csv) | 100.0† | 61.7† | 0.0/20.3† | 99.2 | 97.4 | Pass |
| PPDS | [Qwen 27B](../replay/submissions/exp1-epo_ppds_curated-cqs/qwen38-27b/mapping.csv) | 100.0† | 58.8† | 0.0/30.3† | — | 100.0 | Fail |
| PPDS | [Qwen 125B](../replay/submissions/exp1-epo_ppds_curated-cqs/qwen38-flash-next-125b/mapping.csv) | 100.0† | 61.3† | 0.0/23.2† | 100.0 | 97.4 | Pass |
| PPDS | [DeepSeek](../replay/submissions/exp1-epo_ppds_curated-cqs/deepseek-v41-flash/mapping.csv) | 100.0† | 60.7† | 0.0/16.0† | — | 97.4 | Fail |
| PPDS | [Apertus](../replay/submissions/exp1-epo_ppds_curated-cqs/apertus70b/mapping.csv) | 71.2† | 17.2† | 1.6/64.8† | — | 26.3† | Fail |

### Graph quality

| Dataset | System | SV2 | CS2 I/U | CN1 | CN2 | CN3 | CN5 | CM2 | CM3 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | GLM | Pass | 3.3/31.5† | 100.0† | 100.0 | 100.0 | 100.0 | 97.6 | 98.3 |
| Madrid | Qwen 27B | Pass | 3.2/34.7† | 100.0† | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| Madrid | Qwen 125B | Pass | 2.0/33.1† | 100.0† | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| Madrid | DeepSeek | Pass | 1.8/33.2† | 100.0† | 100.0 | 100.0 | 100.0 | 98.5 | 98.3 |
| PPDS | GLM | Pass | 0.0/13.5† | 100.0† | 95.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| PPDS | Qwen 125B | Pass | 0.0/18.9† | 100.0† | 95.0 | 100.0 | 100.0† | 100.0 | 100.0 |

### Semantic accuracy

| Dataset | System | SA2 full | SA2 aligned | SA2 hier. | SA3 | SA4 | SA4 hier. |
|---|---|---:|---:|---:|---:|---:|---:|
| Madrid | GLM | 80.7† | 75.9† | 80.9† | 0.0† | 81.5† | 81.6† |
| Madrid | Qwen 27B | 65.6† | 55.5† | 65.8† | 0.0† | 68.6† | 68.8† |
| Madrid | Qwen 125B | 75.6† | 71.6† | 75.8† | 0.0† | 79.9† | 80.0† |
| Madrid | DeepSeek | 77.6† | 74.9† | 77.6† | 0.0† | 80.6† | 80.6† |
| PPDS | GLM | 77.6 | 85.4† | 77.6 | 77.6† | 70.2 | 70.2 |
| PPDS | Qwen 125B | 76.0† | 85.4† | 76.0† | 76.0† | 66.7† | 66.7† |

SA2 uses micro-F1. All columns use full scope except SA2 aligned. Hier. denotes hierarchy-aware scoring. Madrid SA3 zeroes reflect the [observed inconsistency rule](../src/kgc_eval/benchmark_semantic.py). The evaluator assigns zero when it observes inconsistency after a consistent baseline.

### Question answering

| Dataset | System | PQ1 | PQ2 | PQ3 | PQ4 P | PQ4 R | PQ4 F1 | Tuples | PQ5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | GLM | 88.2 | 87.7 | 88.0 | 99.9 | 96.5 | 98.2 | 1139 / 1140 / 1180 | 13/17 |
| Madrid | Qwen 27B | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 1180 / 1180 / 1180 | 17/17 |
| Madrid | Qwen 125B | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 1180 / 1180 / 1180 | 17/17 |
| Madrid | DeepSeek | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |
| PPDS | GLM | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 228 / 228 / 228 | 10/10 |
| PPDS | Qwen 125B | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 228 / 228 / 228 | 10/10 |

## Experiment 2

**Ontology swap.** Transmodel replaces GTFS on the same Madrid records and 17 questions. There is no compatible Transmodel reference. Compare with Madrid in Experiment 1. 4 of 5 mappings materialized.

### Mapping checks

| Dataset | System | SV1 | SA1 | CS1 I/U | CN4 | CM1 | M1 |
|---|---|---:|---:|---:|---:|---:|---:|
| Madrid | [GLM](../replay/submissions/exp2-gtfs_madrid_compact-transmodel-cqs/glm52/mapping.csv) | 93.5† | N/A | 6.1/57.0† | 93.3 | 100.0 | Pass |
| Madrid | [Qwen 27B](../replay/submissions/exp2-gtfs_madrid_compact-transmodel-cqs/qwen38-27b/mapping.csv) *assisted* | 96.7† | N/A | 2.9/52.9† | 92.8 | 100.0 | Pass |
| Madrid | [Qwen 125B](../replay/submissions/exp2-gtfs_madrid_compact-transmodel-cqs/qwen38-flash-next-125b/mapping.csv) | 97.6† | N/A | 9.1/50.6† | 87.9 | 100.0 | Pass |
| Madrid | [DeepSeek](../replay/submissions/exp2-gtfs_madrid_compact-transmodel-cqs/deepseek-v41-flash/mapping.csv) | 98.4† | N/A | 5.4/43.4† | 88.8 | 100.0 | Pass |
| Madrid | [Apertus](../replay/submissions/exp2-gtfs_madrid_compact-transmodel-cqs/apertus70b/mapping.csv) | 71.6† | N/A | 11.9/47.5† | — | 14.9† | Fail |

### Graph quality

| Dataset | System | SV2 | CS2 I/U | CN1 | CN2 | CN3 | CN5 | CM2 | CM3 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | GLM | Fail | 7.1/71.9† | 100.0† | 98.3 | 99.8 | 100.0† | 98.3 | 99.5 |
| Madrid | Qwen 27B | Fail | 0.7/71.7† | 100.0† | 100.0 | 100.0 | 100.0 | 97.2 | 97.8 |
| Madrid | Qwen 125B | Pass | 8.5/64.4† | 100.0† | 100.0 | 99.9 | 100.0† | 98.4 | 99.5 |
| Madrid | DeepSeek | Pass | 8.3/65.7† | 100.0† | 96.7 | 100.0 | 100.0† | 96.7 | 97.8 |

### Question answering

| Dataset | System | PQ1 | PQ2 | PQ3 | PQ4 P | PQ4 R | PQ4 F1 | Tuples | PQ5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | GLM | 82.4 | 82.4 | 82.4 | 100.0 | 30.9 | 47.2 | 365 / 365 / 1180 | 14/17 |
| Madrid | Qwen 27B | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |
| Madrid | Qwen 125B | 82.6 | 93.7 | 85.2 | 88.6 | 96.0 | 92.2 | 1133 / 1279 / 1180 | 12/17 |
| Madrid | DeepSeek | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |

## Experiment 3

**Context enrichment.** These are **absolute enriched scores**. For paired changes against strict baselines see [Table 2, panel (c)](REVIEWER_GUIDE.md#read-the-columns). The recovered Madrid Apertus baseline is excluded from paired changes. 4 of 7 mappings materialized.

### Mapping checks

| Dataset | System | SV1 | SA1 | CS1 I/U | CN4 | CM1 | M1 |
|---|---|---:|---:|---:|---:|---:|---:|
| Madrid | [GLM](../replay/submissions/exp3-gtfs_madrid_compact-context/glm52/mapping.csv) | 100.0† | 56.0† | 0.3/26.9† | — | 100.0 | Fail |
| Madrid | [Qwen 27B](../replay/submissions/exp3-gtfs_madrid_compact-context/qwen38-27b/mapping.csv) | 100.0† | 55.1† | 0.3/26.7† | 92.8 | 98.5 | Pass |
| Madrid | [Qwen 125B](../replay/submissions/exp3-gtfs_madrid_compact-context/qwen38-flash-next-125b/mapping.csv) | 96.0† | 58.5† | 0.4/26.4† | 92.8 | 94.0 | Pass |
| Madrid | [DeepSeek](../replay/submissions/exp3-gtfs_madrid_compact-context/deepseek-v41-flash/mapping.csv) | 100.0† | 56.6† | 0.3/27.0† | 83.4 | 100.0 | Pass |
| Madrid | [Apertus](../replay/submissions/exp3-gtfs_madrid_compact-context/apertus70b/mapping.csv) | 71.9† | 33.5† | 5.2/76.7† | — | 25.4† | Fail |
| PPDS | [GLM](../replay/submissions/exp3-epo_ppds_curated-context/glm52/mapping.csv) | 98.7† | 63.8† | 0.0/20.1† | — | 97.4 | Fail |
| PPDS | [DeepSeek](../replay/submissions/exp3-epo_ppds_curated-context/deepseek-v41-flash/mapping.csv) | 100.0† | 67.3† | 0.0/16.5† | 99.3 | 97.4 | Pass |

### Graph quality

| Dataset | System | SV2 | CS2 I/U | CN1 | CN2 | CN3 | CN5 | CM2 | CM3 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | Qwen 27B | Pass | 1.8/33.2† | 100.0† | 100.0 | 100.0 | 100.0 | 98.5 | 98.3 |
| Madrid | Qwen 125B | Pass | 1.8/33.2† | 100.0† | 100.0 | 100.0 | 100.0 | 98.5 | 98.3 |
| Madrid | DeepSeek | Pass | 1.8/33.2† | 100.0† | 100.0 | 100.0 | 100.0 | 98.5 | 98.3 |
| PPDS | DeepSeek | Pass | 0.0/15.7† | 100.0† | — | — | 100.0 | 100.0† | — |

### Question answering

| Dataset | System | PQ1 | PQ2 | PQ3 | PQ4 P | PQ4 R | PQ4 F1 | Tuples | PQ5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Madrid | Qwen 27B | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |
| Madrid | Qwen 125B | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |
| Madrid | DeepSeek | 94.1 | 93.6 | 93.9 | 99.9 | 96.9 | 98.4 | 1143 / 1144 / 1180 | 14/17 |
| PPDS | DeepSeek | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 228 / 228 / 228 | 10/10 |

## Column guide

See [definitions and coverage](METRICS.md) for all 22 metric IDs. The separate BLINKG comparison and paired changes are in the [paper tables](REVIEWER_GUIDE.md#reconstruct-table-2).

| Columns | Archived evidence and interpretation |
|---|---|
| SV1, SA1, CM1 | E1 mapping checks (`micro`), exact mapping F1 (`raw_micro`) and required source-field coverage (`micro`). |
| CS1 I/U, CS2 I/U | Incompatible and unknown shares of applicable checks. E1 uses `criteria` and E2 uses `assertion_diagnostics`. Lower incompatible shares are preferable. Unknowns indicate limited evidence. |
| M1, SV2 | Materialization status and E2 strict RDF validation (`default`). A graph can materialize and fail validation. |
| CN1–CN5 | E2 schema conciseness (`micro`), identity duplication freedom and collision freedom (`default`), E1 duplicate generation freedom (CN4, `default`), and E2 property-value conciseness (`equivalent_micro`). |
| CM2, CM3 | E2 information recovery (`anchored_micro`) and population coverage (`default`). A limited evidence subset never replaces a blocked default. |
| SA2, SA3, SA4 | E2 assertion F1, restricted entailment F1 and mean neighborhood F1. Full scope includes unmatched evidence. Aligned scope restricts the comparison to aligned evidence. |
| PQ1–PQ3 | E3 macro precision, recall and F1 over questions. PQ3 averages question-level F1 scores. |
| PQ4 | Pooled tuple precision, recall and F1. Counts give matched, returned and expected tuples in that order. |
| PQ5 | Exact answer sets over eligible questions. All PQ columns use the full-task `default` variant. |

The archive has full-scope SA2–SA4 entries only for the six baseline graphs. Other experiments have no archived scores for these variants.
The OWL variant of SA3 is blocked. Neither dataset supports PQ6. CS2 assertion checks describe local evidence and cannot establish logical consistency.

## Export all variants

From the repository root, use Python 3.12. No model calls, Java tools or third-party packages are needed.

```sh
python docs/examples/expanded_results.py --check
python docs/examples/expanded_results.py --csv out/all-metrics.csv
```

The first command compares this page with the archive using the [table generator](examples/expanded_results.py). The second writes a fresh CSV with one row per archived metric entry, including unavailable results.
Filter by `task_id`, `system_id`, `stage`, `metric_id` and `variant`. The `value_json` column preserves fractions on their original scale, structured values and nulls.
A missing variant has no row. The [archive](../replay/expected.json) records the original evaluation, so a newer replay may produce additional diagnostics.
