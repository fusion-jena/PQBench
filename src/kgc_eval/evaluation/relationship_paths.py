"""CM2 relationship witnesses using source-constrained materialized paths.

Adapt M2's source-pair obligations to instance-level trace events. A path
must cross the declared source foreign-key constraint, and all other
edges must preserve the identity of the owner or target. Mere graph
reachability, ontology labels and arbitrary transitive joins do not count.
"""
from collections import defaultdict, deque
from dataclasses import dataclass

from rdflib import RDF, URIRef

from kgc_eval.evaluation.source_equivalence import source_pair, lexical_column_equivalence
from kgc_eval.evaluation.assertion_trace import trace, audit
from kgc_eval.evaluation.information_units import obligations, original_lineage
from kgc_eval.evaluation.source_identity import require


@dataclass(frozen=True)
class Endpoint:
    iri: str
    physical_source: str
    row_number: int
    fields: tuple
    projected_fields: tuple = ()


@dataclass(frozen=True)
class Edge:
    index: int
    left: Endpoint
    right: Endpoint


class WitnessGraph:
    def __init__(self, events, lineage, roles, correspondence, prepared, *, context_edges=(), original_sources=None):
        self.lineage = lineage
        self.roles = roles
        self.prepared = prepared
        self.by_iri = defaultdict(set)
        for iri, key in correspondence:
            self.by_iri[iri].add(key)
        self.anchors = defaultdict(set)
        for iri, keys in self.by_iri.items():
            if len(keys) == 1:
                self.anchors[next(iter(keys))].add(iri)
        # Supporting correspondence restricts intermediate identity context,
        # but must not introduce new primary start/end anchors.
        for iri, key in context_edges:
            self.by_iri[iri].add(key)
        self.incident = defaultdict(list)
        self.context_cache = {}
        self.original_sources = original_sources or {}
        self.column_equivalence_cache = {}
        for index, event in enumerate(events, 1):
            s,p,o = event.triple
            if p == RDF.type or not isinstance(s, URIRef) or not isinstance(o, URIRef):
                continue
            if event.parent_source is None:
                continue
            require(event.source in lineage and event.parent_source in lineage,
                    "Join event without verified original lineage")
            require(len(event.object_fields) == len(event.parent_fields) and bool(event.object_fields),
                    "Invalid traced join field pairing")
            left = Endpoint(str(s),event.source,event.row,tuple(event.object_fields),
                            tuple(event.subject_fields))
            right = Endpoint(str(o),event.parent_source,event.parent_row,tuple(event.parent_fields))
            if left.iri == right.iri:
                # A self-loop cannot connect distinct source identities.
                continue
            edge = Edge(index,left,right)
            self.incident[left.iri].append((edge,right))
            self.incident[right.iri].append((edge,left))

    def context(self, endpoint, key, required_table=None):
        """Original rows matching the fixed endpoint identity.

        Intermediate nodes need not be in the population correspondence,
        but known colliding or differently anchored nodes cannot be used.
        A group-only projection cannot stand in for an original record.
        """
        cache_key = endpoint,key,required_table
        if cache_key in self.context_cache:
            return self.context_cache[cache_key]
        result = []
        known = self.by_iri.get(endpoint.iri,set())
        role = self.roles[key[0]]
        prep = self.prepared.get(endpoint.physical_source)
        if (not known or known == {key}) and not (
                prep and prep.group_only and role.cardinality != "group"):
            rows,aliases = self.lineage[endpoint.physical_source]
            fields = tuple(aliases.get(f,f) for f in endpoint.fields)
            for table,n,row in rows[endpoint.row_number]:
                if table not in role.tables or (required_table and table != required_table):
                    continue
                if not set(role.key) <= row.keys():
                    continue
                if tuple(row[c] for c in role.key) == key[1] and all(f in row for f in fields):
                    result.append((table,n,row,fields))
        self.context_cache[cache_key] = result
        return result

    def same_context(self, a,b,key,required_table=None):
        """A join within one source role must retain its entire identity."""
        role = self.roles[key[0]]
        for ta,na,ra,fa in self.context(a,key,required_table):
            for tb,nb,rb,fb in self.context(b,key,required_table):
                if role.cardinality == "record" and (ta,na) != (tb,nb):
                    continue
                pairs = {(x,y) for x,y in zip(fa,fb) if ra[x] == rb[y]}
                if all((c,c) in pairs for c in role.key):
                    return True
        return False

    def crosses(self, owner_ep,target_ep,table,column,owner,target):
        """Require the particular annotated FK-to-target-key source pair."""
        target_role = self.roles[target[0]]
        # The current GTFS relationship declaration has one source column
        # and one target-key field. Composite foreign keys need a contract.
        if len(target_role.key) != 1:
            return False
        tc = target_role.key[0]
        for ta,_,ra,fa in self.context(owner_ep,owner,table):
            for tb,_,rb,fb in self.context(target_ep,target):
                required = source_pair(table,column,tb,tc)
                for x,y in zip(fa,fb):
                    if (x == column and y == tc and
                            source_pair(ta,x,tb,y) == required and
                            ra[x] == rb[y] == target[1][0] and ra[x] != ""):
                        return True
        return False

    def crosses_equivalent_fk(self, owner_ep, target_ep, table, column, owner, target):
        """One substituted owner FK, supported by the same full-source proof as CQ.

        Do not substitute target identity fields, use prepared aliases or
        derived columns, or infer a relationship from equal values alone.
        The explicit join event and both fixed source identities are required.
        """
        target_role = self.roles[target[0]]
        if (len(target_role.key) != 1 or owner_ep.physical_source != table
                or owner_ep.physical_source in self.prepared
                or target_ep.physical_source in self.prepared
                or len(owner_ep.fields) != 1 or len(target_ep.fields) != 1):
            return None
        tc = target_role.key[0]
        mapped = owner_ep.fields[0]
        if (mapped == column or target_ep.fields != (tc,)
                or target_ep.physical_source == table):
            return None
        cache_key = table, column, mapped
        if cache_key not in self.column_equivalence_cache:
            _, rows = self.original_sources.get(table, ([], []))
            self.column_equivalence_cache[cache_key] = lexical_column_equivalence(rows, column, mapped)
        proof = self.column_equivalence_cache[cache_key]
        if proof is None:
            return None
        for ta,_,ra,fa in self.context(owner_ep,owner,table):
            if fa != (mapped,):
                continue
            for tb,_,rb,fb in self.context(target_ep,target):
                if (tb != target_ep.physical_source or fb != (tc,)
                        or ra[column] != ra[mapped] or ra[mapped] != rb[tc]
                        or rb[tc] != target[1][0]):
                    continue
                return {**proof, "substituted_source": table,
                        "source_pair": [[table,column],[tb,tc]],
                        "actual_source_pair": [[ta,mapped],[tb,tc]]}
        return None

    def crosses_projected_fk(self, owner_ep, target_ep, table, column, owner, target):
        """Recognize an inverse edge whose subject is projected from the FK.

        Some mappings iterate the owner table, build the target IRI from
        its FK, and join back to the owner by its full record key. Unlike
        an ordinary FK join, the FK is in the subject term, not the join.
        Require an independently established isolated target anchor, an
        exact single-FK subject dependency, and an actual same-record
        full-key join. Matching values in unrelated columns do not suffice.
        """
        role = self.roles[owner[0]]
        target_role = self.roles[target[0]]
        if (role.cardinality != "record" or len(target_role.key) != 1
                or self.by_iri.get(target_ep.iri) != {target}
                or target_ep.iri not in self.anchors.get(target, ())):
            return False
        prep = self.prepared.get(target_ep.physical_source)
        if prep and prep.group_only:
            return False
        rows, aliases = self.lineage[target_ep.physical_source]
        projected = tuple(aliases.get(f, f) for f in target_ep.projected_fields)
        if projected != (column,):
            return False
        fields = tuple(aliases.get(f, f) for f in target_ep.fields)
        for t, n, row in rows[target_ep.row_number]:
            if (t != table or not set(role.key) <= row.keys()
                    or tuple(row[k] for k in role.key) != owner[1]
                    or row.get(column) != target[1][0] or not row.get(column)
                    or not all(f in row for f in fields)):
                continue
            for ot, on, orow, ofields in self.context(owner_ep, owner, table):
                if (ot, on) != (t, n):
                    continue
                pairs = {(a, b) for a, b in zip(fields, ofields)
                         if row[a] == orow[b]}
                if all((k, k) in pairs for k in role.key):
                    return True
        return False

    def find(self, unit, *, state_limit=25000, start_iris=None, end_iris=None):
        table,column,owner,kind,target = unit
        require(kind == "relation", "Expected relationship obligation")
        # Context edges are added after primary anchors are built. They
        # must not leave a now-colliding primary endpoint eligible.
        starts = {iri for iri in self.anchors.get(owner,()) if self.by_iri[iri]=={owner}}
        ends = {iri for iri in self.anchors.get(target,()) if self.by_iri[iri]=={target}}
        if start_iris is not None:
            starts = starts & set(start_iris)
        if end_iris is not None:
            ends = ends & set(end_iris)
        if not starts or not ends:
            return None,"unresolved_endpoint"
        # State includes the source side. Before crossing, only owner
        # identity-preserving edges are admissible. Afterwards only target
        # identity-preserving edges are admissible. BFS gives a shortest
        # admissible event path without imposing a hop limit.
        todo = deque((iri,0,()) for iri in sorted(starts))
        seen = {(iri,0) for iri in starts}
        if len(seen) > state_limit:
            return None,"search_limit"
        while todo:
            iri,side,path = todo.popleft()
            if side == 1 and iri in ends:
                return list(path),None
            for edge,other in self.incident.get(iri,()):
                here = edge.left if edge.left.iri == iri else edge.right
                transitions = []
                key = owner if side == 0 else target
                if self.same_context(here,other,key,table if side == 0 else None):
                    transitions.append(side)
                projected = False
                equivalent = None
                if side == 0:
                    if self.crosses(here,other,table,column,owner,target):
                        transitions.append(1)
                    elif self.crosses_projected_fk(here,other,table,column,owner,target):
                        projected = True
                        transitions.append(1)
                    else:
                        equivalent = self.crosses_equivalent_fk(here,other,table,column,owner,target)
                        if equivalent is not None:
                            transitions.append(1)
                for next_side in transitions:
                    state = other.iri,next_side
                    if state in seen:
                        continue
                    if len(seen) >= state_limit:
                        return None,"search_limit"
                    seen.add(state)
                    step = {"event":edge.index,"from":iri,"to":other.iri,
                            "source_constraint":(
                                "projected_foreign_key" if projected else
                                "snapshot_equivalent_foreign_key" if equivalent else "required_foreign_key"
                            ) if side != next_side else "same_identity",
                            "direction":"forward" if here == edge.left else "reverse"}
                    if side != next_side and equivalent is not None:
                        step["column_equivalence"] = equivalent
                    todo.append((other.iri,next_side,path+(step,)))
        return None,"no_supported_path"


