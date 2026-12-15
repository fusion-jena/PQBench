# ePO core conceptual model — selected thematic views

Source: https://github.com/OP-TED/epo-conceptual-model/blob/v5.2.0/implementation/ePO_core/xmi_conceptual_model/ePO_core.xml
SHA-256: 9d410998aeff0274dcd08f9a0c43fb74c37fea6ceed485690196e25d5264452b

Deterministic text projection of the named UML views. Only named vocabulary elements and explicit visible associations/generalizations between them are rendered. Named association-end roles determine direction; multiplicities are the original end multiplicities, not universal OWL constraints. Graphical notes, dependencies, layout and other ePO modules are excluded. The target ontology is authoritative; this document is not a mapping recipe.

## main objects over time

Visible vocabulary elements: epo:AwardDecision, epo:AwardOutcome, epo:Contract, epo:ContractLotCompletionInformation, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:MiniCompetitionAwardOutcome, epo:PlannedProcurementPart, epo:Procedure, epo:ProcurementObject, epo:ReviewDecision, epo:ReviewRequest, epo:Tender, epo:TenderAwardOutcome, epo:TenderGroup

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AwardDecision | epo:comprisesAwardOutcome | epo:AwardOutcome | 0..* |
| epo:AwardOutcome | epo:comprisesTenderAwardOutcome | epo:TenderAwardOutcome | 0..* |
| epo:Contract | epo:hasLotReference | epo:Lot | 1..* |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:ContractLotCompletionInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ContractLotCompletionInformation | epo:concernsLotGroup | epo:LotGroup | 0..1 |
| epo:ContractLotCompletionInformation | epo:refersToContract | epo:Contract | 1 |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:MiniCompetitionAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:PlannedProcurementPart | epo:foreseesProcurementObject | epo:ProcurementObject | 0..1 |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ReviewDecision | epo:answersReviewRequest | epo:ReviewRequest | 0..* |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |
| epo:TenderAwardOutcome | epo:concernsTender | epo:Tender | 1 |
| epo:TenderGroup | epo:comprisesTender | epo:Tender | 1..* |
| epo:TenderGroup | epo:isSubmittedForLotGroup | epo:LotGroup | 1 |

## monetary value - award

Visible vocabulary elements: at-voc:currency, epo:AwardDecision, epo:AwardOutcome, epo:Contract, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:LotGroupAwardInformation, epo:MiniCompetitionAwardOutcome, epo:MonetaryValue, epo:NoticeAwardInformation, epo:Tender, epo:TenderGroup

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AwardDecision | epo:comprisesAwardOutcome | epo:AwardOutcome | 0..* |
| epo:AwardOutcome | epo:hasAwardedValue | epo:MonetaryValue | 0..1 |
| epo:AwardOutcome | epo:hasBargainPrice | epo:MonetaryValue | 0..1 |
| epo:Contract | epo:hasContractValue | epo:MonetaryValue | 0..1 |
| epo:Contract | epo:hasLotReference | epo:Lot | 1..* |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotAwardOutcome | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | epo:hasFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:LotGroupAwardInformation | epo:describesLotGroup | epo:LotGroup | 1 |
| epo:LotGroupAwardInformation | epo:hasApproximateGroupFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotGroupAwardInformation | epo:hasGroupFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:MiniCompetitionAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:NoticeAwardInformation | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasMaximumFrameworkAgreementAwardedValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasProcurementHighestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasProcurementLowestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasTotalAwardedValue | epo:MonetaryValue | 0..1 |
| epo:TenderGroup | epo:comprisesTender | epo:Tender | 1..* |
| epo:TenderGroup | epo:hasTotalValue | epo:MonetaryValue | 0..1 |
| epo:TenderGroup | epo:isSubmittedForLotGroup | epo:LotGroup | 1 |

## monetary value - competition

Visible vocabulary elements: at-voc:applicability, at-voc:currency, epo:ConcessionEstimate, epo:DesignContestRegimeTerm, epo:Lot, epo:LotGroup, epo:MonetaryValue, epo:PlannedProcurementPart, epo:Prize, epo:Procedure, epo:ProcurementElement, epo:ProcurementObject, epo:SubcontractingEstimate, epo:SubmissionStatisticalInformation, epo:Tender

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:ConcessionEstimate | epo:hasConcessionEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:ConcessionEstimate | epo:hasEstimatedBuyerConcessionRevenue | epo:MonetaryValue | 0..1 |
| epo:ConcessionEstimate | epo:hasEstimatedUserConcessionRevenue | epo:MonetaryValue | 0..1 |
| epo:DesignContestRegimeTerm | epo:definesPrize | epo:Prize | 0..* |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotGroup | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:PlannedProcurementPart | epo:foreseesProcurementObject | epo:ProcurementObject | 0..1 |
| epo:PlannedProcurementPart | subclass of | epo:ProcurementElement | — |
| epo:Prize | epo:hasPrizeValue | epo:MonetaryValue | 0..1 |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementElement | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementObject | epo:foreseesConcession | epo:ConcessionEstimate | 0..1 |
| epo:ProcurementObject | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:SubcontractingEstimate | epo:hasSubcontractingEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:SubmissionStatisticalInformation | epo:hasHighestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:SubmissionStatisticalInformation | epo:hasLowestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:foreseesConcession | epo:ConcessionEstimate | 0..1 |
| epo:Tender | epo:foreseesSubcontracting | epo:SubcontractingEstimate | 0..* |
| epo:Tender | epo:hasFinancialOfferValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |

## competition

