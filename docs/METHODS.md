# From a candidate mapping to a competency question answer

This supplement to Sections 3.1–3.4 follows the evidence behind Figures 2–4. The figures use illustrative records. The worked examples below use the released Madrid and procurement records. The [submission tutorial](SUBMISSIONS.md) provides a smaller executable example.

## What candidates receive

A task is a versioned manifest and a directory of resources. Each input has a relative path, byte length and SHA-256 digest. The [preparation code](../src/kgc_eval/benchmark_resources.py) exports source tables, mapping instructions, selected context and any supplied ontologies. For the paper, the public question wording was visible. The [prompt protocol](PROMPTS.md) describes how the resources appeared to the systems.

The evaluator keeps the source annotations, answer files, identity rules and any reference mapping or graph. Give a new system only the prepared task. Access to the full repository would also expose solutions. Use [the submission contract](../src/kgc_eval/benchmark_contracts.py) to bind each mapping and its vocabulary declarations to that task.

Two choices affect interpretation.

- **Who supplies the ontology?** A `target` task supplies a vocabulary. An `arbitrary` task requires the candidate to supply it.
- **Is there a compatible comparison reference?** GTFS and ePO have provisional references. Transmodel is a supplied target with no compatible reference. This lets Experiment 2 change vocabularies while holding the source records and questions fixed. All three paper experiments use target tasks.

## M1 mapping compilation

1. Resolve the [mapping table](BLINKG_MAPPING_FORMAT.md) against source files and vocabulary prefixes. Rows identify their logical source through Data Reference.
2. Group compatible rows by source, entity class and subject generation specification. In Figure 2, the trip headsign and route relationship reuse one trip subject. The class generates a type assertion. A literal property reads its field and applies the declared literal settings.
3. For an entity relationship, resolve the parent group and the child and parent fields of the join. The trip's `route_id` identifies a matching route row. Its subject template generates the RDF object. A foreign key alone supplies no target subject template.
4. Lower the [intermediate representation](../src/kgc_eval/blinkg_adapter/to_triplesmap_ir.py) to [RML](../src/kgc_eval/rml_compiler/render_rml.py) and [materialize it](../src/kgc_eval/materialization/morph.py) with Morph-KGC. Compare `processing/M1/triplesmap_ir.json`, `mapping.rml.ttl` and `graph.ttl` in the same folder to trace a term.

All paper results use **strict M1**. A structurally valid submission may still fail when an entity relationship has no resolvable parent. Check the M1 status and artifacts in `report.json`. A blocked graph or question score is unavailable. The [metric reference](METRICS.md) explains how E1 can still return evidence.

The experimental `--m1-profile repair` is outside the paper results. The [parent resolution policy](../src/kgc_eval/blinkg_adapter/parent_resolution.py) can redirect a missing parent reference to a uniquely supported existing group under restrictive source-key, join, class and property checks. It cannot resolve ambiguous exact matches by guessing. It does not rewrite prediction cells or add type assertions. The compiler supports a bounded mapping language. General named-graph and blank-node constructions are outside the paper profile.

## Annotation and source answers

For each question, specify the interpretation and parameters, identify source tables and columns, assign entity roles and identity keys, and state joins, conditions, derivations and the requested output. Check that the selected records actually support the question. Compute expected results from source records independently of the candidate graph. The YAML records the interpretation and procedure. Instance and contract files bind parameters, answer types, eligibility and execution settings.

| Evidence | Madrid | Procurement |
|---|---|---|
| Question annotations | [GTFS YAML](../datasets/gtfs_compact/gtfs_cq_annotations_v0_2.yaml) | [PPDS YAML](../datasets/ppds_curated_v2/annotations.yaml) |
| Parameters | [GTFS instances](../datasets/gtfs_compact/cq_instances.json) | [PPDS instances](../datasets/ppds_curated_v2/instances.json) |
| Evaluation settings | [GTFS contract](../datasets/gtfs_compact/cq_contract.json) | [PPDS contract](../datasets/ppds_curated_v2/contract.json) |
| Expected answers | [17 eligible questions](../datasets/gtfs_compact/source_gold/) | [10 eligible questions](../datasets/ppds_curated_v2/source_gold/) |