def evaluate_paths(units,raw,roles,ir,graph,edges,*,prepared=None):
    prepared = prepared or {}
    events = trace(ir)
    check = audit(events,graph)
    require(check["support_sets_equal"],"Assertion replay differs from materialized graph")
    lineage = original_lineage(ir,raw,prepared)
    witness_graph = WitnessGraph(events,lineage,roles,edges,prepared,original_sources=raw)
    relation_units = {u for u in units if u[3] == "relation"}
    witnessed,unconfirmed = {},{}
    for unit in sorted(relation_units):
        path,reason = witness_graph.find(unit)
        if path is None:
            unconfirmed[unit] = reason
        else:
            witnessed[unit] = path
    groups = defaultdict(list)
    for u in relation_units:
        groups[u[:2]].append(u)
    per = [{"source":s,"column":c,"required":len(us),
            "witnessed":sum(u in witnessed for u in us),
            "score":sum(u in witnessed for u in us)/len(us)}
           for (s,c),us in sorted(groups.items())]
    reasons = defaultdict(int)
    for reason in unconfirmed.values():
        reasons[reason] += 1
    lengths = defaultdict(int)
    for path in witnessed.values():
        lengths[len(path)] += 1
    n = len(relation_units)
    return {"policy":"instance-source-constrained-paths-v1","status":"partial",
            "required_units":n,"witnessed_units":len(witnessed),
            "unconfirmed_units":len(unconfirmed),
            "micro":len(witnessed)/n if n else None,
            "macro":sum(x["score"] for x in per)/len(per) if per else None,
            "per_reference":per,"path_lengths":dict(sorted(lengths.items())),
            "unconfirmed_reasons":dict(sorted(reasons.items())),
            "witnesses":[{"unit":u,"path":witnessed[u]} for u in sorted(witnessed)],
            "unconfirmed":[{"unit":u,"reason":unconfirmed[u]} for u in sorted(unconfirmed)],
            "audit":check,
            "limitations":["Explicit parent TriplesMap joins only; no arbitrary RDF connectivity.",
                           "Exactly one declared single-column foreign-key crossing (explicit join, verified snapshot-equivalent owner column or inverse FK subject projection); remaining edges preserve full source identity.",
                           "Reverse traversal of actual edges allowed; no RDF assertions inferred.",
                           "Established endpoints required; intermediate representations can be unclassified.",
                           "Search bounded by state count, not path length; unsupported paths are not proven absent."]}


def evaluate_relationships(spec,requirements,source_root,ir,graph,edges,*,prepared=None):
    units,raw,dangling = obligations(spec,requirements,source_root)
    result = evaluate_paths(units,raw,{r.id:r for r in spec.roles},ir,graph,edges,prepared=prepared)
    result["dangling_source_links"] = sorted(set(dangling))
    return result
