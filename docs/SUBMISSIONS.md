# From a dataset to a scored answer

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data from the historical CRTM feed `20170629`. [Source and terms](../datasets/gtfs_compact/README.md)

After [installation](../README.md#install), work from the checkout root. A **task** fixes the inputs a system sees. A **submission** binds one system's mapping and vocabulary declaration to that task. A **run** scores the submission. You can compare several systems on the same task.

## Try it without a model

```sh
kgc-bench scenarios
kgc-bench prompt gtfs_madrid_compact --ontology-set gtfs --context 01_publisher.md --out out/trial
python docs/examples/route_count.py out/trial/task out/answer.json --json
kgc-bench submit out/trial --input out/answer.json --system-id demo --evaluate --cq-id Q06
```

Open `out/trial/prompt.txt` to see the user message. The third command simulates a response with three mapping rows. The last command builds `out/trial/submissions/demo/`, runs the evaluator and writes `out/trial/runs/demo/report.json`. In `out/trial/runs/demo/processing/M2/cqs/Q06/06_comparison.json` look for `exact_match` and **13 routes**. This checks one answer. A full benchmark score requires all eligible questions. [Follow the mapping and query](#count-routes-for-agency-crtm) for an explanation.

## Choose a scenario

Run `kgc-bench scenarios` for a machine-readable list of registered choices, filenames, missing local context and fixed paper tasks. Use one dataset ID and **one** vocabulary option for a new condition.

| Dataset ID | Eligible questions | Vocabulary option at prompt time | Who chooses the vocabulary? | Mapping reference |
|---|---:|---|---|---|
| `gtfs_madrid_compact` | 17 | `--ontology-set gtfs` | Benchmark, 2 files | Provisional |
| `gtfs_madrid_compact` | 17 | `--ontology-set transmodel` | Benchmark, 5 files | None |
| `epo_ppds_curated` | 10 | `--ontology-set epo` | Benchmark, 14 files | Provisional |
| `gtfs_madrid_compact` | 17 | `--arbitrary` | System, supplies files at submission | None |
| `epo_ppds_curated` | 10 | `--arbitrary` | System, supplies files at submission | None |
| Either dataset | 17 or 10 | `--ontology my.ttl` | Experimenter, supplies files before generation | None |

A supplied target constrains generation even when there is no compatible reference. [Semantic accuracy](METRICS.md) depends on a reference. Source-based answer checks can still run without one. A new dataset needs its own registration, source evidence and question contract. This command works with the two registered datasets.

### Repeat a paper condition

Use an exact task ID in place of the dataset and all selection flags. This verifies the task and prompt against their [recorded hashes](PROMPTS.md) before publishing the local files. All five show the question text.

```sh
kgc-bench prompt exp1-gtfs_madrid_compact-cqs --out out/paper
```

| Condition | Task ID |
|---|---|
| Madrid with GTFS | `exp1-gtfs_madrid_compact-cqs` |
| Procurement with ePO | `exp1-epo_ppds_curated-cqs` |
| Madrid with Transmodel | `exp2-gtfs_madrid_compact-transmodel-cqs` |
| Madrid with GTFS and all context | `exp3-gtfs_madrid_compact-context` |
| Procurement with ePO and all context | `exp3-epo_ppds_curated-context` |

Only enriched Madrid requires the [local Linked GTFS reconstruction](REPRODUCTION.md#linked-gtfs-context). For the existing 22 predictions, use [replay](REPRODUCTION.md). Generating a new answer to the same prompt is a new run.

### Vary the inputs

By default a new condition includes the source data, format instructions, selected targets and natural-language questions. It includes no supplementary context. Repeat `--context` to combine groups or exact filenames. `--context all` requests every available group for this choice and fails if a required file is missing.

| Group | Files | Availability |
|---|---|---|
| `metadata` | `01_publisher.md`, `02_source_documentation.md` | Both datasets |
| `publications` | `03_applied_publication.md` | Both datasets |
| `ontology_documentation` | `04_ontology_documentation.md` | GTFS after local reconstruction |
| `ontology_documentation` | `04_ontology_documentation.md`, `05_business_overview.md`, `06_core_glossary.md` | ePO |

For example, compare the same PPDS task with and without the glossary. Use a fresh directory per condition. By default the task ID derives from the inputs.

```sh
kgc-bench prompt epo_ppds_curated --ontology-set epo --out out/base
kgc-bench prompt epo_ppds_curated --ontology-set epo --context 06_core_glossary.md --out out/glossary
```

For other experiments, use any of these patterns. Supply your own files for the last example.

```sh
kgc-bench prompt gtfs_madrid_compact --ontology-set transmodel --context metadata --context publications --no-cqs --out out/swap
kgc-bench prompt gtfs_madrid_compact --ontology-set gtfs --only-ontology ontology_complete.ttl --out out/subset
kgc-bench prompt gtfs_madrid_compact --arbitrary --out out/open
kgc-bench prompt epo_ppds_curated --ontology my.ttl --ontology imports.ttl --extra-context notes.md --out out/custom
```

- `--no-cqs` withholds the question file and instructions. The evaluator still has the full question set.
- Repeat `--only-ontology` to select files from a registered target. A reduced set loses the reference. Check that the selected files contain the terms and dependencies you need.
- Repeat `--ontology` for local Turtle targets and `--extra-context` for UTF-8 Markdown or text. Extra files appear as metadata. Check them for answers and private material. PQBench does not fetch imports.
- Use absolute IRIs in local Turtle files or declare the vocabulary's absolute base, for example `@base <https://example.org/transit> .` before using `<#Route>`. Without a base, the same term can change identity when the file moves between the prompt and evaluation directories.
- The [ontology renderer](PROMPTS.md) compacts target annotations in the message. The local evaluator keeps the selected source ontology files.

## Submit your own mapping

**Keep the workspace private.** Give the model only `prompt.txt` as a single user message, or give a file-based system `task/` with applicable notices. The `evaluator/` directory includes scoring evidence and may include references. Keep `experiment.json` locally with its file list and hashes. Review data terms before sending anything to a provider. [PPDS records](../PPDS_SOURCE_NOTICE.md) can link to public notices.

PQBench makes no inference requests. Check the context window with your model's tokenizer. The recorded prompt size is in bytes. Record the model revision, generation settings and any manual intervention separately. Save the assistant's message content as UTF-8 `out/real.json`. Use the nonempty array of eleven-string objects from the [template](prompts/template.txt). A single surrounding JSON code fence is accepted. An API response envelope, extra prose, duplicate keys or missing fields will fail. No mapping cells are repaired.

For the trial above, choose one of the following commands with your own input. Omit `--cq-id` to attempt every eligible question. Omit `--evaluate` to package and validate only.

```sh
kgc-bench submit out/trial --input out/real.json --system-id my-model --evaluate
kgc-bench submit out/trial --input out/mapping.csv --system-id my-mapper --evaluate
kgc-bench submit out/open --input out/open.json --system-id my-system --ontology vocabulary.ttl --evaluate
```

- A [mapping table](BLINKG_MAPPING_FORMAT.md) may be CSV, TSV or XLSX. Use exact source filenames and explicit joins.
- For a supplied target, the default declaration lists all selected ontologies. Repeat `--used BASENAME` to declare only those used. This declaration leaves the prompt unchanged.
- For `--arbitrary`, supply the local ontology files used by the system, including dependencies, with repeated `--ontology`. Use `.ttl`, `.rdf`, `.owl`, `.nt` or `.n3`. For either scenario, `--prefixes prefixes.json` accepts a JSON or YAML prefix registry.
- Use a new system ID for each prediction within one workspace. Include [Java tool arguments](REPRODUCTION.md#score-saved-mappings) with `--evaluate` for RIOT and reasoning. Inspect module statuses in the report. Valid packaging alone cannot establish that the mapping compiles.

To score a previously packaged demo, point the evaluator to the same local registration. Use a fresh run directory each time.

```sh
kgc-bench evaluate --root out/trial/evaluator --task out/trial/task --submission out/trial/submissions/demo --out out/trial/runs/recheck --run-id recheck --cq-id Q06
```

## Work with standalone tasks

Use the following lower-level workflow if you already have a `prepare` task or want to inspect the submission format. You can also automate the manifest step for a standalone task with `kgc-bench submit out/gtfs --input out/answer.json --system-id my-system --out out/packed` and run `evaluate` separately.

## Count routes for agency CRTM

If you already prepared `out/gtfs` in the README, reuse it. Otherwise run this once.

```sh
kgc-bench prepare gtfs_madrid_compact --scenario target --ontology-set gtfs --task-id exp1-gtfs_madrid_compact-cqs --out out/gtfs
```

Read Q06 in `out/gtfs/questions.json`. It asks for the number of distinct routes assigned to CRTM. The [example writer](examples/route_count.py) creates `mapping.csv` and `submission.json` in a fresh directory. It reads the task manifest and verifies its inputs. It does not read a reference mapping or an answer file.

```sh
python docs/examples/route_count.py out/gtfs out/demo
kgc-bench validate --task out/gtfs --submission out/demo
kgc-bench evaluate --task out/gtfs --submission out/demo --out out/demo-run --run-id route-count --cq-id Q06
```

Open `out/demo/mapping.csv`. The first row creates an agency from `agency.csv` and emits its ID. The second creates a route per `route_id` from `routes.csv` and emits its ID. The third reuses the route template, joins `routes.csv agency_id = agency.csv agency_id` and links each route to its agency. The class columns supply RDF types.

Follow the evidence under `out/demo-run/` in this order.

| File | Expected observation |
|---|---|
| `processing/M1/mapping.rml.ttl` | The compiler has translated the three rows into RML. |
| `processing/M1/graph.ttl` and `materialization.json` in the same folder | 41 triples. The agency contributes a type and an ID. Each of the 13 routes contributes a type, an ID and a link. |
| `processing/M2/cqs/Q06/03_generated_query.rq` | The query counts distinct routes linked to `https://example.org/agency/CRTM`. |
| `processing/M2/cqs/Q06/04_candidate_answers.json` | The graph returns the integer `13`. |
| `processing/M2/cqs/Q06/06_comparison.json` | `exact_match`, both counts equal 13, no missing or extra answers. |
| `evaluation/E3/score.json` and `report.json` | One scalar answer tuple matched. The number 13 is its value. |

Only one of 17 eligible questions was requested. In `report.json`, `E3/PQ4/pipeline_attempted` has F1 of 1.0 and `E3/PQ5/pipeline_attempted` has value 1.0. Both are `partial`. The full-task `default` scores are `blocked`. A missing Jena installation can independently block `E2/SV2`. See the [metric reference](METRICS.md) for what each status means.

### Write a manifest manually

1. **Prepare the task.** Keep a trusted copy for evaluation. Give the candidate only the exported task, with notices alongside it. The task includes source files, a format guide and the selected resources. Use `--no-cqs` to withhold question text in a new condition. The paper exposes question text.
2. **Create a separate submission.** For the same GTFS task run `python docs/examples/route_count.py out/gtfs out/mine`. Replace `out/mine/mapping.csv` with your [mapping table](BLINKG_MAPPING_FORMAT.md). Use exact filenames from `data/`, consistent subject templates and explicit joins. UTF-8 CSV, TSV and XLSX are supported.
3. **Edit `out/mine/submission.json`.** Set `system_id` to your system name, for example `my-system-v1`. Use letters and digits, with dots, underscores or hyphens after the first character. Set `mapping` to the relative filename. Keep the task ID and digest for this task. For another task, copy both `task_id` and `task_sha256` from its `prepare` output. The digest covers the canonical manifest, so hashing the formatted JSON file directly gives a different result.
4. **Declare vocabulary resources.** For a target task set `ontologies.source` to `benchmark`, use the task's `ontology_set` and list the ontology files you used in `ontologies.used`. Copy exact paths from `task.json` under `inputs.ontologies`. If needed, add `"prefixes": "prefixes.json"` at the top level and supply a JSON or YAML mapping such as `{"gtfs": "http://vocab.gtfs.org/terms#"}`. Use forward slashes and relative paths.
5. **Validate and evaluate.** These commands attempt all eligible CQs using strict materialization. For RIOT and reasoning, add the [Java tool arguments](REPRODUCTION.md#score-saved-mappings) to `evaluate`. Keep output separate from both inputs.

```sh
kgc-bench validate --task out/gtfs --submission out/mine
kgc-bench evaluate --task out/gtfs --submission out/mine --out out/my-run --run-id my-run
```

As a control, keeping the three mapping rows unchanged gives exact answers for Q04 and Q06 only. The full run then scores 2/17 on PQ5.

Validation checks the contract and task binding. A structurally valid mapping can still fail compilation. Read `modules.M1.reason` and its artifacts before interpreting missing downstream scores. Keep reports locally and check them for machine-specific paths before sharing.

### Other tasks

```sh
kgc-bench prepare epo_ppds_curated --scenario target --ontology-set epo --task-id exp1-epo_ppds_curated-cqs --out out/ppds
kgc-bench prepare gtfs_madrid_compact --scenario target --ontology-set transmodel --task-id exp2-gtfs_madrid_compact-transmodel-cqs --out out/tm
kgc-bench prepare gtfs_madrid_compact --scenario arbitrary --task-id own-vocabulary --out out/custom
```

Transmodel is a supplied target without a compatible reference mapping. For an arbitrary task the candidate supplies the vocabulary. Replace the entire `ontologies` object with e.g. `{"source": "candidate", "files": ["ontologies/example.ttl"]}` and include those files in the submission. For local scoring use `.ttl`, `.rdf`, `.owl`, `.nt` or `.n3`. Include the required local dependencies. Use the [replay runner](REPRODUCTION.md) for the paper’s enriched registrations.

### Common problems

- If `kgc-bench` is missing, activate the environment and rerun the editable installation from the root.
- A digest mismatch can result from a different task ID, context, target set, changed file or line ending. Rebuild into a fresh directory and check the manifests. Keep the archived digests intact.
- If a relationship fails to compile, check the related class, target subject template, source filenames and join columns. For a wrong answer, inspect the materialized triples and generated query alongside the per-question comparison.
- A rerun needs new output paths. The example writer deliberately refuses to overwrite a submission.