**Madrid Q07.** The paper illustrates wheelchair-accessible stops using route R2 and stop S04. In the released instance, select `route_id = 4__1___` in [trips.csv](../datasets/gtfs_compact/InputData/trips.csv). Join the five trips to [stop_times.csv](../datasets/gtfs_compact/InputData/stop_times.csv) on `trip_id` and then to [stops.csv](../datasets/gtfs_compact/InputData/stops.csv) on `stop_id`. Retain `wheelchair_boarding = 1`. The five matching rows project to one distinct stop, [`par_4_12`](../datasets/gtfs_compact/source_gold/Q07.json). A mapping must preserve the evidence for filtering and joining even though the answer contains only the stop.

**Madrid Q15.** The original question searches the text of arbitrary RDF objects for “Madrid”. The set of searchable objects depends on how the graph is modeled. The annotation remains available for inspection, but there is no representation-independent source answer. This explains the gap in the 17 eligible IDs.

**PPDS Q01.** Read `award_key` and `award_date` from [awards.csv](../datasets/ppds_curated_v2/InputData/awards.csv) and return distinct award–date pairs. Use the award decision date. The [37 expected rows](../datasets/ppds_curated_v2/source_gold/Q01.json) follow the documented normalization of a calendar date to midnight without a time zone. Midnight is a representation convention and conveys no observed award time.

## M2 query planning and execution

M2 uses the annotation and the candidate mapping to locate subject templates, classes, predicates, transformations and joins. It follows mapped edge directions, binds parameters and builds a plan for the required filters, projections and aggregations. The plan must have sufficient evidence for the supported pattern. Missing or ambiguous evidence can leave a question unresolved.

**Execution depends on the question.** The [dispatcher](../src/kgc_eval/cq_pq_candidate.py) reads the dataset contract. SPARQL is the default. Madrid Q01 and Q07 and PPDS Q05, Q06, Q08 and Q09 select indexed evaluation of a structured query plan over the graph. The [provenance planner](../src/kgc_eval/cq_provenance.py) can render SPARQL even when the [indexed executor](../src/kgc_eval/cq_shared.py) evaluates the plan directly. Check `execution_backend` in the comparison artifact to establish how a particular result was produced.

To inspect the paper’s GTFS example, run the [single GLM replay](REPRODUCTION.md#score-saved-mappings) and open `out/one/exp1-gtfs_madrid_compact-cqs/glm52/processing/M2/cqs/Q07/`.

| File | What to check |
|---|---|
| `01_mapping_evidence.json` and `02_provenance_graph.json` | How the trip, stop time and stop correspond to source requirements |
| `02b_query_ir.json` and `03_generated_query.rq` | Plan and SPARQL rendering. The mapping turns accessibility code 1 into an IRI and links stop times to trips and stops. |
| `04_candidate_answers.json` | The stop IRI `https://example.org/stop/par_4_12` normalizes to the source key `par_4_12`. |
| `05_source_answers.json` and `06_comparison.json` | One expected row, one candidate row, `exact_match` and backend `indexed` |

The [answer scorer](../src/kgc_eval/cq_pq_scoring.py) compares normalized answer sets within each CQ. Attempted failures earn no matches. A low score may reflect limitations in mapping evidence, query planning, execution or normalization. The authors used predictions during development to identify some of these limitations. See [pragmatic quality](METRICS.md#pragmatic-quality) for attempted and full-task denominators.

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data from the historical CRTM feed `20170629`. Origen de los datos: Ministerio de Hacienda. See [attribution and reuse](../DATA_LICENSE.md).