Visible vocabulary elements: at-voc:applicability, at-voc:buyer-legal-type, at-voc:country, at-voc:main-activity, at-voc:number-threshold, at-voc:number-weight, at-voc:nuts, cccev:Constraint, cpov:ContactPoint, dct:Location, epo:Buyer, epo:ContractTerm, epo:DirectAwardTerm, epo:FrameworkAgreementTerm, epo:Lot, epo:LotGroup, epo:Mediator, epo:MonetaryValue, epo:MultipleStageProcedureTerm, epo:OpeningTerm, epo:Procedure, epo:ProcedureTerm, epo:ProcurementCriterion, epo:ProcurementElement, epo:ProcurementObject, epo:ProcurementServiceProvider, epo:SubcontractTerm, epo:SubmissionTerm, epo:Term, locn:Address, locn:Geometry, org:Organization, person:Person

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:ContactPoint | locn:address | locn:Address | 0..1 |
| dct:Location | locn:address | locn:Address | 0..1 |
| dct:Location | locn:geometry | locn:Geometry | 0..1 |
| epo:Buyer | epo:delegatesAncillaryActivitiesTo | epo:ProcurementServiceProvider | 0..* |
| epo:ContractTerm | epo:definesSpecificPlaceOfPerformance | dct:Location | 0..* |
| epo:ContractTerm | epo:definesSubcontractingTerm | epo:SubcontractTerm | 0..1 |
| epo:ContractTerm | subclass of | epo:Term | — |
| epo:DirectAwardTerm | epo:refersToPreviousProcedure | epo:Procedure | 0..1 |
| epo:DirectAwardTerm | epo:refersToPreviousProcedureLot | epo:Lot | 0..* |
| epo:DirectAwardTerm | subclass of | epo:Term | — |
| epo:FrameworkAgreementTerm | subclass of | epo:Term | — |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotGroup | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:isSubjectToTerm | epo:Term | 0..* |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:LotGroup | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:MultipleStageProcedureTerm | subclass of | epo:Term | — |
| epo:OpeningTerm | subclass of | epo:Term | — |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | epo:involvesBuyer | epo:Buyer | 0..* |
| epo:Procedure | epo:isExecutedByProcurementServiceProvider | epo:ProcurementServiceProvider | 0..1 |
| epo:Procedure | epo:isResponsibilityOfBuyer | epo:Buyer | 0..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcedureTerm | epo:definesLotGroup | epo:LotGroup | 0..* |
| epo:ProcedureTerm | epo:definesMediator | epo:Mediator | 0..1 |
| epo:ProcedureTerm | subclass of | epo:Term | — |
| epo:ProcurementCriterion | epo:hasConstraint | cccev:Constraint | 0..* |
| epo:ProcurementElement | epo:foreseesTerm | epo:Term | 0..* |
| epo:ProcurementElement | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementElement | epo:isSubjectToTerm | epo:Term | 0..* |
| epo:ProcurementElement | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:ProcurementObject | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:ProcurementServiceProvider | epo:actsOnBehalfOf | epo:Buyer | 1..* |
| epo:SubcontractTerm | subclass of | epo:Term | — |
| epo:SubmissionTerm | subclass of | epo:Term | — |
| org:Organization | cv:registeredAddress | locn:Address | 0..1 |
| org:Organization | epo:hasPrimaryContactPoint | cpov:ContactPoint | 0..1 |
| org:Organization | locn:address | locn:Address | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| person:Person | cv:registeredAddress | locn:Address | 0..1 |

## submission

Visible vocabulary elements: epo:AgentInRole, epo:Lot, epo:LotGroup, epo:MonetaryValue, epo:OfferingParty, epo:Procedure, epo:SubcontractingEstimate, epo:Subcontractor, epo:SubmissionStatisticalInformation, epo:Tender, epo:TenderGroup, epo:Tenderer, foaf:Agent, org:Organization

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AgentInRole | epo:playedBy | foaf:Agent | 1 |
| epo:LotGroup | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:OfferingParty | subclass of | epo:AgentInRole | — |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:SubcontractingEstimate | epo:hasSubcontractingEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:Subcontractor | subclass of | epo:OfferingParty | — |
| epo:SubmissionStatisticalInformation | epo:hasHighestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:SubmissionStatisticalInformation | epo:hasLowestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:foreseesSubcontracting | epo:SubcontractingEstimate | 0..* |
| epo:Tender | epo:hasFinancialOfferValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedBy | epo:Tenderer | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |
| epo:TenderGroup | epo:comprisesTender | epo:Tender | 1..* |
| epo:TenderGroup | epo:hasTotalValue | epo:MonetaryValue | 0..1 |
| epo:TenderGroup | epo:isSubmittedForLotGroup | epo:LotGroup | 1 |
| epo:Tenderer | subclass of | epo:OfferingParty | — |
| org:Organization | epo:foreseesSubcontractor | epo:Subcontractor | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| org:Organization | subclass of | foaf:Agent | — |

## award

Visible vocabulary elements: at-voc:foreign-subsidy-measure-conclusion, at-voc:international-procurement-instrument-application, at-voc:international-procurement-instrument-measure, epo:AwardDecision, epo:AwardOutcome, epo:InternationalProcurementInstrumentMeasuresInformation, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:LotGroupAwardInformation, epo:MiniCompetitionAwardOutcome, epo:MonetaryValue, epo:NoticeAwardInformation, epo:Tender, epo:TenderAwardOutcome, epo:Winner

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AwardDecision | epo:comprisesAwardOutcome | epo:AwardOutcome | 0..* |
| epo:AwardOutcome | epo:comprisesTenderAwardOutcome | epo:TenderAwardOutcome | 0..* |
| epo:AwardOutcome | epo:hasAwardedValue | epo:MonetaryValue | 0..1 |
| epo:AwardOutcome | epo:hasBargainPrice | epo:MonetaryValue | 0..1 |
| epo:InternationalProcurementInstrumentMeasuresInformation | epo:concernsLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotAwardOutcome | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | epo:hasFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:LotGroup | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:LotGroupAwardInformation | epo:describesLotGroup | epo:LotGroup | 1 |
| epo:LotGroupAwardInformation | epo:hasApproximateGroupFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotGroupAwardInformation | epo:hasGroupFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:MiniCompetitionAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:NoticeAwardInformation | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasMaximumFrameworkAgreementAwardedValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasProcurementHighestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasProcurementLowestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:NoticeAwardInformation | epo:hasTotalAwardedValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |
| epo:TenderAwardOutcome | epo:concernsTender | epo:Tender | 1 |
| epo:TenderAwardOutcome | epo:indicatesAwardToWinner | epo:Winner | 0..1 |

