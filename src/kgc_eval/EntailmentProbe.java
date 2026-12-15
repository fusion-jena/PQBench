// Named assertion entailment over the original, profile-validated inputs.
// Run via the JDK source launcher with the pinned ROBOT jar on classpath.
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.semanticweb.owlapi.apibinding.OWLManager;
import org.semanticweb.owlapi.model.*;
import org.semanticweb.owlapi.reasoner.*;
import org.semanticweb.owlapi.model.parameters.Imports;
import org.semanticweb.owlapi.model.parameters.AxiomAnnotations;
import org.semanticweb.HermiT.ReasonerFactory;

class EntailmentProbe {
    static String decode(String s) {
        return new String(Base64.getDecoder().decode(s), StandardCharsets.UTF_8);
    }
    static IRI iri(String s) { return IRI.create(decode(s)); }
    static OWLAxiom axiom(OWLDataFactory f, String[] a, int offset) {
        OWLNamedIndividual s = f.getOWLNamedIndividual(iri(a[offset]));
        IRI p = iri(a[2]);
        switch (a[1]) {
            case "type": return f.getOWLClassAssertionAxiom(f.getOWLClass(p), s);
            case "object": return f.getOWLObjectPropertyAssertionAxiom(
                f.getOWLObjectProperty(p), s, f.getOWLNamedIndividual(iri(a[offset+1])));
            case "data":
                String lexical = decode(a[7]), lang = decode(a[8]), datatype = decode(a[9]);
                OWLLiteral literal = !lang.isEmpty() ? f.getOWLLiteral(lexical, lang) :
                    f.getOWLLiteral(lexical, f.getOWLDatatype(IRI.create(datatype)));
                return f.getOWLDataPropertyAssertionAxiom(f.getOWLDataProperty(p), s, literal);
            case "same": return f.getOWLSameIndividualAxiom(s, f.getOWLNamedIndividual(iri(a[offset+1])));
            case "different": return f.getOWLDifferentIndividualsAxiom(s, f.getOWLNamedIndividual(iri(a[offset+1])));
            default: throw new IllegalArgumentException("Unknown assertion kind");
        }
    }
    static OWLAxiom schemaAxiom(OWLOntology ontology, OWLDataFactory f, String[] a) {
        IRI left = iri(a[3]), right = iri(a[4]);
        switch (a[1]) {
            case "schema-class":
                if (!ontology.containsClassInSignature(left) || !ontology.containsClassInSignature(right))
                    throw new IllegalArgumentException("Unknown class in equivalence query");
                return f.getOWLEquivalentClassesAxiom(f.getOWLClass(left), f.getOWLClass(right));
            case "schema-object":
                if (!ontology.containsObjectPropertyInSignature(left) || !ontology.containsObjectPropertyInSignature(right))
                    throw new IllegalArgumentException("Unknown object property in equivalence query");
                return f.getOWLEquivalentObjectPropertiesAxiom(f.getOWLObjectProperty(left), f.getOWLObjectProperty(right));
            case "schema-data":
                if (!ontology.containsDataPropertyInSignature(left) || !ontology.containsDataPropertyInSignature(right))
                    throw new IllegalArgumentException("Unknown data property in equivalence query");
                return f.getOWLEquivalentDataPropertiesAxiom(f.getOWLDataProperty(left), f.getOWLDataProperty(right));
            default: throw new IllegalArgumentException("Unsupported schema equivalence query");
        }
    }
    public static void main(String[] args) throws Exception {
        OWLOntologyManager sm = OWLManager.createOWLOntologyManager();
        OWLOntologyManager tm = OWLManager.createOWLOntologyManager();
        OWLOntology source = sm.loadOntologyFromOntologyDocument(Path.of(args[0]).toFile());
        OWLOntology target = tm.loadOntologyFromOntologyDocument(Path.of(args[1]).toFile());
        if (!source.getImportsDeclarations().isEmpty() || !target.getImportsDeclarations().isEmpty())
            throw new IllegalArgumentException("Expected closed local inputs");
        OWLDataFactory f = tm.getOWLDataFactory();
        // Unmatched generated individuals are deliberately translated to
        // fresh IRIs. OWL semantics does not impose a unique-name assumption.
        OWLReasonerConfiguration config = new SimpleConfiguration(FreshEntityPolicy.ALLOW, Long.MAX_VALUE);
        OWLReasoner reasoner = new ReasonerFactory().createReasoner(target, config);
        try {
            if (!reasoner.isConsistent()) throw new IllegalStateException("Inconsistent entailment target");
            int count = 0;
            for (String line : Files.readAllLines(Path.of(args[2]), StandardCharsets.UTF_8)) {
                String[] a = line.split("\\t", -1);
                if (a.length != 10) throw new IllegalArgumentException("Invalid query record");
                OWLAxiom query;
                if (a[1].startsWith("schema-")) {
                    if (args.length != 4 || !args[3].equals("schema") || !args[0].equals(args[1]))
                        throw new IllegalArgumentException("Schema queries require the same baseline input");
                    query = schemaAxiom(target, f, a);
                    if (a[3].equals(a[4])) {
                        System.out.println("KGC_SA3\tRESULT\t" + a[0] + "\t1");
                        count++;
                        continue;
                    }
                } else {
                    if (args.length != 3) throw new IllegalArgumentException("Unexpected assertion query");
                    OWLAxiom original = axiom(f, a, 3);
                    query = axiom(f, a, 5);
                    // Verify the source assertion was actually parsed.
                    if (!source.containsAxiom(original, Imports.INCLUDED, AxiomAnnotations.IGNORE_AXIOM_ANNOTATIONS))
                        throw new IllegalStateException("Source assertion not parsed as expected: " + a[0]);
                }
                if (!reasoner.isEntailmentCheckingSupported(query.getAxiomType()))
                    throw new IllegalStateException("Unsupported entailment query: " + a[0]);
                boolean entailed = reasoner.isEntailed(query);
                System.out.println("KGC_SA3\tRESULT\t" + a[0] + "\t" + (entailed ? "1" : "0"));
                count++;
            }
            System.out.println("KGC_SA3\tDONE\t" + count);
        } finally { reasoner.dispose(); }
    }
}
