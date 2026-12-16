# Reviewing PQBench

Companion to *Beyond Gold Standards: The Case for Benchmarking Pragmatic Quality in Knowledge Graph Construction*.

## Paper references

| Paper location | Supplement |
|---|---|
| Sections 3.1–3.4, Figures 2–4 | [Task boundary, M1, annotations and M2](METHODS.md) and [runnable example](SUBMISSIONS.md) |
| Section 3.5, Table 1 | [Mathematical definitions](METRICS.md#mathematical-definitions) and [implementation coverage](METRICS.md#implementation-coverage) |
| Section 3.6 | [Dataset schemas](RESOURCE.md), [DCAT metadata](catalog.ttl), [registrations, questions and reference answers](#locate-the-evidence) |
| Section 4 | [Original instructions and prompt reconstruction](PROMPTS.md) |
| Sections 4.1–4.3, Table 2 | [Calculation by column](#read-the-columns), [token changes](PROMPTS.md#input-token-counts) and [evaluation commands](REPRODUCTION.md#score-saved-mappings) |
| Section 5.2 | [Scope of the evidence](#scope-of-reproduction) |

## Expanded results

Compare [baseline scores](RESULTS.md#experiment-1), [Transmodel](RESULTS.md#experiment-2) and [absolute enriched scores](RESULTS.md#experiment-3). The [CSV export](RESULTS.md#export-all-variants) includes all 1,509 archived metric entries, including partial and unavailable results.

## Reconstruct Table 2

Run this from the checkout root with Python 3.12. On Windows, `py -3.12` also works in place of `python`. No packages, Java tools, model access or extra context files are needed for this step.

```sh
python docs/examples/paper_table.py --out out/table2.csv
```

Open the CSV as text to preserve fractions such as `13/17`. Expect 22 rows plus the header. Omit `--out` to print the table. The [script](examples/paper_table.py) reads [archived metrics](../replay/expected.json) and [BLINKG counts](blinkg_counts.csv). It checks the mapping and reference hashes for the BLINKG measurements. This checks the arithmetic and column choices. To independently recompute evaluator results, follow [tests and replay](REPRODUCTION.md), then run

```sh
python docs/examples/paper_table.py --reports out/replay --out out/table2-replayed.csv
```

The second command requires the replay runner’s `comparison.json` and all 22 `report.json` files, including the eight failed materializations. It checks task and submission identifiers and fingerprints. BL uses the same archived counts in both commands. Compare both CSV files and inspect `comparison.json` for changes hidden by rounding, omitted variants or status changes. Keep each CSV under a new filename.

To see how a single answer is generated and scored, follow the [three-row mapping example](SUBMISSIONS.md). See the [metric reference](METRICS.md) for all Table 1 dimensions.

## Locate the evidence

| Paper section | Inputs and evaluation evidence |
|---|---|
| Benchmark design | [Task and submission contracts](../src/kgc_eval/benchmark_contracts.py), [candidate mapping format](BLINKG_MAPPING_FORMAT.md), [evaluation stages](METRICS.md#read-a-report) |
| Madrid Metro | [GTFS registration](../benchmark_datasets/gtfs_madrid_compact.yaml), [sampling](../datasets/gtfs_compact/sampling_report.json), [CQ annotations](../datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml), [source answers](../datasets/gtfs_compact/source_gold/) |
| Spanish procurement | [PPDS registration](../benchmark_datasets/epo_ppds_curated.yaml), [projection and provenance](../PPDS_SOURCE_NOTICE.md), [CQ annotations](../datasets/ppds_curated_v2/annotations.yaml), [source answers](../datasets/ppds_curated_v2/source_gold/) |
| Experimental conditions | [Task manifests](../replay/tasks/), [enriched registrations](../replay/context/), [selected submissions](../replay/submissions/), [task IDs and run commands](REPRODUCTION.md#check-archived-inputs) |

[Powered by CRTM](https://www.crtm.es/) · Madrid uses processed historical data from CRTM, feed `20170629`. The sample contains 1,027 records in ten tables and 17 eligible CQs. Q15 is excluded. For GTFS, [72 comparison rows](../datasets/gtfs_compact/MappingTable/gold.csv) support mapping agreement. The [executable reference](../datasets/gtfs_compact/reference_mapping.csv) supports graph evaluation. Transmodel uses the same records and questions with five target modules and no compatible reference mapping.

Origen de los datos: Ministerio de Hacienda. PPDS projects ten notices into 208 records in nine tables. It has [47 reference rows](../datasets/ppds_curated_v2/reference/reference_mapping.csv), ten CQs and 14 target files including ePO 5.2.0, dependencies and extensions. Record details remain linkable to public notices.

## Read the columns

Each result is identified by `task_id` and `system_id`. For a replay open `out/replay/<task_id>/<system_id>/report.json`. For the archive select the corresponding record in `replay/expected.json`. Look up metrics by all three parts of the key below.

| Column | Metric or source | Calculation |
|---|---|---|
| BL | Separate upstream comparison | Micro-F1 from TP, FP and FN as described below |
| SV1 | `E1/SV1/micro` | Fraction of applicable checks passed |
| SA1 | `E1/SA1/raw_micro` | Exact mapping cell micro-F1 after row alignment |
| CS1 I/U | `E1/CS1/criteria` | Divide `value.totals.incompatible` and `value.totals.unknown` separately by `value.totals.applicable`. This pools checks across criteria. |
| CN4 | `E1/CN4/default` | Distinct triples per generation event |
| M1 | `m1_status` or `modules.M1.status` | Strict materialization, `computed` passes and `error` fails |
| SV2 | `E2/SV2/default` | 1 passes, 0 fails |
| SA2 | `E2/SA2/evidence_full_raw_micro` | Exact assertion micro-F1 including unmatched evidence |
| CM2 | `E2/CM2/anchored_micro` | Source information recovered under the supported identity and path rules |
| PQ4 | `E3/PQ4/default` | `value.f1` from pooled answer tuples |
| PQ5 | `E3/PQ5/default` | Multiply the fraction by 17 for Madrid or 10 for PPDS and recover the integer count |

Panels (a) and (b) use percentages rounded to one decimal except for verdicts and PQ5. `--` means unavailable, `n/a` inapplicable and `.` omitted by design. The CSV's `partial_metrics` lists numeric columns with limited evidence for that row. Check the baseline row too when interpreting a change. The paper explicitly marks the partial enriched DeepSeek PPDS CM2 result.

### Panel (a) · Mapping comparison

Five systems per dataset give ten predictions. Nine were extracted strictly. For the diagnostic Apertus GTFS row, an extra JSON delimiter was removed during extraction. All mappings then went through strict M1 without mapping repair. Six materialized. For example, on PPDS DeepSeek scores 67.6% BL and fails M1, while GLM scores 65.0% BL and answers 10/10 CQs exactly. Both have 100% SV1 on the evaluated checks.

BL is a separate measurement using [upstream BLINKG](https://github.com/citiususc/blinkg/tree/3ba9b5c3f1d01337cf975ee1b9efd988385125ff), threshold 0.8 and [all-mpnet-base-v2](https://huggingface.co/sentence-transformers/all-mpnet-base-v2/tree/e8c3b32edf5434bc2275fc9bab85f82640a19130). The [normalization code](../src/kgc_eval/evaluation/blinkg.py) projects both mappings to the same ten columns, excluding Object Term Type. Candidate prefixes come from its selected ontologies and declarations. The reference uses the full target vocabulary. Upstream alignment can reuse reference rows. SA1 uses one-to-one alignment.

The CSV preserves aggregate counts from those ten comparisons. Micro-F1 is `2 TP / (2 TP + FP + FN)`. For GTFS GLM this gives `488 / (488 + 157 + 199) = 57.8%`. The original PPDS reference digest used Windows CRLF endings. The script restores those endings in memory for that digest only. Recomputing the underlying embedding matches requires the separate upstream environment. Neither the replay runner nor the table script runs that model.

### Panel (b) · Alternative ontology

Qwen 27B used an assisted second submission with manual JSON array selection. Four models per target materialized. Add the absolute PQ5 numerators for these four models to obtain **61/68 for GTFS and 54/68 for Transmodel**. Counting all five attempted configurations gives 61/85 and 54/85 opportunities to demonstrate exact answers. The fifth configuration has no measured PQ score.

GLM and DeepSeek both answer 14/17 CQs exactly under Transmodel. In `E3/PQ4/default` GLM matches 365 tuples from 365 returned and 1,180 expected, giving `2 × 365 / (365 + 1180) = 47.2%`. DeepSeek matches 1,143 from 1,144 returned and 1,180 expected, giving 98.4%. Inspect per-question missing tuples to see where the gap arises.

### Panel (c) · Joint context enrichment

The treatment adds publisher and data documentation, publication summaries, ontology documentation and instructions together. It cannot isolate any one component's effect. Five GTFS models and two PPDS models had sufficient context capacity under the chosen budgets. The saved enriched DeepSeek PPDS mapping is from a successful retry.

Pair rows by dataset and system with **strictly extracted** panel (a) baselines. Subtract unrounded baseline fractions from enriched fractions and multiply by 100. Round the result to two decimal places. PQ5 changes are differences in exact counts. M1 shows the transition and SV2 shows the enriched outcome. `->x` means a newly available absolute result, `->--` a lost result. Apertus GTFS has no strict baseline, so its enriched scores are absolute. BL and SA2 are omitted from this panel, including when a new replay supplies extra SA2 diagnostics.

All six paired SA1 scores improve, by 2.50 percentage points on average. Across the seven configurations, M1 successes fall from five to four. Both Qwen GTFS rows lose three exact answers. These summaries use different denominators.

## Scope of reproduction

The archived tasks expose question text and withhold annotations and source answers from candidates. The study selected one response per configuration, with temperature 0, top-p 1 and a requested reasoning budget of 16,384 tokens except for Apertus, where reasoning was disabled. These are configured budgets. Provider enforcement can vary.

| Paper label | System ID | Deployment | Completion budget in tokens |
|---|---|---|---:|
| GLM | `glm52` | GLM-5.2 FP8 | 65,536 |
| Qwen 27B | `qwen38-27b` | Qwen3.8-27B FP8 | 49,152 |
| Qwen 125B | `qwen38-flash-next-125b` | Qwen3.8-Flash-Next-125B NVFP4 | 49,152 |
| DeepSeek | `deepseek-v41-flash` | DeepSeek-V4.1-Flash | 65,536 |
| Apertus | `apertus70b` | Apertus-v1.5-70B | 49,152 |

The [offline prompt renderer](PROMPTS.md) reconstructs the five user messages. Replay starts with the selected mapping tables. Live generation, provider logs and raw responses are outside this release. The [recorded input counts](prompts/input_tokens.csv) allow verification of the percentage changes. The mappings alone cannot reproduce provider tokenization or the original extraction decisions. The authors used predictions during evaluator development to identify limitations in provenance matching and query generation. The two curated datasets and provisional references support inspection of the evaluation procedure. They do not establish performance on unseen datasets. For a new evaluation, give systems only the prepared task and keep the evaluator checkout separate.
