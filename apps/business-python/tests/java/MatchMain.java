package plus.solob.business;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.*;

/** Test driver: one JSON object on stdin, one score object on stdout. */
public class MatchMain {
    public static void main(String[] args) throws Exception {
        JsonNode m = BusinessServer.M.readTree(System.in);
        var c = new Matching.Candidate(strings(m.get("verified")), strings(m.get("claimed")), strings(m.get("dialects")),
                strings(m.get("skills")), m.get("status").asText(), m.get("hours").asInt());
        var r = Matching.score(strings(m.get("targets")), strings(m.get("dialectTargets")), c);
        var o = BusinessServer.M.createObjectNode();
        o.put("score", r.score());
        o.put("eligible", r.eligible());
        o.set("reasons", BusinessServer.M.valueToTree(r.reasons()));
        o.set("unverified", BusinessServer.M.valueToTree(r.unverifiedClaimed()));
        System.out.println(BusinessServer.M.writeValueAsString(o));
    }
    static List<String> strings(JsonNode n) {
        var o = new ArrayList<String>();
        if (n != null && n.isArray()) n.forEach(x -> o.add(x.asText()));
        return o;
    }
}
