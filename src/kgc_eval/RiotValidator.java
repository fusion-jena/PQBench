// Minimal Apache Jena RIOT bridge. Run with the JDK source-file launcher.
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.Base64;
import org.apache.jena.riot.Lang;
import org.apache.jena.riot.RDFParser;
import org.apache.jena.riot.RiotException;
import org.apache.jena.riot.system.ErrorHandler;
import org.apache.jena.riot.system.StreamRDFLib;

class RiotValidator {
    private static void record(String type, String payload) {
        System.out.println("KGC_SV2\t" + type + "\t" + payload);
        System.out.flush();
    }

    private static final class Handler implements ErrorHandler {
        int count = 0;
        private void emit(String severity, String message, long line, long col) {
            count++;
            String encoded = Base64.getEncoder().encodeToString(
                message.getBytes(StandardCharsets.UTF_8));
            record("DIAG", severity + "\t" + line + "\t" + col + "\t" + encoded);
        }
        public void warning(String message, long line, long col) {
            emit("warning", message, line, col);
        }
        public void error(String message, long line, long col) {
            emit("error", message, line, col);
            throw new RiotException(message);
        }
        public void fatal(String message, long line, long col) {
            emit("fatal", message, line, col);
            throw new RiotException(message);
        }
    }

    public static void main(String[] args) {
        Path source = Path.of(args[0]);
        Lang lang = switch (args[1]) {
            case "ttl" -> Lang.TURTLE;
            case "nt" -> Lang.NTRIPLES;
            case "trig" -> Lang.TRIG;
            case "nq" -> Lang.NQUADS;
            default -> throw new IllegalArgumentException("Unsupported syntax");
        };
        Handler handler = new Handler();
        record("JAVA", System.getProperty("java.version"));
        try {
            RDFParser.create().source(source).lang(lang).strict(true)
                .checking(true).errorHandler(handler).parse(StreamRDFLib.sinkNull());
            record("DONE", "complete");
        } catch (RiotException exc) {
            // An exception without a parser diagnostic is not a validation verdict.
            if (handler.count == 0) throw exc;
            record("DONE", "aborted");
        }
    }
}
