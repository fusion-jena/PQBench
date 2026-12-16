# ![PQBench — A benchmark for knowledge graph construction](docs/assets/pqbench.svg)

<p align="center">
  <a href="#install"><strong>Get started</strong></a> &nbsp; · &nbsp;
  <a href="docs/SUBMISSIONS.md">Evaluate a system</a> &nbsp; · &nbsp;
  <a href="docs/RESULTS.md">Explore results</a> &nbsp; · &nbsp;
  <a href="docs/METRICS.md">Metrics</a> &nbsp; · &nbsp;
  <a href="#cite-the-software">Cite</a> &nbsp; · &nbsp;
  <a href="https://doi.org/10.5281/zenodo.25295837"><img src="https://zenodo.org/badge/DOI/10.5281/zenodo.25295837.svg" alt="PQBench v0.1.0 on Zenodo, DOI 10.5281/zenodo.25295837" align="middle"></a>
</p>

**Which questions can your knowledge graph answer correctly?**

PQBench evaluates how well a mapping turns source tables into an RDF knowledge graph. It builds the graph, asks it questions and checks the answers against the original records. You can compare systems even when they use different ontologies.

Browse **27 questions** and **22 archived predictions**, or [try the Madrid example](#run-the-madrid-example) without a model account.

## Why count both questions and answers?

In the Madrid Transmodel experiment, two systems answered **14 of 17 questions** exactly. Look at how much information each recovered.

| System | Questions answered exactly | Matching answer rows | Micro-F1 |
|---|---:|---:|---:|
| GLM-5.2 | 14 / 17 | 365 / 1,180 | **47.2%** |
| DeepSeek-V4.1-Flash | 14 / 17 | 1,143 / 1,180 | **98.4%** |

One question asks for a single route count. Another asks for every point along every route shape. Counting exact answers gives each question equal weight. Micro-F1 pools the returned and expected rows across questions, so a large missing result matters more.

[Compare the runs](docs/RESULTS.md#experiment-2) · [How answer scoring works](docs/METRICS.md#pragmatic-quality)

## Explore the datasets

| Dataset | Try asking | Target ontologies | Questions |
|---|---|---|---:|
| [Madrid Metro](docs/RESOURCE.md#madrid-metro-compact) | How many distinct routes are assigned to agency CRTM? | GTFS or Transmodel | 17 |
| [Spanish procurement](docs/RESOURCE.md#ppds-curated) | How many tenders were received for each lot? | Augmented ePO 5.2.0 | 10 |

Use a supplied vocabulary, bring your own ontology files or let your system choose. [Compare scenarios](docs/SUBMISSIONS.md#choose-a-scenario) to see which support reference-based metrics.

[Powered by CRTM](https://www.crtm.es/) · Madrid uses [processed historical data](datasets/gtfs_compact/README.md) from feed `20170629`. See the [current catalogue](https://datos.comunidad.madrid/dataset/red_de_metro_oferta_planificada_horarios_topologia) for travel data.

Origen de los datos: Ministerio de Hacienda. The [procurement sample](PPDS_SOURCE_NOTICE.md) remains linkable to public notices.

## Install

Use Python 3.12 and Git. The example runs offline after installation, without Java or a model account.

```sh
git clone https://github.com/fusion-jena/PQBench.git
cd PQBench
```

Create and activate a virtual environment using the commands for your platform.

<details>
<summary><strong>Windows · PowerShell</strong></summary>

Use a short checkout path to leave room for nested evaluation outputs.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

</details>

<details>
<summary><strong>Linux and macOS</strong></summary>

```sh
python3.12 -m venv .venv
. .venv/bin/activate
```

</details>

From the repository root, install PQBench and verify the datasets.

```sh
python -m pip install -c constraints.txt -e ".[dev]"
python -m pip check
kgc-bench datasets --verify
```

## Run the Madrid example

> **Q06** · How many distinct routes are assigned to agency CRTM?

The first command prepares a task and a prompt. The second supplies a small example mapping. The third builds the graph and scores one answer.

```sh
kgc-bench prompt gtfs_madrid_compact --ontology-set gtfs --out out/madrid
python docs/examples/route_count.py out/madrid/task out/routes.json --json
kgc-bench submit out/madrid --input out/routes.json --system-id demo --evaluate --cq-id Q06
```

**You should get an exact match of 13 routes.** The three mapping rows produce 41 RDF triples. The answer scores are marked `partial` because you requested one question.

| Open this file | What you will find |
|---|---|
| `out/madrid/prompt.txt` | The complete user prompt |
| `out/madrid/runs/demo/report.json` | Scores and execution status |
| `out/madrid/runs/demo/processing/M2/cqs/Q06/06_comparison.json` | Expected and observed counts |

[Walk through the mapping and query](docs/SUBMISSIONS.md#count-routes-for-agency-crtm) · [Trace a question about accessible stops](docs/METHODS.md#annotation-and-source-answers)

## Evaluate your own system

Reuse the Madrid task above or run `kgc-bench scenarios` to explore other configurations.

1. Give a model `out/madrid/prompt.txt` or give a file-based system `out/madrid/task/`. Keep `evaluator/` private because it contains reference evidence.
2. Save the response as a JSON array or provide a [mapping table](docs/BLINKG_MAPPING_FORMAT.md) in CSV, TSV or XLSX.
3. Choose a new system ID. Omit `--cq-id` to evaluate all eligible questions.

```sh
kgc-bench submit out/madrid --input out/my-mapping.csv --system-id my-system --evaluate
```

Run your model or mapping tool separately. The [submission guide](docs/SUBMISSIONS.md) shows how to change the ontology, add context or withhold the questions. Use a fresh output directory for each task.

## Understand the results

PQBench measures syntactic validity, semantic accuracy, consistency, conciseness, completeness and pragmatic quality. Some scores need a compatible reference mapping or graph. The [metric guide](docs/METRICS.md) explains what each score measures and when it applies.

| Explore | What you can compare |
|---|---|
| [Experiment 1 · Baselines](docs/RESULTS.md#experiment-1) | Mapping agreement, graph quality and answer quality on both datasets |
| [Experiment 2 · Ontology swap](docs/RESULTS.md#experiment-2) | GTFS and Transmodel on the same Madrid records and questions |
| [Experiment 3 · Added context](docs/RESULTS.md#experiment-3) | What changes when systems also receive documentation and publication summaries |

[Export all metric variants](docs/RESULTS.md#export-all-variants) · [Browse dataset schemas](docs/RESOURCE.md) · [View the DCAT catalog](docs/catalog.ttl)

<details>
<summary><strong>Validate an archived prediction</strong></summary>

```sh
kgc-bench prepare gtfs_madrid_compact --scenario target --ontology-set gtfs --task-id exp1-gtfs_madrid_compact-cqs --out out/gtfs
kgc-bench validate --task out/gtfs --submission replay/submissions/exp1-gtfs_madrid_compact-cqs/glm52
```

A `valid` result confirms the submission structure and task binding. To compute scores, follow the [replay instructions](docs/REPRODUCTION.md#score-saved-mappings).

</details>

## Paper and reproducibility

PQBench accompanies *Beyond Gold Standards: The Case for Benchmarking Pragmatic Quality in Knowledge Graph Construction* by Tarek Al Mustafa and Birgitta König-Ries.

The [paper guide](docs/REVIEWER_GUIDE.md) connects each experiment to its evidence. Rebuild Table 2 with the Python 3.12 standard library alone.

```sh
python docs/examples/paper_table.py --out out/table2.csv
```

A full [evaluation replay](docs/REPRODUCTION.md) requires Java tools and [one locally reconstructed document](docs/REPRODUCTION.md#linked-gtfs-context) for the enriched Madrid task.

[Prompts and settings](docs/PROMPTS.md) · [Methods](docs/METHODS.md) · [Mathematical definitions](docs/METRICS.md#mathematical-definitions) · [Implementation coverage](docs/METRICS.md#implementation-coverage)

## Cite the software

For the experiments reported in the paper, cite [v0.1.0](https://github.com/fusion-jena/PQBench/releases/tag/v0.1.0).

> Al Mustafa, T. (2026). *PQBench* (Version v0.1.0) [Computer software]. Zenodo. [https://doi.org/10.5281/zenodo.25295837](https://doi.org/10.5281/zenodo.25295837)

For your own experiments, cite the version you used and report the commit and task IDs. See [CITATION.cff](CITATION.cff) for citation metadata and [third-party notices](THIRD_PARTY_NOTICES.md) for source credits.

The [all-versions DOI](https://doi.org/10.5281/zenodo.25295836) always points to the latest release on Zenodo.

## License and reuse

[MIT](LICENSE) covers original software. [CC BY 4.0](DATA_LICENSE.md) covers original benchmark content, including documentation, questions and annotations. Third-party materials retain their [source terms](THIRD_PARTY_NOTICES.md). When sharing a task, include the applicable notices outside the hashed task directory.

Dataset registrations and operational references remain provisional. See the [maintenance plan](docs/RESOURCE.md#maintenance-plan) to report an issue or propose a new dataset.
