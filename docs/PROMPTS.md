# Prompt template and generation protocol

[Read the original instructions and example](prompts/template.txt) · [Task and prompt hashes](prompts/fingerprints.json) · [Input token counts](prompts/input_tokens.csv) · [Model identifiers](REVIEWER_GUIDE.md#scope-of-reproduction)

Section 4 of the paper reports **22 selected mappings from five distinct user messages**. Systems in the same task received the same message. The client sent a single user message with no separate system message or prior dialogue. A provider could still apply its own chat template. The hashes identify the UTF-8 message before provider formatting.

For a new experiment, [choose a scenario](SUBMISSIONS.md#choose-a-scenario) and use `kgc-bench prompt` to save a message together with its matching evaluation setup. The commands below reproduce just the paper messages.

## Reconstruct a prompt

After [installation](../README.md#install), run one of these commands from the repository root. Omit `--out` to check the hash without saving the message. Each command verifies the task and the complete message against the hashes recorded at generation time. The renderer makes no model calls. Use a new filename for each output.

```sh
python docs/examples/render_prompt.py exp1-gtfs_madrid_compact-cqs --out out/prompts/gtfs.txt
python docs/examples/render_prompt.py exp1-epo_ppds_curated-cqs --out out/prompts/ppds.txt
python docs/examples/render_prompt.py exp2-gtfs_madrid_compact-transmodel-cqs --out out/prompts/transmodel.txt
python docs/examples/render_prompt.py exp3-epo_ppds_curated-context --out out/prompts/ppds-context.txt
```

For the fifth task, first [restore the Linked GTFS document locally](REPRODUCTION.md#linked-gtfs-context).

```sh
python docs/examples/render_prompt.py exp3-gtfs_madrid_compact-context --out out/prompts/gtfs-context.txt
```

The PPDS ontology takes longer to process. If verification fails, check Python 3.12, RDFLib 7.2.1, the [constraints](../constraints.txt) and unchanged resource bytes. The local output includes the actual data and third-party material. Keep it outside Git and follow the [source notices](../THIRD_PARTY_NOTICES.md).

| Experiment and target | Prompt version | Systems | Verified UTF-8 bytes |
|---|---|---:|---:|
| 1 · Madrid / GTFS | `target-json-pilot-v5-compact` | 5 | 136,982 |
| 1 · PPDS / ePO | `target-json-pilot-v5-compact` | 5 | 720,506 |
| 2 · Madrid / Transmodel | `target-json-pilot-v5-compact` | 5 | 274,652 |
| 3 · Madrid / GTFS | `target-json-pilot-v6-context` | 5 | 204,262 |
| 3 · PPDS / ePO | `target-json-pilot-v6-context` | 2 | 922,884 |

## What the model saw

The [template](prompts/template.txt) retains the original wording, construction checks, synthetic item/category join example and complete eleven-field JSON response contract. Double braces indicate resource slots in this documentation. The [renderer](examples/render_prompt.py) replaces them using the [task manifests](../replay/tasks/). The single braces inside IRI templates remain literal.

1. Task instructions ask the model to preserve information and choose the mapping. A short note explains how the ontology is presented.
2. The [mapping specification](BLINKG_MAPPING_FORMAT.md) precedes all source CSV files, then all target ontology files, in manifest order. The model sees source records, including values. It gets neither a reference mapping nor a reference graph.
3. Construction checks illustrate logical sources, parent groups, join direction, identifiers, datatypes and vocabulary use. The worked example uses fictional tables.
4. Only v6 includes the block from `ADDITIONAL_CONTEXT_INSTRUCTIONS` through `{{ONTOLOGY_DOCUMENTATION}}`. It treats documents as background. Madrid adds publisher metadata, source documentation, a publication summary and ontology documentation. PPDS adds those four categories plus a business overview and glossary. The [enriched registrations](../replay/context/) identify the files.
5. The CQ instructions and question text expose 17 Madrid or ten procurement requirements. Source annotations, answer files and other predictions are withheld.
6. The final instructions require one JSON array. This overrides the file-format guidance for the model response. The evaluator receives the converted mapping table.

Resource sections have `=== BEGIN KIND "path" ===` and matching end delimiters. Non-ontology files retain their UTF-8 contents and line endings. The [ontology renderer](../src/kgc_eval/prompt_ontology.py) applies the English-oriented annotation policy across the target set. It can remove redundant translations, historical notes, selected header metadata and duplicated comments. It protects predicates with logical uses, canonicalizes blank nodes and verifies the retained RDF after serialization. The two generated namespace labels in `tm-organisations.ttl` are fixed to their archived spellings for byte reproducibility. The evaluator uses the full registered ontologies.

## Generation and extraction

The requests used temperature 0, top-p 1 and zero frequency and presence penalties. The following limits are request settings. They do not measure actual reasoning or provider enforcement.

| System | Completion token limit | Reasoning request |
|---|---:|---|
| GLM-5.2 FP8 | 65,536 | 16,384 tokens, high effort |
| Qwen3.8-27B FP8 | 49,152 | 16,384 tokens, thinking enabled |
| Qwen3.8-Flash-Next-125B NVFP4 | 49,152 | 16,384 tokens, thinking enabled |
| DeepSeek-V4.1-Flash | 65,536 | 16,384 tokens, thinking enabled, effort 50 |
| Apertus-v1.5-70B | 49,152 | Thinking disabled |

Strict extraction trims outer whitespace and permits one enclosing JSON code fence. It requires a JSON array with exactly the eleven named fields in every row, each a string. Duplicate keys, missing or extra fields and non-string values fail validation. Rows are written in the template's column order and read back to check field equality.

Of the 22 selected mappings, 20 were strictly extracted. For Apertus on baseline GTFS, removal of an excess JSON delimiter enabled recovery. For Qwen 27B on Transmodel, the authors selected the array manually from the second response. The enriched DeepSeek PPDS mapping came from a successful retry. The [archive](../replay/expected.json) records extraction condition separately from materialization status. All evaluations used strict M1. Interventions in extraction provide no evidence that a system can reliably produce a conforming response without assistance.

## Input token counts

The [CSV](prompts/input_tokens.csv) records provider-reported prompt tokens for the selected responses. Pair each enriched task with Experiment 1 by dataset and system. Calculate `100 × (enriched / baseline − 1)` before rounding. This comparison includes Apertus because its input count is available even though its baseline output required recovery.

| Dataset | System | Baseline | Enriched | Change |
|---|---|---:|---:|---:|
| Madrid | GLM | 59,963 | 76,562 | +27.7% |
| Madrid | Qwen 27B | 73,017 | 90,157 | +23.5% |
| Madrid | Qwen 125B | 73,017 | 90,157 | +23.5% |
| Madrid | DeepSeek | 59,988 | 77,245 | +28.8% |
| Madrid | Apertus | 73,556 | 91,176 | +24.0% |
| PPDS | GLM | 194,053 | 245,466 | +26.5% |
| PPDS | DeepSeek | 203,674 | 255,832 | +25.6% |

Only GLM and DeepSeek had sufficient context capacity for the enriched PPDS condition under the selected deployments and budgets. Differences in tokenization make raw counts model-specific. These counts cover the selected requests and exclude the cost of unsuccessful attempts. The artifact supports verifying input text and rescoring saved mappings. It includes no live generation client, credentials or provider transcripts.

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data from the historical CRTM feed `20170629`. Origen de los datos: Ministerio de Hacienda. See [attribution and reuse](../DATA_LICENSE.md).