## procurement object hierarchy

Visible vocabulary elements: adms:Identifier, epo:Lot, epo:LotGroup, epo:PlannedProcurement, epo:PlannedProcurementPart, epo:Procedure, epo:ProcurementElement, epo:ProcurementObject, epo:Project, epo:Purpose, epo:TenderGroup

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotGroup | adms:identifier | adms:Identifier | 0..1 |
| epo:LotGroup | epo:hasInternalIdentifier | adms:Identifier | 0..* |
| epo:PlannedProcurement | subclass of | epo:ProcurementElement | — |
| epo:PlannedProcurementPart | epo:foreseesProcurementObject | epo:ProcurementObject | 0..1 |
| epo:PlannedProcurementPart | subclass of | epo:ProcurementElement | — |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementElement | adms:identifier | adms:Identifier | 1 |
| epo:ProcurementElement | epo:hasInternalIdentifier | adms:Identifier | 0..* |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:Project | adms:identifier | adms:Identifier | 0..1 |
| epo:TenderGroup | adms:identifier | adms:Identifier | 0..1 |

## procurement object relations

Visible vocabulary elements: adms:Identifier, at-voc:EU-programme, at-voc:cpv, at-voc:legal-basis, epo:AgentInRole, epo:ConcessionEstimate, epo:Fund, epo:LocalLegalBasisInformation, epo:Lot, epo:MonetaryValue, epo:PlannedProcurementPart, epo:Procedure, epo:ProcurementElement, epo:ProcurementObject, epo:Purpose, epo:Quantity, epo:StrategicProcurement, epo:Technique, epo:Term

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AgentInRole | epo:contextualisedBy | epo:ProcurementElement | 0..* |
| epo:ConcessionEstimate | epo:hasConcessionEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:ConcessionEstimate | epo:hasEstimatedBuyerConcessionRevenue | epo:MonetaryValue | 0..1 |
| epo:ConcessionEstimate | epo:hasEstimatedUserConcessionRevenue | epo:MonetaryValue | 0..1 |
| epo:Fund | adms:identifier | adms:Identifier | 0..1 |
| epo:LocalLegalBasisInformation | epo:concernsProcurementElement | epo:ProcurementElement | 1 |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:PlannedProcurementPart | epo:foreseesProcurementObject | epo:ProcurementObject | 0..1 |
| epo:PlannedProcurementPart | epo:foreseesTechnique | epo:Technique | 0..* |
| epo:PlannedProcurementPart | subclass of | epo:ProcurementElement | — |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementElement | epo:foreseesTerm | epo:Term | 0..* |
| epo:ProcurementElement | epo:hasEstimatedValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementElement | epo:hasPurpose | epo:Purpose | 0..1 |
| epo:ProcurementElement | epo:isSubjectToTerm | epo:Term | 0..* |
| epo:ProcurementObject | epo:foreseesConcession | epo:ConcessionEstimate | 0..1 |
| epo:ProcurementObject | epo:fulfillsStrategicProcurement | epo:StrategicProcurement | 0..* |
| epo:ProcurementObject | epo:hasLaunchFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:ProcurementObject | epo:isFundedBy | epo:Fund | 0..* |
| epo:ProcurementObject | epo:usesTechnique | epo:Technique | 0..* |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:Purpose | epo:hasTotalQuantity | epo:Quantity | 0..1 |

## procedure and lot relations

Visible vocabulary elements: at-voc:legal-basis, at-voc:procurement-procedure-type, epo:Buyer, epo:Contract, epo:ContractLotCompletionInformation, epo:DirectAwardTerm, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:Notice, epo:Procedure, epo:ProcurementCriteriaSummary, epo:ProcurementCriterion, epo:ProcurementObject, epo:ProcurementProcessInformation, epo:ProcurementServiceProvider, epo:ReviewRequestSummary, epo:Tender

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:Buyer | epo:delegatesAncillaryActivitiesTo | epo:ProcurementServiceProvider | 0..* |
| epo:Contract | epo:bindsBuyer | epo:Buyer | 0..* |
| epo:Contract | epo:hasLotReference | epo:Lot | 1..* |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:Contract | epo:signedByBuyer | epo:Buyer | 0..* |
| epo:ContractLotCompletionInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ContractLotCompletionInformation | epo:concernsLotGroup | epo:LotGroup | 0..1 |
| epo:ContractLotCompletionInformation | epo:refersToContract | epo:Contract | 1 |
| epo:DirectAwardTerm | epo:refersToPreviousProcedure | epo:Procedure | 0..1 |
| epo:DirectAwardTerm | epo:refersToPreviousProcedureLot | epo:Lot | 0..* |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:LotGroup | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:Notice | epo:refersToLot | epo:Lot | 0..* |
| epo:Notice | epo:refersToProcedure | epo:Procedure | 0..1 |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | epo:involvesBuyer | epo:Buyer | 0..* |
| epo:Procedure | epo:isExecutedByProcurementServiceProvider | epo:ProcurementServiceProvider | 0..1 |
| epo:Procedure | epo:isResponsibilityOfBuyer | epo:Buyer | 0..* |
| epo:Procedure | epo:specifiesProcurementCriteriaSummary | epo:ProcurementCriteriaSummary | 0..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementProcessInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ProcurementProcessInformation | epo:concernsProcedure | epo:Procedure | 0..1 |
| epo:ProcurementServiceProvider | epo:actsOnBehalfOf | epo:Buyer | 1..* |
| epo:ReviewRequestSummary | epo:concernsReviewSummaryForLot | epo:Lot | 1 |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |

