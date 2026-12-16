# PQBench resource guide

The [dataset catalog](catalog.ttl) describes the two datasets in RDF Turtle using [DCAT 3](https://www.w3.org/TR/vocab-dcat-3/) and Dublin Core Terms. Each dataset has a stable registration ID within PQBench, a dataset version, a link to its question contract and a distribution listing its CSV files. The catalog version follows the software release. Dataset versions advance independently.

## Benchmark schema

One dataset can support several tasks. For example, the Madrid tasks with GTFS and Transmodel share the source records and questions but differ in the vocabulary supplied to the system.

```mermaid
erDiagram
    Dataset ||--o{ Task : supports
    Task ||--o{ Submission : receives
    Submission ||--o{ Report : produces
    Report ||--o{ Metric : records
    Dataset {
        string id
        string version
        list sources
    }
    Task {
        string dataset_id
        string dataset_version
        string task_id
        string scenario
    }
    Submission {
        string task_id
        string task_sha256
        string system_id
        string mapping
    }
    Report {
        string run_id
        string submission_sha256
        string profile_sha256
    }
    Metric {
        string stage
        string metric_id
        string variant
        string status
    }
```

The diagram shows selected fields. A submission binds to the task by ID and manifest hash. A report identifies the submitted files and the evaluation profile by hash. Each metric records its status, which matters when a stage fails or evidence is missing. See the [manifest definitions](../src/kgc_eval/benchmark_contracts.py) and [report guide](METRICS.md#read-a-report).

Follow a concrete example from the [Madrid task](../replay/tasks/exp1-gtfs_madrid_compact-cqs.json) to a [submission](../replay/submissions/exp1-gtfs_madrid_compact-cqs/glm52/submission.json) and the [archived results](../replay/expected.json). To evaluate a new system, share only the [candidate inputs](SUBMISSIONS.md#submit-your-own-mapping). The dataset directories also contain answers and evaluation evidence.

## Madrid Metro Compact

[Powered by CRTM](https://www.crtm.es/) · Processed Madrid Metro data from the historical feed `20170629` via BLINKG Scenario 2. [Source, transformations and reuse](../datasets/gtfs_compact/README.md)

[10 CSV tables](../datasets/gtfs_compact/InputData/) · [Registration](../benchmark_datasets/gtfs_madrid_compact.yaml) · [Question contract](../datasets/gtfs_compact/cq_contract.json)

Dataset `gtfs_madrid_compact`, version `rc1`, has 17 eligible questions. Q15 is excluded. The [route-count example](SUBMISSIONS.md#count-routes-for-agency-crtm) needs just the first join. The [Q07 walkthrough](METHODS.md#annotation-and-source-answers) follows a longer path through trips and stops.

```mermaid
flowchart TD
    routes -->|agency_id| agency
    trips -->|route_id| routes
    trips -->|service_id| calendar
    calendar_dates -->|service_id| calendar
    trips -->|shape_id| shapes
    frequencies -->|trip_id| trips
    stop_times -->|trip_id| trips
    stop_times -->|stop_id| stops
    stops -->|parent_station to stop_id| stops
```

Each arrow names a join from the table at its tail. A trip can match several shape points, ordered by `shape_pt_sequence`. The optional parent link connects a stop to another row of the stops table. The tenth table, `feed_info`, describes the feed as a whole.

## PPDS Curated

Origen de los datos: Ministerio de Hacienda. The [source notice](../PPDS_SOURCE_NOTICE.md) records the selection, update times and privacy transformations. The sample remains linkable to public notices.

[9 CSV tables](../datasets/ppds_curated_v2/InputData/) · [Registration](../benchmark_datasets/epo_ppds_curated.yaml) · [Question contract](../datasets/ppds_curated_v2/contract.json)

Dataset `epo_ppds_curated`, version `v2`, has 10 eligible questions. It covers ten procedures, 37 lots and 37 award records. For a question about a winning bidder and its buyer, follow the award to the winner and the procedure, then the procedure to the buyer.

```mermaid
flowchart TD
    awards -->|winner_fk to winner_key| winners
    awards -->|lot_key| lots
    awards -->|procedure_fk to procedure_key| procedures
    lot_cpvs -->|lot_fk to lot_key| lots
    lots -->|procedure_fk to procedure_key| procedures
    awarding_criteria -->|procedure_fk to procedure_key| procedures
    procedures -->|buyer_fk to buyer_key| buyers
    buyer_identifiers -->|buyer_fk to buyer_key| buyers
    buyers -->|address_fk to address_key| buyer_addresses
```

Use `lot_key` to identify a lot across procedures. A local `lot_id` can recur in different procedures. Joining on it alone can associate an award with the wrong buyer.

## Read the catalog locally

After [installation](../README.md#install), run this Python example from the checkout root. It lists each dataset ID, version and number of source files. Relative IRIs resolve against the catalog file in that checkout.

```python
from pathlib import Path
from rdflib import Graph, Namespace
from rdflib.namespace import DCTERMS, RDF

DCAT = Namespace("http://www.w3.org/ns/dcat#")
graph = Graph().parse(Path("docs/catalog.ttl"), format="turtle")
for dataset in sorted(graph.subjects(RDF.type, DCAT.Dataset)):
    tables = graph.value(dataset, DCAT.distribution)
    print(graph.value(dataset, DCTERMS.identifier), graph.value(dataset, DCAT.version),
          len(list(graph.objects(tables, DCTERMS.hasPart))))
```

The catalog metadata and original benchmark contributions use [CC BY 4.0](../DATA_LICENSE.md). The [source-specific terms](../THIRD_PARTY_NOTICES.md) apply to third-party material. The [MIT license](../LICENSE) covers original software.

## Maintenance plan

The release preserves fixed experimental inputs so that later work can reproduce a published result. Maintenance focuses on reproducibility, scoring correctness and the ability to evaluate new submissions with the documented formats. Offline operation after setup limits dependence on live model providers and external services.

| Event | Maintainer action |
|---|---|
| A user reports an error | Reproduce it on the stated revision. Distinguish an input problem, an evaluator defect and a documentation issue. Add a regression case for confirmed defects. |
| A source, question or reference needs correction | Record the affected dataset version and task IDs. Assign a new version to changed dataset content and rebuild affected manifests. Preserve the earlier release and explain differences in the new release notes. |
| An evaluator change can affect scores | Identify the affected metric variants and rerun the relevant comparisons. Report changes in values, status or coverage alongside the evaluator version. Preserve the original archived results. |
| A dependency or upstream link changes | Check the pinned environment and the [reconstruction procedure](REPRODUCTION.md#linked-gtfs-context). Document compatible replacements and verify input hashes before treating a replay as comparable. |
| A release is prepared | Check a clean checkout, [tests and replay](REPRODUCTION.md), [Table 2](REVIEWER_GUIDE.md#reconstruct-table-2), source notices, catalog records and [citation metadata](../CITATION.cff). Record the exact revision with the release. |

**Report a problem** through the repository’s Issues tab. Include the commit, dataset or task ID, system ID where applicable, tool versions, a minimal command and the expected and observed behavior. For scoring issues include the stage, metric ID and variant. Remove local paths, private records, credentials and provider responses before posting. For sensitive issues, use a private channel with the repository owners.

For a new dataset, start with an existing [registration](../benchmark_datasets/) and its question contract. Provide source tables, identity and relationship rules, question annotations, independently derived answers, provenance, reuse terms and tests. Check that the [query planner](METHODS.md#m2-query-planning-and-execution) supports the required operations. A reference mapping or graph is needed only for measures that use it.
