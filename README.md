# PQBench

PQBench evaluates knowledge graph construction from semi-structured data. Given a mapping table, the evaluator checks the mapping, materializes RDF and tests which competency questions the graph can answer. The six dimensions are syntactic validity, semantic accuracy, consistency, conciseness, completeness and pragmatic quality. Metric applicability depends on the task and available reference material.

**Paper artifact for version 0.1.0.** This checkout contains the evaluator, benchmark resources, tests and 22 archived predictions. Reproduction runs offline after setup. Live model generation, credentials, raw responses and development history stay outside this release.

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data (*datos explotados*) from the Consorcio Regional de Transportes de Madrid (CRTM), historical feed `20170629`. Use the [current catalogue](https://datos.comunidad.madrid/dataset/red_de_metro_oferta_planificada_horarios_topologia) for updated data. [Madrid source and terms](datasets/gtfs_compact/README.md)

Origen de los datos: Ministerio de Hacienda. The [Spanish procurement sample](PPDS_SOURCE_NOTICE.md) retains references that can link records to public notices.

## Paper and supplementary material

PQBench accompanies *Beyond Gold Standards: The Case for Benchmarking Pragmatic Quality in Knowledge Graph Construction* by Tarek Al Mustafa and Birgitta König-Ries. The [paper guide](docs/REVIEWER_GUIDE.md) connects the experiments to the archived evidence.

- [Prompt template, experimental controls and input token counts](docs/PROMPTS.md)
- [Mapping compilation, source annotations and query execution](docs/METHODS.md)
- [Mathematical definitions](docs/METRICS.md#mathematical-definitions) and [implementation coverage for Table 1](docs/METRICS.md#implementation-coverage)
- [Table 2 calculations and reproduction instructions](docs/REVIEWER_GUIDE.md#reconstruct-table-2)
- [Expanded metric tables for all three experiments](docs/RESULTS.md) and [CSV export](docs/RESULTS.md#export-all-variants)

## Start here

| To check | Start with | Requirements |
|---|---|---|
| The paper’s three results panels | [Reviewer guide](docs/REVIEWER_GUIDE.md) and `python docs/examples/paper_table.py` | Python 3.12 standard library |
| A new experiment, from dataset to model response to score | [Scenario catalogue](docs/SUBMISSIONS.md#choose-a-scenario) and [offline demo](docs/SUBMISSIONS.md#try-it-without-a-model) | Python installation below |
| One answer from source records to RDF to SPARQL | [Worked example](docs/SUBMISSIONS.md#count-routes-for-agency-crtm) | Python installation below |
| Your own mapping | [Submission instructions](docs/SUBMISSIONS.md#submit-your-own-mapping) | Same installation, optional Java tools |
| Metric definitions, denominators and missing scores | [Metric reference](docs/METRICS.md) | No installation |
| Re-evaluation of the 22 saved predictions | [Tests and replay](docs/REPRODUCTION.md) | Java tools and one local context file for the full run |

## Install

Use a complete checkout of the revision accompanying the paper. PQBench uses the Python distribution name `kgc-eval-pipeline`, the import name `kgc_eval` and the command `kgc-bench`. Keep the directory structure and file bytes intact. Run commands from the repository root, where `pyproject.toml` lives. Use a short local path on Windows to leave room for nested evaluation outputs.

Create and activate a Python 3.12 virtual environment. In Windows PowerShell use

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

In a POSIX shell use

```sh
python3.12 -m venv .venv
. .venv/bin/activate
```

Then run these commands in the activated environment. The constraints pin the direct dependencies used for validation. The editable install makes the package available to worker processes.

```sh
python -m pip install -c constraints.txt -e ".[dev]"
python -m pip check
kgc-bench datasets --verify
```

## Generate a user prompt

```sh
kgc-bench scenarios
kgc-bench prompt gtfs_madrid_compact --ontology-set gtfs --context 01_publisher.md --out out/study
```

Open `out/study/prompt.txt` for the user message. Keep `out/study/evaluator/` private. The [submission guide](docs/SUBMISSIONS.md) shows how to select paper presets, vary context and vocabularies, and use `kgc-bench submit` to score a JSON answer or mapping table. No model account is required for the worked example.

## Try one archived prediction

```sh
kgc-bench prepare gtfs_madrid_compact --scenario target --ontology-set gtfs --task-id exp1-gtfs_madrid_compact-cqs --out out/gtfs
kgc-bench validate --task out/gtfs --submission replay/submissions/exp1-gtfs_madrid_compact-cqs/glm52
```

A `valid` result confirms the submission structure and task binding. Scoring happens separately. Keep `out/gtfs` for the [route-count example](docs/SUBMISSIONS.md#count-routes-for-agency-crtm) or [score this archived prediction](docs/REPRODUCTION.md#score-saved-mappings). Choose a fresh output directory for each new task or run.

## Choose a task

The [resource guide](docs/RESOURCE.md) shows how the tables join and how a task connects to a scored submission. The [DCAT catalog](docs/catalog.ttl) describes both datasets in RDF.

| Dataset ID | Target set | Source files | Eligible questions |
|---|---|---:|---:|
| `gtfs_madrid_compact` | `gtfs` or `transmodel` | 10 | 17 |
| `epo_ppds_curated` | `epo` | 9 | 10 |

Experiment 1 uses GTFS and augmented ePO 5.2.0. Experiment 2 changes the target to five [Transmodel modules](datasets/gtfs_compact/transmodel/README.md) on the same transport records. Experiment 3 adds publisher, data, publication and ontology context. Its Madrid task needs [one locally reconstructed file](docs/REPRODUCTION.md#linked-gtfs-context). The other four tasks work directly from a clean checkout.

Give candidate systems only the prepared task directory. Keep an evaluator copy. The repository includes reference mappings, expected answers and other systems’ predictions. When sharing a task separately, include the [benchmark license](DATA_LICENSE.md) and relevant [source notices](THIRD_PARTY_NOTICES.md) outside the hashed task directory.

## Repository layout

| Directory | Contents |
|---|---|
| `benchmark_datasets/` | Baseline dataset registrations and target sets |
| `datasets/` | Source tables, ontologies, context, questions and evaluator resources |
| `src/kgc_eval/` | CLI, validation, compilation, materialization, question answering and scoring |
| `replay/` | Frozen tasks, enriched registrations, predictions and archived metric expectations |
| `tests/` | Unit, integration and external regression tests |
| `scripts/` | Local reconstruction of the Linked GTFS context |
| `docs/` | Paper supplement, prompt template, worked examples, [mapping format](docs/BLINKG_MAPPING_FORMAT.md) and [replay guide](docs/REPRODUCTION.md) |

Dataset registrations and operational references remain provisional. See the [maintenance plan](docs/RESOURCE.md#maintenance-plan) for reporting problems and tracking changes across versions.

## Cite the software

Al Mustafa, Tarek (2026). *PQBench* (version 0.1.0) [Computer software]. [Source repository](https://github.com/fusion-jena/PQBench).

Use [CITATION.cff](CITATION.cff) for the software citation. Record the commit and task IDs you used to reproduce an experiment. Credit the relevant dataset and ontology sources separately.

## License and reuse

The [MIT License](LICENSE) covers original PQBench software in `src/`, test code in `tests/`, Python examples in `docs/examples/`, the helper in `scripts/` and the replay runner in `replay/run.py`.

The original benchmark content for both datasets, including documentation, competency questions, annotations and task definitions, is available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See [data licensing and attribution](DATA_LICENSE.md) for an example credit and a guide to mixed-source files.

Third-party records, ontologies and excerpts retain their [source terms](THIRD_PARTY_NOTICES.md).
