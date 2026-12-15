# PLACSP — upstream XML source documentation

Source: Dirección General del Patrimonio del Estado, Subdirección General de Coordinación de la Contratación Electrónica, *Formato de sindicación y reutilización de datos sobre las publicaciones en la Plataforma de Contratación del Sector Público*, version 1.10, 17 September 2024.
Official publication: https://contrataciondelestado.es/datosabiertos/especificacion-sindicacion.pdf
Source PDF SHA-256: `e18e3aa19a1570965ca0d7fe906a54760f9ec032ae1a155fd0ecb3006b14f192`.

This is a curator-prepared English rendering of selected source field documentation, with original CODICE identifiers and cardinalities. Page references refer to the printed PDF pages. It describes the upstream XML, not an RDF mapping or the exact schema of the supplied CSV projection. The manual postdates the source records. Only field concepts relevant to the supplied source schemas are included; illustrative instance values and later extensions not represented in those schemas are omitted. Source XML cardinalities are not necessarily constraints on the projected tables. The supplied source records and target ontology remain authoritative for this task.

## Source records and their identity (§§2.2, 3.1, 3.1.1, 3.3.2 and 4; pp. 13–18, 22, 34)

PLACSP makes published information available in periodically updated Atom/XML feeds. Each entry describes an expediente (procurement record) and includes its current information; an entry identifier is an absolute URI that uniquely identifies the expediente within the collection. Several entries may refer to the same expediente and share an identifier. The manual recommends using the most recent entry based on `entry/updated`. This update timestamp indicates publication of the latest relevant information; the feed is not intended as a complete history of changes. Procurement information is encoded using reusable CODICE components based on OASIS UBL.

## Contract folder identifier (§4.2, p. 37)

- Spanish field: Número de expediente.
- Meaning: identifier that is unique for a procurement expediente with respect to its contracting authority.
- Cardinality: 1. Type: alphanumeric, maximum 50 characters.
- CODICE: `cac-place-ext:ContractFolderStatus/cbc:ContractFolderID`.

## Classification and contract type (§§4.6–4.7, pp. 46, 48–49)

**Clasificación CPV:** Common Procurement Vocabulary classifies the subject of public contracts using standardized codes. Cardinality: 0..n at project level. Type: alphanumeric, maximum 20 characters. Path: `cac-place-ext:ContractFolderStatus/cac:ProcurementProject/cac:RequiredCommodityClassification/cbc:ItemClassificationCode`. The `listURI` attribute identifies the code list: `http://contrataciondelestado.es/codice/cl/1.04/CPV2007-1.04.gc`.

**Tipo de contrato:** legal category of contract, such as works, services, supplies, public works concessions, works concessions, public service management, service concessions, public-private collaboration, special administrative contracts, private contracts, patrimonial contracts and other types. Cardinality: 0..1; required except for prior notices or cancelled procedures. Type: alphanumeric, allowed values determined by code list. Path: `cac-place-ext:ContractFolderStatus/cac:ProcurementProject/cbc:TypeCode`. The cited code list is `https://contrataciondelestado.es/codice/cl/2.04/SyndicationContractCode-2.04.gc` (as printed in v1.10; this is not a claim about the version used in every historical record).

## Lots (§§4.11.1, 4.11.4, pp. 58, 63)

**Número de lote:** identifier of a lot. Cardinality: 1; alphanumeric, maximum 50 characters. Path: `cac:ProcurementProjectLot/cbc:ID`.

**Clasificación CPV del lote:** classification of the subject of the particular lot rather than the procurement project as a whole. Path: `cac:ProcurementProjectLot/cac:ProcurementProject/cac:RequiredCommodityClassification/cbc:ItemClassificationCode`. Type: alphanumeric, maximum 20 characters; uses the CPV code list named above. No separate cardinality is stated in this field table.

## Procedure and contracting system (§§4.12–4.13, pp. 67–69)

**Tipo de procedimiento:** procedure through which contracts are awarded, including open, restricted, negotiated with or without publication, competitive dialogue, internal rules, framework-agreement-derived procedures, design contests, simplified open procedures, innovation partnerships, procedures derived from innovation partnerships, procedures based on dynamic purchasing systems, competitive procedures with negotiation, and others. Type: numeric, values from code list. Path: `cac-place-ext:ContractFolderStatus/cac:TenderingProcess/cbc:ProcedureCode`. Code list: `https://contrataciondelestado.es/codice/cl/2.07/SyndicationTenderingProcessCode-2.07.gc`.

**Sistema de contratación:** indicates whether the procurement concerns a contract proper, a framework agreement or a dynamic purchasing system. Type: numeric, values from code list. Path: `cac:TenderingProcess/cbc:ContractingSystemCode`. Code list: `http://contrataciondelestado.es/codice/cl/2.08/ContractingSystemTypeCode-2.08.gc`.

Neither of these two field tables states a cardinality.

## Contracting authority (§4.17, pp. 74–75)

The contracting authority calls the tender and is the body responsible for the expediente when the notice is published. Cardinality of the contracting-authority information: 1. Type of listed data: alphanumeric.