## lot relations

Visible vocabulary elements: epo:Contract, epo:ContractLotCompletionInformation, epo:DirectAwardTerm, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:Notice, epo:Procedure, epo:ProcurementCriterion, epo:ProcurementElement, epo:ProcurementObject, epo:ProcurementProcessInformation, epo:ReviewRequestSummary, epo:Tender

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:Contract | epo:hasLotReference | epo:Lot | 1..* |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:ContractLotCompletionInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ContractLotCompletionInformation | epo:concernsLotGroup | epo:LotGroup | 0..1 |
| epo:ContractLotCompletionInformation | epo:refersToContract | epo:Contract | 1 |
| epo:DirectAwardTerm | epo:refersToPreviousProcedure | epo:Procedure | 0..1 |
| epo:DirectAwardTerm | epo:refersToPreviousProcedureLot | epo:Lot | 0..* |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:LotGroup | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:Notice | epo:refersToLot | epo:Lot | 0..* |
| epo:Notice | epo:refersToNotice | epo:Notice | 0..1 |
| epo:Notice | epo:refersToProcedure | epo:Procedure | 0..1 |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementElement | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:ProcurementProcessInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ProcurementProcessInformation | epo:concernsProcedure | epo:Procedure | 0..1 |
| epo:ReviewRequestSummary | epo:concernsReviewSummaryForLot | epo:Lot | 1 |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |

## agent hierarchy

Visible vocabulary elements: cpov:PublicOrganisation, epo:Business, epo:OrganisationGroup, epo:System, foaf:Agent, foaf:Person, org:Organization, org:OrganizationalUnit, person:Person

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:PublicOrganisation | subclass of | org:Organization | — |
| epo:Business | subclass of | org:Organization | — |
| epo:OrganisationGroup | subclass of | org:Organization | — |
| epo:System | subclass of | foaf:Agent | — |
| foaf:Person | subclass of | foaf:Agent | — |
| org:Organization | subclass of | foaf:Agent | — |
| org:OrganizationalUnit | subclass of | org:Organization | — |
| person:Person | subclass of | foaf:Person | — |

## agent relations

Visible vocabulary elements: adms:Identifier, at-voc:country, at-voc:economic-operator-size, at-voc:main-activity, cpov:ContactPoint, cpov:PublicOrganisation, cv:Channel, epo:AgentInRole, epo:Business, epo:Certificate, epo:OfferingParty, epo:OrganisationGroup, epo:ProcurementElement, epo:Subcontractor, epo:System, foaf:Agent, foaf:Person, org:Organization, org:OrganizationalUnit, person:Person

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:PublicOrganisation | subclass of | org:Organization | — |
| cv:Channel | epo:hasEndpointIdentifier | adms:Identifier | 0..* |
| epo:AgentInRole | epo:contextualisedBy | epo:ProcurementElement | 0..* |
| epo:AgentInRole | epo:exposesChannel | cv:Channel | 0..* |
| epo:AgentInRole | epo:hasContactPointInRole | cpov:ContactPoint | 0..* |
| epo:AgentInRole | epo:playedBy | foaf:Agent | 1 |
| epo:Business | epo:hasBeneficialOwner | person:Person | 0..* |
| epo:Business | subclass of | org:Organization | — |
| epo:OfferingParty | subclass of | epo:AgentInRole | — |
| epo:OrganisationGroup | epo:hasMember | org:Organization | 1..* |
| epo:OrganisationGroup | epo:leadBy | org:Organization | 0..1 |
| epo:OrganisationGroup | subclass of | org:Organization | — |
| epo:ProcurementElement | adms:identifier | adms:Identifier | 1 |
| epo:ProcurementElement | epo:hasInternalIdentifier | adms:Identifier | 0..* |
| epo:ProcurementElement | epo:usesChannel | cv:Channel | 0..* |
| epo:Subcontractor | subclass of | epo:OfferingParty | — |
| epo:System | epo:isOwnedByAgent | foaf:Agent | 0..1 |
| epo:System | subclass of | foaf:Agent | — |
| foaf:Agent | adms:identifier | adms:Identifier | 0..* |
| foaf:Agent | epo:hasCertification | epo:Certificate | 0..* |
| foaf:Agent | epo:ownsSystem | epo:System | 0..* |
| foaf:Person | subclass of | foaf:Agent | — |
| org:Organization | epo:exposesChannel | cv:Channel | 0..* |
| org:Organization | epo:foreseesSubcontractor | epo:Subcontractor | 0..* |
| org:Organization | epo:hasLegalIdentifier | adms:Identifier | 0..* |
| org:Organization | epo:hasPrimaryContactPoint | cpov:ContactPoint | 0..1 |
| org:Organization | epo:hasTaxIdentifier | adms:Identifier | 0..* |
| org:Organization | org:hasUnit | org:OrganizationalUnit | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| org:Organization | subclass of | foaf:Agent | — |
| org:OrganizationalUnit | subclass of | org:Organization | — |
| person:Person | epo:isBeneficialOwnerOf | epo:Business | 0..* |
| person:Person | subclass of | foaf:Person | — |

## role hierarchy

