# Madrid Metro Compact

[Powered by CRTM](https://www.crtm.es/) · **Processed data (datos explotados)** from the Consorcio Regional de Transportes de Madrid (CRTM).

This experiment uses a historical sample of Madrid Metro GTFS feed `20170629` obtained through [BLINKG Scenario 2](https://github.com/citiususc/blinkg/tree/3ba9b5c3f1d01337cf975ee1b9efd988385125ff/src/blinkg/scenarios/scenario2/complete). The benchmark freezes the sample so that repeated evaluations use the same records. The version identifies the source feed. Its start and end dates are blank. Use the [Madrid catalogue](https://datos.comunidad.madrid/dataset/red_de_metro_oferta_planificada_horarios_topologia) for updates and [CRTM](https://www.crtm.es/) for current travel information. CRTM does not sponsor or endorse this work.

## Source and transformations

The ten CSV files under `InputData/` form a linked subset. [Feed metadata](InputData/feed_info.csv) preserves the publisher, URL, language and version. The [sampling report](sampling_report.json) uses historical filenames. The [preparation rules](source_preparation.json) describe how the evaluator builds additional inputs. The authors derived reference answers and a reference graph for this sample. The evaluation excludes Q15.

The authors converted BLINKG’s expected Markdown table into [gold.csv](MappingTable/gold.csv), standardizing headers and cleaning cells. They further adapted [reference_mapping.csv](reference_mapping.csv) for execution with the prepared inputs. Both CSVs differ from the original Markdown. The [reference record](reference_provenance.json) provides their hashes and describes known omissions. Neither mapping is an exhaustive ground truth.

## Reuse

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) covers the original benchmark questions, annotations, documentation and curation for this dataset. See [how to give credit](../../DATA_LICENSE.md#how-to-give-credit).

Retain the linked credit, processed status, original update metadata and applicable [CRTM static data terms](https://www.crtm.es/licencia-de-uso) with this sample. Share original data on the same type of terms. The transport data, BLINKG contributions and vocabularies have separate [source notices](../../THIRD_PARTY_NOTICES.md). When displaying this sample, identify the historical version and point users to the current source.