The following paths are relative to `cac-place-ext:ContractFolderStatus/cac-place-ext:LocatedContractingParty/`:

| Field | CODICE path |
| --- | --- |
| Authority name | `cac:Party/cac:PartyName/cbc:Name` |
| Identifier | `cac:Party/cac:PartyIdentification/cbc:ID` |
| Tax identifier (NIF) | `cac:Party/cac:PartyIdentification/cbc:ID@schemeName=NIF` |
| Address | `cac:Party/cac:PostalAddress/cbc:AddressLine` |
| Country | `cac:Party/cac:PostalAddress/cac:Country/cbc:IdentificationCode` |

The manual also describes other contact and organization attributes, omitted here. The revision history records the addition of NIF in version 1.2 and additional platform/profile identifiers in later releases. The original XML's identifier scheme and identifier value are distinct parts of the identification information.

## Award criteria (§4.33, pp. 120–121)

A criterion used in deciding the award of a contract within a procurement procedure. The selected fields are:

- Description: textual description of the award criterion. `cac:TenderingTerms/cac:AwardingTerms/cac:AwardingCriteria/cbc:Description`.
- Weight (ponderación): value assigned to satisfying that criterion in the procurement process. `cac:TenderingTerms/cac:AwardingTerms/cac:AwardingCriteria/cbc:WeightNumeric`.

For criteria that apply to the entire expediente, `cac:TenderingTerms` is located under `cac-place-ext:ContractFolderStatus`. The 2024 manual also documents lot-level criteria, an extension identified in the revision history after version 1.6; this does not establish that the earlier source records contain that extension. No cardinality is explicitly stated in this section's selected field descriptions.

## Outcome of the procedure (§4.35.1, pp. 126–127)

The procurement result can indicate award (ADJUDICADO), formalization (FORMALIZADO), no award (DESIERTO), renunciation (RENUNCIA), or discontinuation (DESISTIMIENTO). Cardinality: 1..n; required. Different lots may have different results. Type: alphanumeric, maximum 25 characters, value from code list.

Path: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cbc:ResultCode`. Code list: `http://contrataciondelestado.es/codice/cl/2.02/TenderResultCode-2.02.gc`.

## Successful tenderer (§4.35.2, pp. 129–130)

The successful tenderer is the bidder to whom the contract is awarded in the procedure. Cardinality: 0..n; required for awarded procedures or resolved procedures involving contract formalization. More than one successful tenderer can be specified, for instance for framework agreements, or different successful tenderers for different lots.

- Identifier: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:WinningParty/cac:PartyIdentification/cbc:ID`; attribute `schemeName` distinguishes `NIF` from `OTROS`. Alphanumeric, maximum 50 characters.
- Name/legal name: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:WinningParty/cac:PartyName/cbc:Name`; alphanumeric, maximum 150 characters.
- Indicator whether the successful tenderer is an SME (PYME): `cac:TenderResult/cbc:SMEAwardedIndicator`. The SME indicator was added in version 1.3 (2020). It is situated at the tender-result level in the XML.

The later additions for winner contact address and joint-venture type are outside this selection.

## Award amount (§4.35.3, p. 134)

The price offered by the successful bidder, with and without taxes. Cardinality: 0..n; distinct amounts may be stated for each successful bidder and, if there are lots, for each successful bidder per awarded lot. Type: numeric; maximum 17 integer digits and 2 decimal digits.

- Excluding taxes: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:AwardedTenderedProject/cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount`.
- Including taxes: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:AwardedTenderedProject/cac:LegalMonetaryTotal/cbc:PayableAmount`.
- Currency: the attribute `currencyID` accompanies the amount; the manual specifies `EUR` for euros.

## Number of participating bidders (§4.35.4, p. 136)

Number of participating bidders. Cardinality: 0..n; different numbers may be specified for different lots. Type: integer, maximum 5 digits. Path: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cbc:ReceivedTenderQuantity`.

## Award decision date (§4.35.5, pp. 137–138)

The section entitled Motivación describes textual reasons for awarding and the date of the decision (Fecha del acuerdo). The latter is represented by `cac:TenderResult/cbc:AwardDate`, type date. The date is distinct from contract formalization and entry into force (see next section).

## Contract information (§4.35.7, p. 141)

A procurement can result in more than one contract when there are lots or multiple successful tenderers. Cardinality: 0..n.

- Contract identifier: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:Contract/cbc:ID`.
- Date of formalization: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cac:Contract/cbc:IssueDate`.
- Entry into force date: `cac-place-ext:ContractFolderStatus/cac:TenderResult/cbc:StartDate`.

## Lot-specific results (§4.35.8, p. 143)

When a procedure has lots, information may be reported for each lot: lot number, type of result, successful tenderer, award amount excluding taxes, and number of participating bidders. Each lot-specific result uses an instance of `cac-place-ext:ContractFolderStatus/cac:TenderResult` and identifies the lot through `cbc:ProcurementProjectLotID`. The field descriptions in §§4.35.1–4.35.4 apply.
