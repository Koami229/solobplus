package plus.solob.business;

import java.nio.file.Path;

/** Test driver: start BusinessServer with the secret exactly as given, including an empty one. */
public class RawSecretMain {
    public static void main(String[] args) throws Exception {
        String secret = System.getenv("SERVICE_SECRET");
        if (secret == null) secret = "";
        String storage = System.getenv().getOrDefault("LOCAL_STORAGE_DIR", "./data/storage");
        String host = System.getenv().getOrDefault("BIND_HOST", "127.0.0.1");
        int port = Integer.parseInt(System.getenv().getOrDefault("PORT", "0"));
        int bound = new BusinessServer(BusinessServer.toJdbc(System.getenv("DATABASE_URL")), secret, Path.of(storage)).start(host, port);
        System.out.println("READY " + bound);
        System.out.flush();
        Thread.currentThread().join();
    }
}
