package plus.solob.business;

/** Test driver: {"raw": "...", "env": "..."} on stdin. Prints OK and the secret, or ERR. */
public class SecretMain {
    public static void main(String[] args) throws Exception {
        var m = BusinessServer.M.readTree(System.in);
        String raw = m.get("raw").isNull() ? null : m.get("raw").asText();
        String env = m.get("env").isNull() ? null : m.get("env").asText();
        try {
            System.out.println("OK\t" + BusinessServer.resolveServiceSecret(raw, env));
        } catch (IllegalStateException e) {
            System.out.println("ERR");
        }
    }
}