Visible vocabulary elements: epo:AcquiringCentralPurchasingBody, epo:AcquiringParty, epo:AgentInRole, epo:AuxiliaryParty, epo:Awarder, epo:AwardingCentralPurchasingBody, epo:BudgetProvider, epo:Buyer, epo:Candidate, epo:CatalogueProvider, epo:CatalogueReceiver, epo:CentralPurchasingBody, epo:Certifier, epo:Contractor, epo:EmploymentInformationProvider, epo:EnvironmentalProtectionInformationProvider, epo:JuryMember, epo:LeadBuyer, epo:Mediator, epo:OfferIssuer, epo:OfferingParty, epo:OfflineAccessProvider, epo:ParticipationRequestProcessor, epo:ParticipationRequestReceiver, epo:PaymentExecutor, epo:ProcurementProcedureInformationProvider, epo:ProcurementServiceProvider, epo:ReliedUponEntity, epo:ReviewProcedureInformationProvider, epo:ReviewRequester, epo:Reviewer, epo:Subcontractor, epo:TaxInformationProvider, epo:TenderProcessor, epo:TenderReceiver, epo:Tenderer, epo:UniqueResponsibleOfTheProcurement, epo:Winner

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AcquiringCentralPurchasingBody | subclass of | epo:CentralPurchasingBody | — |
| epo:AcquiringParty | subclass of | epo:AgentInRole | — |
| epo:AuxiliaryParty | subclass of | epo:AgentInRole | — |
| epo:Awarder | subclass of | epo:AcquiringParty | — |
| epo:AwardingCentralPurchasingBody | subclass of | epo:CentralPurchasingBody | — |
| epo:BudgetProvider | subclass of | epo:AcquiringParty | — |
| epo:Buyer | subclass of | epo:AcquiringParty | — |
| epo:Candidate | subclass of | epo:OfferingParty | — |
| epo:CatalogueProvider | subclass of | epo:OfferingParty | — |
| epo:CatalogueReceiver | subclass of | epo:AcquiringParty | — |
| epo:CentralPurchasingBody | subclass of | epo:Buyer | — |
| epo:Certifier | subclass of | epo:AuxiliaryParty | — |
| epo:Contractor | subclass of | epo:OfferingParty | — |
| epo:EmploymentInformationProvider | subclass of | epo:AuxiliaryParty | — |
| epo:EnvironmentalProtectionInformationProvider | subclass of | epo:AuxiliaryParty | — |
| epo:JuryMember | subclass of | epo:AcquiringParty | — |
| epo:LeadBuyer | subclass of | epo:Buyer | — |
| epo:Mediator | subclass of | epo:AcquiringParty | — |
| epo:OfferIssuer | subclass of | epo:OfferingParty | — |
| epo:OfferingParty | subclass of | epo:AgentInRole | — |
| epo:OfflineAccessProvider | subclass of | epo:AcquiringParty | — |
| epo:ParticipationRequestProcessor | subclass of | epo:AcquiringParty | — |
| epo:ParticipationRequestReceiver | subclass of | epo:AcquiringParty | — |
| epo:PaymentExecutor | subclass of | epo:AcquiringParty | — |
| epo:ProcurementProcedureInformationProvider | subclass of | epo:AcquiringParty | — |
| epo:ProcurementServiceProvider | subclass of | epo:AcquiringParty | — |
| epo:ReliedUponEntity | subclass of | epo:OfferingParty | — |
| epo:ReviewProcedureInformationProvider | subclass of | epo:AcquiringParty | — |
| epo:ReviewRequester | subclass of | epo:OfferingParty | — |
| epo:Reviewer | subclass of | epo:AcquiringParty | — |
| epo:Subcontractor | subclass of | epo:OfferingParty | — |
| epo:TaxInformationProvider | subclass of | epo:AuxiliaryParty | — |
| epo:TenderProcessor | subclass of | epo:AcquiringParty | — |
| epo:TenderReceiver | subclass of | epo:AcquiringParty | — |
| epo:Tenderer | subclass of | epo:OfferingParty | — |
| epo:UniqueResponsibleOfTheProcurement | subclass of | epo:AcquiringParty | — |
| epo:Winner | subclass of | epo:OfferingParty | — |

## role relations

Visible vocabulary elements: adms:Identifier, at-voc:country, at-voc:nuts, cpov:ContactPoint, cv:Channel, epo:AcquiringParty, epo:AgentInRole, epo:AuxiliaryParty, epo:OfferingParty, epo:OrganisationGroup, epo:ProcurementElement, foaf:Agent, locn:Address, org:Organization

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:ContactPoint | locn:address | locn:Address | 0..1 |
| cv:Channel | epo:hasEndpointIdentifier | adms:Identifier | 0..* |
| epo:AcquiringParty | subclass of | epo:AgentInRole | — |
| epo:AgentInRole | epo:contextualisedBy | epo:ProcurementElement | 0..* |
| epo:AgentInRole | epo:exposesChannel | cv:Channel | 0..* |
| epo:AgentInRole | epo:hasContactPointInRole | cpov:ContactPoint | 0..* |
| epo:AgentInRole | epo:playedBy | foaf:Agent | 1 |
| epo:AuxiliaryParty | subclass of | epo:AgentInRole | — |
| epo:OfferingParty | subclass of | epo:AgentInRole | — |
| epo:OrganisationGroup | epo:hasMember | org:Organization | 1..* |
| epo:OrganisationGroup | epo:leadBy | org:Organization | 0..1 |
| epo:OrganisationGroup | subclass of | org:Organization | — |
| epo:ProcurementElement | adms:identifier | adms:Identifier | 1 |
| epo:ProcurementElement | epo:hasInternalIdentifier | adms:Identifier | 0..* |
| epo:ProcurementElement | epo:usesChannel | cv:Channel | 0..* |
| org:Organization | cv:registeredAddress | locn:Address | 0..1 |
| org:Organization | epo:exposesChannel | cv:Channel | 0..* |
| org:Organization | epo:hasPrimaryContactPoint | cpov:ContactPoint | 0..1 |
| org:Organization | locn:address | locn:Address | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| org:Organization | subclass of | foaf:Agent | — |

## role playing on the seller side

