"""CN1 reasoner-backed schema equivalence on the frozen baseline only."""
from itertools import combinations
import json
from pathlib import Path
from rdflib import Graph, URIRef, RDF, OWL
from kgc_eval.evaluation.conciseness import score_cn1
from kgc_eval.evaluation.owl_entailment import verify_reasoning_side, probe, sha
from kgc_eval.benchmark_contracts import MetricResult

POLICY = "baseline-owl-named-schema-equivalence-v1"


def schema_queries(used, ontology):
    """Pairwise queries within an unambiguous logical schema category.

    Annotation properties are not OWL DL object/data property expressions.
    Unknown or ambiguous terms block strict coverage, never become singleton
    equivalence classes by default. Include self queries to validate even
    singleton terms against the parsed signature (the bridge accepts a
    separate signature-only check for these).
    """
    categories = {}
    for kind in ("class", "property"):
        for term in sorted(set(used.get(kind, []))):
            iri = URIRef(term)
            if kind == "class":
                types = [("schema-class", OWL.Class)]
                # OWLAPI checks the parsed class signature in Java.
            else:
                types = [(k,t) for k,t in (("schema-object",OWL.ObjectProperty),
                                           ("schema-data",OWL.DatatypeProperty),
                                           ("annotation",OWL.AnnotationProperty))
                         if (iri,RDF.type,t) in ontology]
            if len(types) != 1 or types[0][0] == "annotation":
                raise ValueError("Unsupported or ambiguous logical property category: "+term)
            categories.setdefault(types[0][0], []).append(term)
    rows=[]
    for category, terms in sorted(categories.items()):
        for a,b in [(t,t) for t in terms]+list(combinations(terms,2)):
            rows.append((category, "", a, b, a, b, "", "", ""))
    return rows


def score_from_queries(used, rows, unentailed_indices):
    """Feed only the verified logical partition into the existing CN1 scorer."""
    o=Graph()
    negatives=set(unentailed_indices)
    if not negatives <= set(range(len(rows))):
        raise ValueError("Invalid entailment evidence indices")
    category_map={"schema-class":(OWL.Class,OWL.equivalentClass),
                  "schema-object":(OWL.ObjectProperty,OWL.equivalentProperty),
                  "schema-data":(OWL.DatatypeProperty,OWL.equivalentProperty)}
    for i,(category,_,a,b,*_) in enumerate(rows):
        declaration,predicate=category_map[category]
        for term in (a,b):
            o.add((URIRef(term),RDF.type,declaration))
        if a==b and i in negatives:
            raise ValueError("Reflexive equivalence/signature check failed")
        if i not in negatives and a!=b:
            o.add((URIRef(a),predicate,URIRef(b)))
    result=score_cn1(used,o,evidence_available=True)
    # The answer matrix must be an equivalence relation, not merely a
    # connected graph with contradictory negative answers.
    for i,(category,_,a,b,*_) in enumerate(rows):
        kind="class" if category=="schema-class" else "property"
        same=a==b or any(a in g and b in g for g in result["criteria"][kind]["redundant_equivalence_groups"])
        if same == (i in negatives):
            raise ValueError("Inconsistent equivalence query answers")
    result["equivalence_semantics"]=POLICY
    return result


def evaluate_owl_cn1(used, unresolved, baseline, robot, folder, timeout):
    if any(unresolved.values()):
        raise ValueError("Unresolved schema identifiers")
    verify_reasoning_side(baseline,"baseline",None)
    if not (robot and len(robot)==3 and robot[1]=="-jar"):
        raise ValueError("CN1 requires the pinned ROBOT jar and JDK")
    prep=baseline["preparation"]
    o=Graph().parse(prep["reasoning_input"],format="xml")
    rows=schema_queries(used,o)
    evidence=probe(prep["reasoning_input"],prep["reasoning_input"],rows,robot,folder,timeout,schema=True) if rows else {
        "total":0,"entailed":0,"unentailed_indices":[]}
    result=score_from_queries(used,rows,evidence["unentailed_indices"])
    result.update(policy=POLICY,reasoning_input_sha256=prep["input_sha256"],query_evidence=evidence,
                  limitations=["OWL equivalence of named logical classes and object/data properties.",
                    "Annotation properties and unsupported/unknown schema terms block strict coverage.",
                    "Unsatisfiable classes may be extensionally equivalent under a consistent ontology; inspect CS2 incoherence diagnostics separately."])
    return result


def run_owl_cn1(report,out,timeout):
    """Optional E1/E2 diagnostic; failure never alters the existing CN1/CS2."""
    from kgc_eval.benchmark_quality import dump
    for stage in ("E1","E2"):
        named=out/f"evaluation/{stage}/cn1.json"
        if not named.is_file():
            continue
        artifact=f"evaluation/{stage}/cn1_owl.json"
        result={"policy":POLICY}
        status="blocked"
        try:
            original=json.loads(named.read_text(encoding="utf-8"))
            evidence=json.loads((out/"evaluation/E2/cs2_reasoning.json").read_text(encoding="utf-8"))
            raw=json.loads((out/"evaluation/E2/reasoning/baseline_run.json").read_text(encoding="utf-8"))
            baseline=evidence["baseline"]
            if raw.get("preparation") != baseline.get("preparation"):
                raise ValueError("Recorded baseline invocation differs from covered reasoning")
            result.update(evaluate_owl_cn1(original["used_identifiers"],original["unresolved_identifiers"],
                          baseline,raw.get("robot_command"),out/f"evaluation/{stage}/cn1_owl",timeout))
            status="computed" if result["status"]=="ok" else "undefined" if result["status"]=="not_applicable" else "blocked"
            result["reason"]="Validated frozen baseline OWL equivalence; existing CN1 aggregation"
        except (ValueError, KeyError, OSError) as exc:
            result["reason"]=str(exc)
        except Exception as exc:
            status="error"
            result["reason"]=f"{type(exc).__name__}: {exc}"
        result["operational_status"]=status
        dump(out/artifact,result)
        if stage in report.modules:
            report.modules[stage].artifacts.append(artifact)
        for variant in ("micro","macro"):
            report.metrics.append(MetricResult(stage=stage,metric_id="CN1",variant="owl_"+variant,
                status=status,value=result[variant]["score"] if status=="computed" else None,
                reason=result["reason"],artifacts=[artifact]))
