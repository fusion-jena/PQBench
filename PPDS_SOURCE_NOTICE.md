# Spanish public procurement data

Origen de los datos: Ministerio de Hacienda.

The PPDS Curated v2 benchmark draws on Spanish public procurement notices published on the Plataforma de Contratación del Sector Público (PLACSP). The [official catalogue entry](https://datos.gob.es/es/catalogo/e05250001-licitaciones-publicadas-en-los-perfiles-del-contratante-ubicados-en-la-plataforma-de-contratacion-del-sector-publico-excluyendo-los-contratos-menores) covers contracting authority profiles hosted on the platform and excludes minor contracts. It points to the Ministry’s [reuse conditions](https://www.hacienda.gob.es/es-ES/Paginas/Avisolegal.aspx) for the ZIP and Atom distributions. Please retain the attribution, source update metadata and applicable reuse conditions when redistributing these data.

The benchmark authors independently selected and transformed the records. Use of the source data implies no participation, sponsorship or endorsement by the Ministry.

## Scope of the sample

The authors selected ten records from the 2020 and 2021 archives using the latest available versions before 1 February 2021 at 00:00 UTC. Selection required explicit links between results and lots and evidence for the benchmark questions. The sample contains 37 lots and 37 award records. It is unsuitable for estimating national procurement statistics.

The benchmark projects selected XML fields into nine CSV tables. It represents source calendar dates at midnight without a time zone. National codes retain their source meanings. The authors substituted synthetic buyer identifiers, including one embedded in a procedure identifier, and replaced winner identities with opaque keys. Contracting authority names, source keys, procedure and contract references, award amounts and dates can connect records to public notices. Treat the records as linkable. The reference graph and expected answers are benchmark derivatives.

## Source update metadata

The ten source entries carry the following Atom update timestamps, preserved in the original time zone and sorted chronologically. These are source record updates, distinct from award dates and the benchmark release date.

- `2020-12-02T13:29:54.802+01:00`
- `2020-12-14T10:30:11.104+01:00`
- `2020-12-22T09:36:35.161+01:00`
- `2020-12-30T10:52:01.375+01:00`
- `2020-12-30T12:22:43.544+01:00`
- `2021-01-05T14:07:39.379+01:00`
- `2021-01-07T10:36:44.003+01:00`
- `2021-01-20T13:27:31.339+01:00`
- `2021-01-27T10:43:52.644+01:00`
- `2021-01-29T11:30:46.831+01:00`

## Source archives

The preparation snapshot recorded these SHA-256 digests.

| Archive | SHA-256 |
|---|---|
| `licitacionesPerfilesContratanteCompleto3_2020.zip` | `d046552784468bb9a0db9bca00ba48229551bfed320c4ce66c8246604b7e6b46` |
| `licitacionesPerfilesContratanteCompleto3_2021.zip` | `1a77ca3f9a40d76f42e2ab883ca73d8e71c85410f9da10807a748a55a6de0287` |

## Reuse of the benchmark

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) covers the project's original PPDS questions, annotations, documentation and curation. See the [attribution example](DATA_LICENSE.md#how-to-give-credit). The Ministry's terms above apply to procurement records. [Separate source terms](THIRD_PARTY_NOTICES.md#spanish-procurement-data) apply to imported ontologies, documentation and other benchmark resources.