Visible vocabulary elements: cpov:PublicOrganisation, epo:AgentInRole, epo:Business, epo:Candidate, epo:CatalogueProvider, epo:Contractor, epo:Offer, epo:OfferIssuer, epo:OfferingParty, epo:OrganisationGroup, epo:Subcontractor, epo:Tenderer, epo:Winner, foaf:Agent, org:Organization

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:PublicOrganisation | subclass of | org:Organization | — |
| epo:AgentInRole | epo:playedBy | foaf:Agent | 1 |
| epo:Business | subclass of | org:Organization | — |
| epo:Candidate | subclass of | epo:OfferingParty | — |
| epo:CatalogueProvider | subclass of | epo:OfferingParty | — |
| epo:Contractor | epo:foreseesSubcontractor | epo:Subcontractor | 0..1 |
| epo:Contractor | epo:hasSubcontractor | epo:Subcontractor | 0..1 |
| epo:Contractor | subclass of | epo:OfferingParty | — |
| epo:OfferIssuer | epo:distributesOffer | epo:Offer | 0..* |
| epo:OfferIssuer | subclass of | epo:OfferingParty | — |
| epo:OfferingParty | subclass of | epo:AgentInRole | — |
| epo:OrganisationGroup | epo:hasMember | org:Organization | 1..* |
| epo:OrganisationGroup | epo:leadBy | org:Organization | 0..1 |
| epo:OrganisationGroup | subclass of | org:Organization | — |
| epo:Subcontractor | subclass of | epo:OfferingParty | — |
| epo:Tenderer | subclass of | epo:OfferingParty | — |
| epo:Winner | subclass of | epo:OfferingParty | — |
| org:Organization | epo:foreseesSubcontractor | epo:Subcontractor | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| org:Organization | subclass of | foaf:Agent | — |

## role playing on buyer side

Visible vocabulary elements: at-voc:buyer-legal-type, at-voc:main-activity, at-voc:review-body-type, cpov:PublicOrganisation, epo:AcquiringCentralPurchasingBody, epo:AcquiringParty, epo:AgentInRole, epo:AwardingCentralPurchasingBody, epo:Buyer, epo:CentralPurchasingBody, epo:JuryMember, epo:OrganisationGroup, epo:Procedure, epo:ProcurementServiceProvider, epo:Reviewer, foaf:Agent, foaf:Person, org:Organization, person:Person

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:PublicOrganisation | subclass of | org:Organization | — |
| epo:AcquiringCentralPurchasingBody | subclass of | epo:CentralPurchasingBody | — |
| epo:AcquiringParty | subclass of | epo:AgentInRole | — |
| epo:AgentInRole | epo:playedBy | foaf:Agent | 1 |
| epo:AwardingCentralPurchasingBody | subclass of | epo:CentralPurchasingBody | — |
| epo:Buyer | epo:delegatesAncillaryActivitiesTo | epo:ProcurementServiceProvider | 0..* |
| epo:Buyer | subclass of | epo:AcquiringParty | — |
| epo:CentralPurchasingBody | subclass of | epo:Buyer | — |
| epo:JuryMember | epo:playedBy | person:Person | 0..1 |
| epo:JuryMember | subclass of | epo:AcquiringParty | — |
| epo:OrganisationGroup | epo:hasMember | org:Organization | 1..* |
| epo:OrganisationGroup | epo:leadBy | org:Organization | 0..1 |
| epo:OrganisationGroup | subclass of | org:Organization | — |
| epo:Procedure | epo:involvesBuyer | epo:Buyer | 0..* |
| epo:Procedure | epo:isExecutedByProcurementServiceProvider | epo:ProcurementServiceProvider | 0..1 |
| epo:Procedure | epo:isResponsibilityOfBuyer | epo:Buyer | 0..* |
| epo:ProcurementServiceProvider | epo:actsOnBehalfOf | epo:Buyer | 1..* |
| epo:ProcurementServiceProvider | subclass of | epo:AcquiringParty | — |
| epo:Reviewer | subclass of | epo:AcquiringParty | — |
| foaf:Person | subclass of | foaf:Agent | — |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| org:Organization | subclass of | foaf:Agent | — |
| person:Person | subclass of | foaf:Person | — |

## location

Visible vocabulary elements: adms:Identifier, at-voc:country, at-voc:nuts, cpov:ContactPoint, dct:Location, epo:ContractTerm, locn:Address, locn:Geometry, org:Organization, person:Person

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cpov:ContactPoint | locn:address | locn:Address | 0..1 |
| dct:Location | adms:identifier | adms:Identifier | 0..1 |
| dct:Location | locn:address | locn:Address | 0..1 |
| dct:Location | locn:geographicIdentifier | adms:Identifier | 0..1 |
| dct:Location | locn:geometry | locn:Geometry | 0..1 |
| epo:ContractTerm | epo:definesSpecificPlaceOfPerformance | dct:Location | 0..* |
| locn:Address | locn:addressID | adms:Identifier | 0..1 |
| org:Organization | cv:registeredAddress | locn:Address | 0..1 |
| org:Organization | epo:hasLegalIdentifier | adms:Identifier | 0..* |
| org:Organization | epo:hasPrimaryContactPoint | cpov:ContactPoint | 0..1 |
| org:Organization | epo:hasTaxIdentifier | adms:Identifier | 0..* |
| org:Organization | locn:address | locn:Address | 0..* |
| org:Organization | org:subOrganizationOf | org:Organization | 0..* |
| person:Person | cv:registeredAddress | locn:Address | 0..1 |

## procurement criterion

