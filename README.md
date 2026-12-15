# BeyondReferences

BeyondReferences evaluates knowledge graph construction from semi-structured data. Given a mapping table, the evaluator checks the mapping, materializes RDF and tests which competency questions the graph can answer. The six dimensions are syntactic validity, semantic accuracy, consistency, conciseness, completeness and pragmatic quality. Metric applicability depends on the task and available reference material.

**Private release candidate.** This checkout contains the evaluator, benchmark resources, tests and 22 archived predictions. Reproduction runs offline after setup. Live model generation, credentials, raw responses and development history stay outside this release.

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data (*datos explotados*) from the Consorcio Regional de Transportes de Madrid (CRTM), historical feed `20170629`. Use the [current catalogue](https://datos.comunidad.madrid/dataset/red_de_metro_oferta_planificada_horarios_topologia) for updated data. [Madrid source and terms](datasets/gtfs_compact/README.md)

Origen de los datos: Ministerio de Hacienda. The [Spanish procurement sample](PPDS_SOURCE_NOTICE.md) retains references that can link records to public notices.

## Try one archived prediction

Run the following commands at the repository root in an activated Python 3.12 virtual environment. The constraints pin the direct dependencies used for validation. Installation makes the package available to worker processes.

```sh
python -m pip install -c constraints.txt -e ".[dev]"
kgc-bench datasets --verify
kgc-bench prepare gtfs_madrid_compact --scenario target --ontology-set gtfs --task-id exp1-gtfs_madrid_compact-cqs --out out/gtfs
kgc-bench validate --task out/gtfs --submission replay/submissions/exp1-gtfs_madrid_compact-cqs/glm52
```

A `valid` result confirms the submission belongs to this task and its files match their fingerprints. To compute scores, follow the [reproduction guide](docs/REPRODUCTION.md). Choose a fresh output directory for each run.

## Choose a task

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
| `docs/` | [Mapping table format](docs/BLINKG_MAPPING_FORMAT.md) and [tests and replay](docs/REPRODUCTION.md) |

Dataset registrations and operational references remain provisional.

## Cite the software

Al Mustafa, Tarek (2026). *BeyondReferences* (version 0.1.0) [Computer software]. [Source repository](https://github.com/TarekAlMustafa/BeyondReferences).

Use [CITATION.cff](CITATION.cff) for the software citation. Record the commit and task IDs you used to reproduce an experiment. Credit the relevant dataset and ontology sources separately.

## License and reuse

The [MIT License](LICENSE) covers original BeyondReferences software in `src/`, test code in `tests/`, the helper in `scripts/` and the replay runner in `replay/run.py`.

The original benchmark content for both datasets, including documentation, competency questions, annotations and task definitions, is available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See [data licensing and attribution](DATA_LICENSE.md) for an example credit and a guide to mixed-source files.

Third-party records, ontologies and excerpts retain their [source terms](THIRD_PARTY_NOTICES.md).
