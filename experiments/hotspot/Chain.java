public class Chain {
    static volatile long sink;
    static long spin(long n) {
        long a = 0;
        for (long i = 0; i < n; i++) a += i ^ (a >>> 3);
        return a;
    }
    static long middle(long n) { return spin(n) + 1; }
    static long outer(long n) { return middle(n) + 2; }
    static void worker() {
        for (int i = 0; i < 25000; i++) sink = outer(8);
        for (int i = 0; i < 160; i++) sink = outer(2000000);
    }
    public static void main(String[] args) throws InterruptedException {
        Thread.Builder builder = args[0].equals("virtual") ? Thread.ofVirtual() : Thread.ofPlatform();
        builder.start(Chain::worker).join();
    }
}
