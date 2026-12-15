"""Distinct entity-anchored CM2 witnesses, independent of reference RDF.

Reuse the audited occurrence relationship witnesses and all recoverable
cell alternatives. A value's RDF endpoint must be an isolated source
identity anchor or connected to it by a supported identity-context path.
No arbitrary reachability, new entity identities or predicate matching.
"""
from collections import defaultdict, Counter, deque
from decimal import Decimal
from pathlib import Path
import re

from kgc_eval.evaluation.source_identity import records, inventory, key_for, require
from kgc_eval.evaluation.combined_completeness import validate_policy, attachment_path
from kgc_eval.evaluation.information_units import original_lineage
from kgc_eval.evaluation.assertion_trace import trace, audit
from kgc_eval.evaluation.relationship_paths import WitnessGraph
from kgc_eval.evaluation.cell_coverage import evaluate_cells

POLICY = "distinct-source-owner-units-v1"
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def canonical_source(value, numeric):
    if not numeric:
        return ("lexical", value)
    require(bool(NUMBER.fullmatch(value)), "Invalid declared numeric source value")
    d = Decimal(value)
    require(d.is_finite(), "Nonfinite declared numeric source value")
    if d == 0:
        return ("numeric", "0")
    # Avoid Decimal.normalize()'s context-dependent rounding.
    sign, digits, exponent = d.as_tuple()
    while digits[-1] == 0:
        digits = digits[:-1]
        exponent += 1
    return ("numeric", str(Decimal((sign,digits,exponent))))


def source_units(spec, requirements, policy, raw, keys):
    """Enumerate the complete distinct source inventory before inspecting RDF."""
    roles, required = validate_policy(spec, requirements, policy, raw)
    rels = {(r.source,r.column):r for r in policy.relationships}
    attachment = {}
    for rel in policy.relationships:
        if rel.kind == "attachment":
            require(rel.source not in attachment and rel.source not in policy.value_owner_by_table,
                    "Ambiguous attachment owner")
            attachment[rel.source] = rel
    qualified = {t+"."+c:(t,c) for t,c in required}
    require(set(policy.value_owner_overrides) <= qualified.keys()
            and set(policy.numeric_value_fields) <= qualified.keys(),
            "Ownership or normalization refers to nonrequired field")
    units = defaultdict(list)
    invalid = []
    for table,column in sorted(required):
        ref = table+"."+column
        rel = rels.get((table,column))
        relation = rel is not None and rel.kind == "entity"
        role_id = (rel.owner if relation else policy.value_owner_overrides.get(
            ref,policy.value_owner_by_table.get(table)))
        if table in attachment:
            require(not relation and role_id is None, "Conflicting attachment ownership")
        else:
            require(role_id in roles and table in roles[role_id].tables,
                    "No declared source owner for "+ref)
        require(not relation or (ref not in policy.value_owner_overrides
                                 and ref not in policy.numeric_value_fields),
                "Relationship cannot have value ownership/normalization override")
        for number,row in enumerate(raw[table][1],1):
            value = row[column]
            if not value:
                continue
            if table in attachment:
                link = attachment[table]
                owner = (link.target,(row[link.column],))
            else:
                owner = key_for(roles[role_id],row)
            target = (rel.target,(value,)) if relation else canonical_source(
                value,ref in policy.numeric_value_fields)
            unit = (table,column,owner,"relationship" if relation else "value",target)
            occurrence = (table,number,column)
            units[unit].append(occurrence)
            if owner not in keys or (relation and target not in keys):
                invalid.append({"unit":unit,"occurrence":occurrence,"reason":"source_identity_outside_inventory"})
    return units, attachment, invalid


class AnchorSearch:
    def __init__(self,wg,attachment):
        self.wg=wg
        self.attachment=attachment
        self.cache={}

    def find(self,owner,endpoint,table,number,limit=25000):
        """Only identity-preserving joins and explicit attachment edges."""
        key=(owner,endpoint,table,number)
        if key in self.cache:
            return self.cache[key]
        wg=self.wg
        starts={iri for iri in wg.anchors.get(owner,()) if wg.by_iri.get(iri)=={owner}}
        if endpoint in starts:
            result=([],None)
        elif not starts or wg.by_iri.get(endpoint)!={owner}:
            result=(None,"unresolved_or_wrong_value_anchor")
        elif table in self.attachment:
            rel=self.attachment[table]
            path=attachment_path(wg,table,number,rel.column,owner,supporting_iri=endpoint)
            result=(path,None if path is not None else "no_supported_attachment")
        else:
            todo=deque((iri,[]) for iri in sorted(starts))
            seen=set(starts)
            result=(None,"no_supported_value_path")
            while todo:
                iri,path=todo.popleft()
                if iri==endpoint:
                    result=(path,None)
                    break
                for edge,other in wg.incident.get(iri,()):
                    if other.iri in seen or wg.by_iri.get(other.iri)!={owner}:
                        continue
                    here=edge.left if edge.left.iri==iri else edge.right
                    if not wg.same_context(here,other,owner):
                        continue
                    if len(seen)>=limit:
                        self.cache[key]=(None,"search_limit")
                        return self.cache[key]
                    seen.add(other.iri)
                    todo.append((other.iri,path+[{"event":edge.index,"from":iri,"to":other.iri}]))
        self.cache[key]=result
        return result


