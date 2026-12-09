struct hop;
typedef unsigned long (*hop_fn)(const struct hop *);
struct hop {
    hop_fn next;
};