Visible vocabulary elements: adms:Identifier, at-voc:access-rights, at-voc:award-criterion-type, at-voc:criterion, at-voc:exclusion-ground, at-voc:number-fixed, at-voc:number-threshold, at-voc:number-weight, at-voc:reserved-procurement, at-voc:selection-criterion, cccev:Constraint, cccev:Criterion, cccev:Evidence, cccev:InformationConcept, cccev:InformationRequirement, cccev:Requirement, epo:AwardCriterion, epo:ExclusionGround, epo:LotGroup, epo:ParticipationCondition, epo:ProcurementCriterion, epo:ProcurementElement, epo:QualificationCriterion, epo:SelectionCriterion, epo:Tenderer

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cccev:Constraint | cccev:constrains | cccev:InformationConcept | 0..* |
| cccev:Constraint | subclass of | cccev:Requirement | — |
| cccev:Criterion | subclass of | cccev:Requirement | — |
| cccev:Evidence | adms:identifier | adms:Identifier | 0..1 |
| cccev:Evidence | cccev:supportsConcept | cccev:InformationConcept | 0..* |
| cccev:Evidence | cccev:supportsRequirement | cccev:Requirement | 0..* |
| cccev:InformationConcept | adms:identifier | adms:Identifier | 0..1 |
| cccev:InformationRequirement | epo:hasConstraint | cccev:Constraint | 0..* |
| cccev:InformationRequirement | subclass of | cccev:Requirement | — |
| cccev:Requirement | adms:identifier | adms:Identifier | 0..1 |
| cccev:Requirement | cccev:hasConcept | cccev:InformationConcept | 0..* |
| cccev:Requirement | cccev:hasRequirement | cccev:Requirement | 0..* |
| epo:AwardCriterion | subclass of | epo:ProcurementCriterion | — |
| epo:ExclusionGround | subclass of | epo:QualificationCriterion | — |
| epo:LotGroup | epo:hasInternalIdentifier | adms:Identifier | 0..* |
| epo:LotGroup | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:ParticipationCondition | subclass of | epo:ProcurementCriterion | — |
| epo:ProcurementCriterion | epo:hasConstraint | cccev:Constraint | 0..* |
| epo:ProcurementCriterion | subclass of | cccev:Criterion | — |
| epo:ProcurementElement | adms:identifier | adms:Identifier | 1 |
| epo:ProcurementElement | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:QualificationCriterion | epo:includesNationalCriterion | epo:QualificationCriterion | 0..* |
| epo:QualificationCriterion | subclass of | epo:ProcurementCriterion | — |
| epo:SelectionCriterion | subclass of | epo:QualificationCriterion | — |
| epo:Tenderer | epo:substantiatesExclusionGround | epo:ExclusionGround | 0..1 |

## procurement criteria summary

Visible vocabulary elements: at-voc:award-criterion-type, at-voc:exclusion-ground, at-voc:number-fixed, at-voc:reserved-procurement, at-voc:selection-criterion, cccev:Requirement, epo:AwardCriteriaSummary, epo:AwardCriterion, epo:EconomicStandingSummary, epo:ExclusionGround, epo:ExclusionGroundsSummary, epo:Lot, epo:LotGroup, epo:ParticipationCondition, epo:ParticipationConditionsSummary, epo:Procedure, epo:ProcurementCriteriaSummary, epo:ProcurementCriterion, epo:ProcurementElement, epo:ProcurementObject, epo:ProfessionalSuitabilitySummary, epo:QualificationCriteriaSummary, epo:QualificationCriterion, epo:SelectionCriteriaSummary, epo:SelectionCriterion, epo:TechnicalAbilitySummary

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| cccev:Requirement | cccev:hasRequirement | cccev:Requirement | 0..* |
| epo:AwardCriteriaSummary | subclass of | epo:ProcurementCriteriaSummary | — |
| epo:AwardCriterion | subclass of | epo:ProcurementCriterion | — |
| epo:EconomicStandingSummary | subclass of | epo:SelectionCriteriaSummary | — |
| epo:ExclusionGround | subclass of | epo:QualificationCriterion | — |
| epo:ExclusionGroundsSummary | subclass of | epo:QualificationCriteriaSummary | — |
| epo:Lot | subclass of | epo:ProcurementObject | — |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:LotGroup | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:ParticipationCondition | subclass of | epo:ProcurementCriterion | — |
| epo:ParticipationConditionsSummary | subclass of | epo:ProcurementCriteriaSummary | — |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Procedure | epo:specifiesProcurementCriteriaSummary | epo:ProcurementCriteriaSummary | 0..* |
| epo:Procedure | subclass of | epo:ProcurementObject | — |
| epo:ProcurementCriteriaSummary | subclass of | cccev:Requirement | — |
| epo:ProcurementElement | epo:specifiesProcurementCriterion | epo:ProcurementCriterion | 0..* |
| epo:ProcurementObject | subclass of | epo:ProcurementElement | — |
| epo:ProfessionalSuitabilitySummary | subclass of | epo:SelectionCriteriaSummary | — |
| epo:QualificationCriteriaSummary | subclass of | epo:ProcurementCriteriaSummary | — |
| epo:QualificationCriterion | epo:includesNationalCriterion | epo:QualificationCriterion | 0..* |
| epo:QualificationCriterion | subclass of | epo:ProcurementCriterion | — |
| epo:SelectionCriteriaSummary | subclass of | epo:QualificationCriteriaSummary | — |
| epo:SelectionCriterion | subclass of | epo:QualificationCriterion | — |
| epo:TechnicalAbilitySummary | subclass of | epo:SelectionCriteriaSummary | — |

## award decision outcome relations

Visible vocabulary elements: at-voc:non-award-justification, at-voc:winner-selection-status, epo:AwardDecision, epo:AwardOutcome, epo:DirectContract, epo:Lot, epo:LotAwardOutcome, epo:LotGroup, epo:Procedure, epo:Tender, epo:TenderAwardOutcome, epo:TenderGroup, epo:Tenderer, epo:UniqueResponsibleOfTheProcurement, epo:Winner

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AwardDecision | epo:comprisesAwardOutcome | epo:AwardOutcome | 0..* |
| epo:AwardOutcome | epo:comprisesTenderAwardOutcome | epo:TenderAwardOutcome | 0..* |
| epo:DirectContract | epo:resultsFromLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:LotAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:LotGroup | epo:setsGroupingContextForLot | epo:Lot | 1..* |
| epo:Procedure | epo:hasProcurementScopeDividedIntoLot | epo:Lot | 1..* |
| epo:Tender | epo:isSubjectToGrouping | epo:LotGroup | 0..1 |
| epo:Tender | epo:isSubmittedBy | epo:Tenderer | 0..1 |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |
| epo:TenderAwardOutcome | epo:concernsTender | epo:Tender | 1 |
| epo:TenderAwardOutcome | epo:indicatesAwardToWinner | epo:Winner | 0..1 |
| epo:TenderGroup | epo:comprisesTender | epo:Tender | 1..* |
| epo:TenderGroup | epo:isSubmittedForLotGroup | epo:LotGroup | 1 |
| epo:UniqueResponsibleOfTheProcurement | epo:signsAwardDecision | epo:AwardDecision | 0..* |