def evaluate_anchored(spec,requirements,policy,sources,ir,graph,correspondence,*,
                      supporting=(),prepared=None,cells=None,combined=None,
                      population_complete=False):
    from kgc_eval.evaluation.combined_completeness import evaluate_combined
    sources=[Path(p) for p in sources]
    prepared=prepared or {}
    raw={p.name:records(p) for p in sources}
    require(bool(sources) and len(raw)==len(sources)
            and all(p.parent==sources[0].parent for p in sources),"Distinct CM2 source layout")
    keys=inventory(spec,sources[0].parent)
    units,attachment,invalid=source_units(spec,requirements,policy,raw,keys)
    if cells is None:
        fields={(r.source,r.column) for r in requirements.references}
        cells=evaluate_cells(sources,ir,graph,required_fields=fields,prepared=prepared,
                             retain_alternatives=True)
    require("witness_candidates" in cells,"All cell witness alternatives required")
    if combined is None:
        combined=evaluate_combined(spec,requirements,policy,sources,ir,graph,
                    correspondence,supporting=supporting,prepared=prepared,cells=cells)
    events=trace(ir)
    check=audit(events,graph)
    require(check["support_sets_equal"],"Assertion replay differs from materialized graph")
    lineage=original_lineage(ir,raw,prepared)
    wg=WitnessGraph(events,lineage,{r.id:r for r in spec.roles},correspondence,
                    prepared,context_edges=supporting,original_sources=raw)
    search=AnchorSearch(wg,attachment)
    candidates={(w["source"],w["record"],w["column"]):w["candidates"]
                for w in cells["witness_candidates"]}
    relations={(w["source"],w["record"],w["column"]):w for w in combined["witnesses"]
               if w["kind"]=="relationship"}
    reasons={(w["source"],w["record"],w["column"]):w["reason"] for w in combined["unconfirmed"]}
    witnessed,unconfirmed=[],[]
    groups=defaultdict(lambda:{"required":0,"witnessed":0})
    invalid_units={item["unit"] for item in invalid}
    for unit,occurrences in sorted(units.items()):
        table,column,owner,kind,value=unit
        groups[(table,column)]["required"]+=1
        evidence=None
        blockers=set()
        if unit in invalid_units:
            blockers.add("source_identity_outside_inventory")
        else:
            for occurrence in occurrences:
                _,number,_=occurrence
                if kind=="relationship":
                    if occurrence in relations:
                        evidence={"occurrence":occurrence,"relationship":relations[occurrence]}
                        break
                    blockers.add(reasons.get(occurrence,"no_supported_path"))
                    continue
                choices=candidates.get(occurrence,[])
                if not choices:
                    blockers.add("no_recoverable_value")
                for hit in choices:
                    path,reason=search.find(owner,hit["endpoint"],table,number)
                    if path is None:
                        blockers.add(reason)
                        continue
                    key_path=None
                    if "key_endpoint" in hit:
                        key_path,reason=search.find(owner,hit["key_endpoint"],table,number)
                        if key_path is None:
                            blockers.add(reason)
                            continue
                    evidence={"occurrence":occurrence,"value_witness":hit,
                              "anchor_path":path,"key_anchor_path":key_path}
                    break
                if evidence is not None:
                    break
        entry={"unit":unit,"occurrence_count":len(occurrences)}
        if evidence is not None:
            witnessed.append({**entry,**evidence})
            groups[(table,column)]["witnessed"]+=1
        else:
            unconfirmed.append({**entry,"reasons":sorted(blockers)})
    n=len(units)
    require(sum(len(occ) for occ in units.values())==combined["required_units"],
            "Distinct inventory must account for every required occurrence")
    per=[{"source":t,"column":c,**v,"score":v["witnessed"]/v["required"]}
         for (t,c),v in sorted(groups.items())]
    counts=Counter(reason for item in unconfirmed for reason in item["reasons"])
    complete=population_complete and not invalid and not counts["search_limit"]
    return {"policy":POLICY,"status":("computed" if complete else "partial") if n else "undefined",
            "required_units":n,"required_occurrences":combined["required_units"],
            "witnessed_units":len(witnessed),"unconfirmed_units":len(unconfirmed),
            "micro":len(witnessed)/n if n else None,
            "macro":sum(x["score"] for x in per)/len(per) if per else None,
            "per_reference":per,"witnesses":witnessed,"unconfirmed":unconfirmed,
            "unconfirmed_reasons":dict(sorted(counts.items())),
            "invalid_source_obligations":invalid,"audit":check,
            "population_coverage_complete_under_policy":population_complete,
            "operational_coverage_complete":complete,
            "limitations":[
                "Distinct owner/reference/value or owner/reference/target units under registered ownership.",
                "Explicit numeric fields canonicalized exactly; other source values remain lexical.",
                "Attachment-table values belong to the registered target entity; no independent entity invented.",
                "Recoverable value must occur at an isolated primary anchor or admitted identity-connected supporting endpoint.",
                "Relationship witnesses use the existing bounded provenance policy. No unrestricted OWL entailment or graph reconstruction.",
                "Unconfirmed units are not independently adjudicated absent. Formal default remains blocked pending audit."
            ]}
