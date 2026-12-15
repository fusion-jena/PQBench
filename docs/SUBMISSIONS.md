# From a mapping to a scored answer

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data from the historical CRTM feed `20170629`. [Source and terms](../datasets/gtfs_compact/README.md)

After [installation](../README.md#install), work from the checkout root. The example uses only the Python environment and local data. It evaluates a deliberately small mapping for one competency question (CQ).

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

## Submit your own mapping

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

Transmodel is a supplied target without a compatible reference mapping. For an arbitrary task the candidate supplies the vocabulary. Replace the entire `ontologies` object with e.g. `{"source": "candidate", "files": ["ontologies/example.ttl"]}` and include those files in the submission. Supported suffixes are `.ttl`, `.rdf`, `.owl`, `.nt`, `.n3` and `.jsonld`. Include the required local dependencies. Use the [replay runner](REPRODUCTION.md) for the paper’s enriched registrations.

### Common problems

- If `kgc-bench` is missing, activate the environment and rerun the editable installation from the root.
- A digest mismatch can result from a different task ID, context, target set, changed file or line ending. Rebuild into a fresh directory and check the manifests. Keep the archived digests intact.
- If a relationship fails to compile, check the related class, target subject template, source filenames and join columns. For a wrong answer, inspect the materialized triples and generated query alongside the per-question comparison.
- A rerun needs new output paths. The example writer deliberately refuses to overwrite a submission.
