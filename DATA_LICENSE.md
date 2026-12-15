# Reusing BeyondReferences data and documentation

The original benchmark content for **Madrid Metro Compact** and **PPDS Curated** is licensed under [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). You may share and adapt that content for any purpose, including commercial use. Give appropriate credit, link to the license, retain applicable notices and indicate changes. The [full license text](LICENSES/CC-BY-4.0.txt) is included.

## What the license covers

The grant covers copyright and database rights that the project holds in the following contributions.

- Original documentation, curation notes and summaries.
- Competency questions, annotations, task definitions, evaluation policies and original reference answers.
- Original mappings, evidence extensions and the selection and arrangement of records, graphs, predictions and evaluation results.

For material combining several sources, the grant covers the project's contributions. Source terms continue to apply to the underlying records, copied text, vocabulary terms and other third-party contributions. The license does not create rights over facts or material in the public domain.

## How to give credit

For example, someone adapting the competency questions could use the following credit, changing the version and description as appropriate.

> Adapted from [BeyondReferences](https://github.com/TarekAlMustafa/BeyondReferences), version 0.1.0, by Tarek Al Mustafa, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We translated the questions and selected a subset.

When sharing a dataset or prepared task, include the relevant source credits below. Keep notices alongside the task directory so its input hashes stay reproducible.

## Source-specific terms

| Material | What to retain or check |
|---|---|
| Madrid Metro | [Powered by CRTM](https://www.crtm.es/) · Processed historical data (*datos explotados*), feed `20170629`, Consorcio Regional de Transportes de Madrid. Preserve source metadata. Share original CRTM data on the same type of terms. See the [Madrid notice](datasets/gtfs_compact/README.md). |
| Spanish procurement | Origen de los datos: Ministerio de Hacienda. Preserve the [source credits and update metadata](PPDS_SOURCE_NOTICE.md). Identifiers and record details can still link to public notices. |
| BLINKG, GTFS and Transmodel | Preserve the [mapping changes and source licenses](THIRD_PARTY_NOTICES.md#madrid-metro). The separate Linked GTFS specification stays outside Git. |
| ePO and ELI | CC BY 4.0 covers original benchmark annotations, explanations and other project contributions involving both ontologies. The two official ePO 5.2.0 Turtle files retain [EUPL 1.2](LICENSES/ePO-EUPL-1.2.txt). The supplied ELI 1.5 snapshot has no explicit license declaration. See [ePO](THIRD_PARTY_NOTICES.md#eprocurement-ontology) and [imported vocabularies](THIRD_PARTY_NOTICES.md#imported-vocabularies). |
| Context documents and lookup tables | Preserve credits for excerpts, translated passages, definitions, code lists and labels. Follow the [source notices](THIRD_PARTY_NOTICES.md) for each component. |
| Archived predictions | The project has permission to publish all 22 archived mappings. CC BY 4.0 covers the project's original curation and any rights it holds in the outputs. See [prediction provenance](THIRD_PARTY_NOTICES.md#archived-predictions) for the services and models. |

Original software is available under the [MIT License](LICENSE). See the [software citation](CITATION.cff) for attribution and version information.