## award decision

Visible vocabulary elements: at-voc:non-award-justification, at-voc:winner-selection-status, epo:AwardDecision, epo:AwardOutcome, epo:LotAwardOutcome, epo:MiniCompetitionAwardOutcome, epo:MonetaryValue, epo:SubmissionStatisticalInformation, epo:TenderAwardOutcome, epo:UniqueResponsibleOfTheProcurement

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:AwardDecision | epo:comprisesAwardOutcome | epo:AwardOutcome | 0..* |
| epo:AwardOutcome | epo:comprisesTenderAwardOutcome | epo:TenderAwardOutcome | 0..* |
| epo:AwardOutcome | epo:hasAwardedValue | epo:MonetaryValue | 0..1 |
| epo:AwardOutcome | epo:hasBargainPrice | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | epo:hasFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:MiniCompetitionAwardOutcome | subclass of | epo:AwardOutcome | — |
| epo:SubmissionStatisticalInformation | epo:hasHighestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:SubmissionStatisticalInformation | epo:hasLowestReceivedTenderValue | epo:MonetaryValue | 0..1 |
| epo:SubmissionStatisticalInformation | epo:summarisesInformationForAwardOutcome | epo:AwardOutcome | 1 |
| epo:UniqueResponsibleOfTheProcurement | epo:signsAwardDecision | epo:AwardDecision | 0..* |

## contract

Visible vocabulary elements: adms:Identifier, at-voc:EU-programme, at-voc:cpv, epo:Buyer, epo:ConcessionContract, epo:Contract, epo:ContractLotCompletionInformation, epo:Contractor, epo:DirectContract, epo:Document, epo:FrameworkAgreement, epo:Fund, epo:Lot, epo:LotAwardOutcome, epo:PurchaseContract, epo:Purpose, epo:Tender

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:ConcessionContract | epo:resultsFromLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:ConcessionContract | subclass of | epo:Contract | — |
| epo:Contract | epo:bindsBuyer | epo:Buyer | 0..* |
| epo:Contract | epo:bindsContractor | epo:Contractor | 0..* |
| epo:Contract | epo:hasLotReference | epo:Lot | 1..* |
| epo:Contract | epo:hasPurpose | epo:Purpose | 0..1 |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:Contract | epo:isFundedBy | epo:Fund | 0..* |
| epo:Contract | epo:signedByBuyer | epo:Buyer | 0..* |
| epo:Contract | epo:signedByContractor | epo:Contractor | 0..* |
| epo:Contract | subclass of | epo:Document | — |
| epo:ContractLotCompletionInformation | epo:concernsLot | epo:Lot | 0..1 |
| epo:ContractLotCompletionInformation | epo:refersToContract | epo:Contract | 1 |
| epo:DirectContract | epo:resultsFromLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:DirectContract | subclass of | epo:Contract | — |
| epo:Document | adms:identifier | adms:Identifier | 0..* |
| epo:Document | epo:associatedWith | epo:Document | 0..* |
| epo:Document | epo:hasElectronicDigest | epo:Document | 0..* |
| epo:Document | epo:hasUUID | adms:Identifier | 0..1 |
| epo:Document | epo:refersToPrevious | epo:Document | 0..* |
| epo:FrameworkAgreement | epo:resultsFromLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:FrameworkAgreement | subclass of | epo:Contract | — |
| epo:Fund | adms:identifier | adms:Identifier | 0..1 |
| epo:LotAwardOutcome | epo:concernsLot | epo:Lot | 1 |
| epo:PurchaseContract | epo:followsRulesSetBy | epo:FrameworkAgreement | 0..1 |
| epo:PurchaseContract | subclass of | epo:Contract | — |
| epo:Tender | epo:isSubmittedForLot | epo:Lot | 1 |
| epo:Tender | subclass of | epo:Document | — |

## contract monetary values

Visible vocabulary elements: epo:Contract, epo:ContractLotCompletionInformation, epo:FrameworkAgreement, epo:LotAwardOutcome, epo:MonetaryValue, epo:Tender

| Source | Relationship | Target | Target multiplicity |
| --- | --- | --- | --- |
| epo:Contract | epo:hasContractValue | epo:MonetaryValue | 0..1 |
| epo:Contract | epo:includesTender | epo:Tender | 0..* |
| epo:ContractLotCompletionInformation | epo:providesContractTotalPaymentValue | epo:MonetaryValue | 0..1 |
| epo:ContractLotCompletionInformation | epo:providesContractTotalPenaltyValue | epo:MonetaryValue | 0..1 |
| epo:ContractLotCompletionInformation | epo:refersToContract | epo:Contract | 1 |
| epo:FrameworkAgreement | epo:resultsFromLotAwardOutcome | epo:LotAwardOutcome | 0..* |
| epo:FrameworkAgreement | subclass of | epo:Contract | — |
| epo:LotAwardOutcome | epo:hasApproximateFrameworkAgreementValue | epo:MonetaryValue | 0..1 |
| epo:LotAwardOutcome | epo:hasFrameworkAgreementMaximumValue | epo:MonetaryValue | 0..1 |
| epo:Tender | epo:hasFinancialOfferValue | epo:MonetaryValue | 0..1 |
