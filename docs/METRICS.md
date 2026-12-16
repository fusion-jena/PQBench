# Metric reference for Table 1

## Mathematical definitions

Tarek Al Mustafa and Birgitta König-Ries developed the metric framework in [*Benchmarking Automated Knowledge Graph Construction from Semi-Structured Data* (2026, arXiv:2609.26985)](https://arxiv.org/abs/2609.26985). The preprint gives the rationale and mathematical definitions for all 22 proposed metrics across six quality dimensions. Use its Table 1 to look up a metric by ID. Its stages B1, B2 and B3 correspond to E1 (mapping), E2 (graph) and E3 (answers) here.

For a result from PQBench 0.1.0, check the [implementation coverage](#implementation-coverage) and the variant definitions below. For example, the preprint defines hierarchy-aware answer scoring (PQ6). Neither released dataset has eligible hierarchy-annotated questions, so a missing PQ6 value conveys no evidence about a system's performance.

## What the task supports

Use this page with the [Table 2 extraction rules](REVIEWER_GUIDE.md#read-the-columns). A task specifies what the candidate sees. A separate evaluator registration specifies the available references and source evidence. A supplied ontology alone does not imply a reference mapping. GTFS and ePO have provisional references. Transmodel lacks one, so the semantic accuracy family is inapplicable there. The evaluator can still check answers against source data.

## Read a report

Start at `report.json`. Inspect `modules` for execution status and `metrics` for individual results. Select by **stage, metric_id and variant together**. Read `status`, `reason` and `artifacts` alongside `value`. Artifact paths are relative to the run directory. For example, a blocked `E2/CM2/default` can coexist with a numeric `E2/CM2/anchored_micro`.

| Stage | Question | Where to look |
|---|---|---|
| E1 | What can we establish about the mapping? | `evaluation/E1/` |
| M1 | Can the mapping be compiled to RML and materialized as RDF? | `processing/M1/` |
| E2 | What evidence does the graph preserve? | `evaluation/E2/` |
| M2 | Can the evaluator translate a source-level question into a query over this graph and execute it? | `processing/M2/cqs/` |
| E3 | How closely do the answers match the independent source answers? | `evaluation/E3/score.json` |

M1 and M2 are processing steps. Strict M1 leaves automatic repair off. An M1 failure can leave useful E1 results while blocking the graph and question stages. A successful M1 can still produce RDF that fails strict validation.

| Status | Interpretation |
|---|---|
| `computed` | A result exists under the stated policy. |
| `partial` | Limited evidence, criterion coverage or evaluation scope. Check which denominator and assumptions apply. |
| `not_applicable` | The condition does not support this comparison. |
| `blocked` | A prerequisite is absent or a prior step failed. |
| `unsupported` / `not_implemented` | The evaluator cannot process this case or lacks the requested method. |
| `undefined` | No defined score, for example an empty denominator. |
| `error` | Execution failed. Check the recorded reason. |

Keep missing values distinct from measured zeroes. For matching scores, precision divides matched items by predicted items, recall divides by expected items and F1 is their harmonic mean. Micro scores pool evidence before calculating the score. Macro scores average the specified units. Ratios in JSON are on a 0–1 scale.

## Implementation coverage

See the [expanded tables](RESULTS.md) for scores by system and experiment. The counts below summarize how often each selected variant produced a result.

Table 1 describes the proposed measures and the reference evidence they need. The table below reports what the paper artifact actually produced. Each line counts statuses for one named variant in the [22 archived evaluations](../replay/expected.json). A grouped row gives the counts **for each** listed metric. “Other” includes missing keys, blocked or undefined results, inapplicable cases and unavailable implementations. These counts describe the archived runs, so a replay with additional diagnostics can produce different counts.

| Stage | Metric | Variant | Computed | Partial | Other |
|---|---|---|---:|---:|---:|
| E1 | SV1 | `micro` | 0 | 22 | 0 |
| E2 | SV2 | `default` | 14 | 0 | 8 |
| E1 | SA1 | `raw_micro` | 0 | 17 | 5 |
| E2 | SA2 | `evidence_full_raw_micro` | 1 | 5 | 16 |
| E2 | SA3 | `evidence_full_restricted` | 0 | 6 | 16 |
| E2 | SA3 | `evidence_full_owl` | 0 | 0 | 22 |
| E2 | SA4 | `evidence_full_raw` | 1 | 5 | 16 |
| E1 | CS1 | `criteria` | 0 | 22 | 0 |
| E2 | CS2 | `reasoning` | 0 | 11 | 11 |
| E1 | CN1 | `micro` | 0 | 22 | 0 |
| E2 | CN1 | `micro` | 0 | 14 | 8 |
| E1 | CN2, CN3 | `default` | 13 | 0 | 9 |
| E2 | CN2, CN3 | `default` | 13 | 0 | 9 |
| E1 | CN4 | `default` | 14 | 0 | 8 |
| E1 | CN5 | `equivalent_micro` | 10 | 4 | 8 |
| E2 | CN5 | `equivalent_micro` | 10 | 4 | 8 |
| E1 | CM1 | `micro` | 19 | 3 | 0 |
| E2 | CM2 | `anchored_micro` | 13 | 1 | 8 |
| E2 | CM3 | `default` | 13 | 0 | 9 |
| E3 | PQ1, PQ2, PQ3, PQ4, PQ5 | `default` | 14 | 0 | 8 |
| E3 | PQ6 | `default` | 0 | 0 | 22 |

Only six baseline graphs have archived full-scope SA2–SA4 entries. The separate OWL variant of SA3 was blocked in those six cases. The restricted variant returned partial results. The 14 materialized runs support per-question evidence and full-scope PQ1–PQ5. PQ6 has no eligible hierarchy-annotated question. General CQ difficulty stratification is unimplemented. Use the [Table 2 column guide](REVIEWER_GUIDE.md#read-the-columns) to distinguish reported scores from diagnostics.

## Syntactic validity and consistency

| Metric | Definition and limits |
|---|---|
| SV1 · E1 | Passed applicable checks divided by applicable checks. Checks include source references, class and property terms, templates and literal declarations. `micro` pools checks and `macro` averages criterion scores. Similarity variants allow selected lexical matches. Passing independent checks cannot guarantee compilation. |
| SV2 · E2 | Strict RIOT validation of the RDF serialization. A completed check scores 1 only if there are no warnings, errors or fatal errors. A missing validator leaves the result unavailable. |
| CS1 · E1 | Class disjointness, domain, range, property kind, datatype and language checks use local ontology evidence. Each applicable check is compatible, incompatible or unknown. Divide each category count by all applicable checks. Missing evidence can increase the unknown share. |
| CS2 · E2 | Local assertion diagnostics and an optional ROBOT reasoner verdict on the graph with ontology evidence. Inspect `reasoning` separately from `assertion_diagnostics`. Timeouts, input rejection and incomplete reasoning coverage do not establish logical inconsistency. |

Implementation details are in [mapping validation](../src/kgc_eval/blinkg_adapter/mapping_validation.py), [quality checks](../src/kgc_eval/benchmark_quality.py) and [RIOT validation](../src/kgc_eval/riot_validation.py).

## Semantic accuracy

These measure agreement with an operational reference. Other valid graph designs may differ. The quality of entity alignment and reference coverage limits interpretation.

| Metric | Definition and limits |
|---|---|
| SA1 · E1 | Normalize predicted and reference mapping tables with their respective vocabularies. Align rows one-to-one, maximizing equal nonempty source references first and then nonempty exact cell matches on the shared ten-column projection. Excess rows pair with blanks. `raw_micro` pools exact cell matches, false positives and false negatives. The optional Object Term Type column is excluded. Similarity and hierarchy variants use different matching policies. |
| SA2 · E2 | Match explicit type and property assertions after entity alignment based on mapping provenance. The paper uses exact micro-F1 over the full evidence scope. Unmatched assertions remain in the denominator. `aligned_*` restricts the comparison to aligned evidence. Hierarchy variants allow ontology-based partial credit. |
| SA3 · E2 | Precision asks how many explicit predicted assertions follow from the reference plus ontology. Recall reverses the direction. Combine them as F1. The restricted policy uses named subclass, subproperty, equivalence, domain and range rules. The separate OWL variant requires sufficient consistency and reasoning evidence. |
| SA4 · E2 | Average one-hop neighborhood F1 over entities. Each neighborhood includes outgoing type statements and incoming and outgoing property assertions. In full scope, unmatched entities contribute zero. This gives each entity equal weight irrespective of its degree. |

See [exact mapping alignment](../src/kgc_eval/evaluation/exact.py), [similarity variants](../src/kgc_eval/evaluation/semantic.py), [graph score selection](../src/kgc_eval/benchmark_semantic.py), [entailment](../src/kgc_eval/evaluation/entailment.py) and [neighborhoods](../src/kgc_eval/evaluation/neighborhoods.py).

## Conciseness and completeness

Source identities come from dataset-specific keys and correspondence evidence. Several source rows can describe one entity. Unresolved correspondence can leave only an evidence-specific variant available.

| Metric | Definition and limits |
|---|---|
| CN1 · E1/E2 | Schema redundancy. Divide the number of equivalence classes of used terms by the number of distinct identifiers, grouped by term kind. Incomplete equivalence evidence limits this estimate. |
| CN2 · E1/E2 | Identifier duplication. Divide represented source identities by established (identifier, source identity) pairs. Several identifiers for one source identity lower the score. |
| CN3 · E1/E2 | Collision freedom. Divide identifiers associated with exactly one source identity by all identifiers with correspondence evidence. |
| CN4 · E1 | Distinct triples divided by triple-generation events before RDF deduplication. Reconstruct the events from the mapping trace. Counting the final graph alone loses duplicates. |
| CN5 · E1/E2 | Fraction of applicable subject–property pairs with no redundant values, excluding type assertions. Exact-term and source-aware value equivalence can differ. Multiple distinct values are allowed. |
| CM1 · E1 | Fraction of required source fields referenced by the mapping, according to the declared inventory. A field mention alone cannot establish that its values survive. |
| CM2 · E2 | Fraction of required source information units recoverable via supported evidence. An attribute value must be tied to the correct owner, and a relationship must connect the required endpoints. `anchored_micro` pools units. An unrelated occurrence of the same literal is insufficient. Unsupported paths can limit coverage. |
| CM3 · E2 | Source identities with established graph representation divided by the required source population. An unresolved identity is insufficient evidence to prove an entity is absent. |

See [term equivalence](../src/kgc_eval/evaluation/conciseness.py), [population](../src/kgc_eval/evaluation/population.py), [event traces](../src/kgc_eval/evaluation/assertion_trace.py), [value equivalence](../src/kgc_eval/evaluation/value_equivalence.py), [field coverage](../src/kgc_eval/evaluation/source_references.py) and [anchored completeness](../src/kgc_eval/evaluation/anchored_completeness.py).

## Pragmatic quality

[M2](METHODS.md#m2-query-planning-and-execution) uses the annotations to identify source requirements, follows mapping evidence to RDF terms and relationships, renders SPARQL, evaluates the graph via the configured SPARQL or indexed backend and normalizes results to comparable answer tuples. Compare sets within each CQ. Identical tuples on different questions count separately. A failed attempted query contributes no matches and retains its expected tuples. This measures the whole pipeline. A missing query can reflect a limitation in the query generator.

| E3 metric | Definition |
|---|---|
| Per question | Compare candidate and expected answer sets, retaining missing and extra tuples. Successful matching empty sets receive full credit. |
| PQ1, PQ2, PQ3 | Arithmetic means of per-question precision, recall and F1 respectively. Each question has equal weight. |
| PQ4 | Pool tuple matches and candidate and expected totals across questions. Micro-F1 is twice the matches divided by the sum of those totals when positive. A large result set can dominate. |
| PQ5 | Fraction of questions with exactly matching answer sets. Table 2 displays the exact count and eligible count for absolute results. |
| PQ6 | Proposed hierarchy-aware answer comparison for tasks with suitable answer hierarchies. Inapplicable to the released tasks. General hierarchy-aware scoring and difficulty stratification are outside this release. |

The `default` PQ1–PQ5 scores require complete attempt coverage. `pipeline_attempted` restricts the denominator to attempted questions. `rc1_conditional` is a separate order- and multiplicity-sensitive diagnostic. Use [the scoring policy](../src/kgc_eval/cq_pq_scoring.py) and [report integration](../src/kgc_eval/benchmark_pq.py) to trace these variants.
