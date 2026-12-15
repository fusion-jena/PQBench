# BeyondReferences · third-party materials

Each source retains its own terms. Inclusion in this private benchmark does not assign a common license. No third-party endorsement is implied. Preserve the source credits with redistributed materials. See the accompanying license texts and the source-specific notices below.

## Madrid Metro

[Powered by CRTM](https://www.crtm.es/) · Consorcio Regional de Transportes de Madrid. Processed data (datos explotados), feed version `20170629`. Historical research sample only. Do not use for travel planning. This sample selects and prepares linked records, generates reference answers and materializes an RDF graph. The original source tables were obtained via BLINKG. The [Madrid catalogue](https://datos.comunidad.madrid/dataset/red_de_metro_oferta_planificada_horarios_topologia) describes the source family. See the [CRTM static open data terms](https://www.crtm.es/licencia-de-uso). Retain feed metadata and reuse terms. Share the original data under the same type of license. See [the dataset notice](datasets/gtfs_compact/README.md) for the changes to the two mapping tables. CRTM does not endorse this benchmark.

### BLINKG and the GTFS vocabularies

- [BLINKG Scenario 2, complete case](https://github.com/citiususc/blinkg/tree/3ba9b5c3f1d01337cf975ee1b9efd988385125ff/src/blinkg/scenarios/scenario2/complete), CiTIUS, Universidade de Santiago de Compostela and BLINKG contributors. The repository provides [Apache License 2.0](LICENSES/blinkg-Apache-2.0.txt) for its covered contributions. The transport data and pre-existing ontology rights have separate terms.
- The benchmark authors converted the Markdown expected table to `MappingTable/gold.csv` with canonical headers and cell cleanup. They adapted the mapping for source preparation and execution in `reference_mapping.csv`. The two files under `Ontologies/` are unchanged copies from the pinned BLINKG case. The compact selection and the executable mapping are local adaptations.
- Linked GTFS, Copyright 2014 – Open Transport contributors. [Original vocabulary](https://github.com/OpenTransport/linked-gtfs/blob/master/gtfs.ttl) under [CC BY 3.0 Unported](https://creativecommons.org/licenses/by/3.0/). The BLINKG variant credits Pieter Colpaert, Andrew Byrd, David Chaves-Fraga and Carla Castedo. Its changes predate this package. The transport concept schemes in `skos_complete.ttl` are distinct from the W3C SKOS schema.
- The GTFS Schedule Reference excerpt was adapted from [google/transit](https://github.com/google/transit/blob/master/gtfs/spec/en/reference.md), blob `b23a07b35246502f918e09fb7290628cfef63c4a`. The benchmark authors selected conventions, files and field descriptions. See the [upstream Apache 2.0 text](LICENSES/GTFS-Apache-2.0.txt).
- [Linked GTFS specification](https://github.com/OpenTransport/linked-gtfs/blob/master/spec.md), Open Transport contributors, Git blob `24db5d4d280720b678f89331bfbbbc5331c543ff`. The [local reconstruction](scripts/restore_linked_gtfs.py) adds a header and omits the FareClass, FareRule, Zone and TransferRule sections. The adapted document stays outside the Git tree. The vocabulary’s CC BY statement identifies the ontology. We found no equivalent statement for the Markdown document.
- GTFS context also includes curator summaries of the CRTM catalogue and Fabra, Pintassilgo and Souza, [Observed Patterns of Free-Floating Car-Sharing Use](https://www.crctr224.de/research/discussion-papers/archive/dp512/@@download/file/CRCTR224_2024_512.pdf), CRC TR 224 Discussion Paper 512 (2024). The paper is cited and summarized.

### Transmodel

[OEG-UPM SNAP publication](https://github.com/oeg-upm/snap-docs/tree/ff3dfcfcbd63d4ef6bf14cf002569e0b4cf851dd/docs), Adolfo Antón Bravo and Oscar Corcho (Ontology Engineering Group, Universidad Politécnica de Madrid), with Mario Scrocca (CEFRIEL) on Organisations. The five ontology modules retain their original bytes under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See the [module inventory](datasets/gtfs_compact/transmodel/README.md) for individual paths and hashes. The license refers to the published ontology files. No normative CEN standards text is distributed as a separate document.

## Spanish procurement data

See [PPDS source and update metadata](PPDS_SOURCE_NOTICE.md). The authors selected records, applied a privacy projection and created source-relative questions and answers. The sample remains linkable. Local mappings, evidence extensions and reference materializations reflect the authors' benchmark choices.

- The source documentation context is a selected English rendering of the [PLACSP syndication specification](https://contrataciondelestado.es/datosabiertos/especificacion-sindicacion.pdf), Dirección General del Patrimonio del Estado, v1.10, 17 September 2024. The context records sections and page numbers.
- The lookup tables use national CODICE contract nature 2.08, procedure type 2.07, contracting system 2.08 and tender result 2.02. Local concept IRIs are benchmark additions. See the [CODICE portal](https://contrataciondelestado.es/wps/portal/codice) and the [EU Vocabularies portal](https://op.europa.eu/en/web/eu-vocabularies/) for the CPV, country and currency references. The lookup tables select codes and labels and include language variants.
- The research context summarizes García Rodríguez, Rodríguez Montequín, Ortega Fernández and Villanueva Balsera, [Public Procurement Announcements in Spain](https://doi.org/10.1155/2019/2360610), Complexity (2019), article 2360610, Creative Commons Attribution. The cited article remains the source of the authors' findings.

### eProcurement Ontology

© European Union, 2014. The Publications Office of the European Union publishes the [ePO 5.2.0 core ontology and restrictions](https://github.com/OP-TED/ePO/tree/v5.2.0/implementation/ePO_core/owl_ontology). The two original Turtle sources under `epo/official/` are distributed unchanged under the [European Union Public Licence v1.2](LICENSES/ePO-EUPL-1.2.txt). Retain all notices, including the warranty disclaimer. Mark and date modifications to covered works. For model sources see the [v5.2.0 conceptual model](https://github.com/OP-TED/epo-conceptual-model/tree/v5.2.0).

The [ePO project](https://github.com/OP-TED/ePO/tree/v5.2.0) distinguishes CC BY 4.0 documentation from software and scripts. The authors summarized the [business overview](https://docs.ted.europa.eu/epo-home/business.html), projected named elements and associations from the core XMI, and rendered selected glossary tables as Markdown. Glossary definitions retain source wording. The PPDS questions credit the [worked examples](https://eprocurementontology.github.io/Competency_questions/SPARQL_examples.html) where applicable. No blanket license is asserted for embedded third-party material.

### Imported vocabularies

The local snapshots support offline evaluation. Source RDF has been serialized as Turtle. Keep all embedded credits, attribution URLs, rights statements and version metadata. References to [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) also have an [accompanying license copy](LICENSES/CC-BY-4.0.txt).

| Snapshot | Credit and terms |
|---|---|
| ADMS | [SEMICeu W3C release](https://github.com/SEMICeu/ADMS/blob/main/releases/w3c/index_files/adms.ttl), © 2023 European Union, [SEMICeu CC BY 4.0 policy](https://github.com/SEMICeu/ADMS). Credit the original [W3C ADMS work](https://www.w3.org/TR/vocab-adms/) and creators in the file. |
| CCCEV | European Commission, SEMIC, [Core Criterion and Core Evidence Vocabulary 2.1.0](https://github.com/SEMICeu/CCCEV/blob/master/releases/2.1.0/voc/cccev.ttl), CC BY 4.0. |
| DCMI Terms | [Dublin Core Metadata Initiative](https://www.dublincore.org/specifications/dublin-core/dcmi-terms/), CC BY 4.0 under the [DCMI schema policy and disclaimers](https://www.dublincore.org/about/copyright/). |
| ELI | [European Legislation Identifier Metadata Ontology](https://op.europa.eu/en/web/eu-vocabularies/eli), version 1.5. Credit the ELI Task Force and Publications Office. The benchmark preserves the validated Turtle snapshot. The source supplies no explicit license declaration for this version. |
| FOAF | [Friend of a Friend vocabulary and RDF documentation](https://xmlns.com/foaf/spec/), © 2000–2014 Dan Brickley and Libby Miller, [CC BY 1.0](https://creativecommons.org/licenses/by/1.0/). Converted to Turtle. |
| LOCN | [Core Location](https://github.com/SEMICeu/Core-Location-Vocabulary/blob/master/releases/w3c/locn.ttl), © European Union, 2012–2015. Original author and attribution to the [European Commission](https://ec.europa.eu/). ISA terms below. |
| Person | [Core Person](https://github.com/SEMICeu/Core-Person-Vocabulary/blob/master/releases/w3c/person.ttl), © 2012 European Commission. Original author and attribution to the [European Commission](https://ec.europa.eu/). ISA terms below. |
| ORG | W3C [Organization Ontology](https://github.com/w3c/ns/blob/main/org.ttl), version 0.8, [Open Data Commons PDDL 1.0](https://opendatacommons.org/licenses/pddl/1-0/). |
| SKOS | Alistair Miles, Sean Bechhofer and credited contributors, [W3C SKOS Vocabulary](https://www.w3.org/2004/02/skos/vocabs). Copyright © 2023 W3C®. This software or document includes material copied from or derived from [SKOS Vocabulary](https://www.w3.org/2004/02/skos/core.rdf). See [W3C document terms](https://www.w3.org/copyright/document-license-2023/) and original W3C credits. The copy supports implementation in the evaluator. |
| Time | [Time Ontology in OWL](https://github.com/w3c/sdw-time/blob/gh-pages/rdf/time.ttl), © 2006–2026 W3C and OGC, CC BY 4.0. Turtle reserialization changes the spelling of 70 decimal literals while preserving their numeric values. |

LOCN and Person are licensed under the [ISA Open Metadata Licence v1.1](https://interoperable-europe.ec.europa.eu/licence/isa-open-metadata-licence-v11). See [Joinup](https://joinup.ec.europa.eu/). Neither the Commission nor contributors endorse this reuse. See the [copyright and section 4 warranty notice](LICENSES/ISA-1.1-notice.txt).

## Archived predictions

We acknowledge Helmholtz Blablador, operated by the Jülich Supercomputing Centre at Forschungszentrum Jülich, and Friedrich Schiller University Jena’s GPUStack service. The benchmark uses archived mapping predictions from 4 and 8 December 2026 for offline evaluation. Models represented are GLM-5.2 FP8, DeepSeek V4.1 Flash, Swiss AI Apertus v1.5 70B, Qwen3.8 27B FP8 and Qwen3.8 Flash Next. The assisted and recovered cases are identified in the replay manifest. No model weights, provider response transcripts or access credentials are part of these submissions. Model software licenses do not by themselves establish the licensing of generated tables.
