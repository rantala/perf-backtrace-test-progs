#include <ffi.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOINLINE __attribute__((noinline, noclone))
#define MS __attribute__((ms_abi))
typedef uint64_t (*sysv_callback)(uint64_t);
typedef uint64_t (MS *ms_callback)(uint64_t);

NOINLINE uint64_t ffi_spin(uint64_t rounds)
{
    uint64_t x = 0;
    for (uint64_t i = 0; i < rounds; ++i)
        x = x * 1664525 + i + 1013904223;
    return x;
}

NOINLINE uint64_t sysv_plain(uint64_t value)
{
    return ffi_spin(value) + 1;
}

MS NOINLINE uint64_t ms_plain(uint64_t value)
{
    return ffi_spin(value) + 1;
}

NOINLINE void ffi_handler(ffi_cif *cif, void *ret, void **args, void *data)
{
    (void)cif;
    (void)data;
    *(uint64_t *)ret = ffi_spin(*(uint64_t *)args[0]) + 1;
}

NOINLINE uint64_t sysv_host(sysv_callback callback, uint64_t value)
{
    return callback(value) + 2;
}

MS NOINLINE uint64_t ms_host(ms_callback callback, uint64_t value)
{
    return callback(value) + 2;
}

NOINLINE uint64_t matrix_outer(int ms, int use_call, int use_closure, uint64_t value)
{
    ffi_abi abi = ms ? FFI_WIN64 : FFI_UNIX64;
    ffi_cif callback_cif, host_cif;
    ffi_type *handler_args[] = { &ffi_type_uint64 };
    ffi_type *host_args[] = { &ffi_type_pointer, &ffi_type_uint64 };
    void *entry = ms ? (void *)ms_plain : (void *)sysv_plain;
    ffi_closure *closure = NULL;
    if (use_closure) {
        closure = ffi_closure_alloc(sizeof *closure, &entry);
        if (!closure ||
            ffi_prep_cif(&callback_cif, abi, 1, &ffi_type_uint64, handler_args) != FFI_OK ||
            ffi_prep_closure_loc(closure, &callback_cif, ffi_handler, NULL, entry) != FFI_OK)
            exit(2);
    }
    uint64_t result;
    if (use_call) {
        void *args[] = { &entry, &value };
        if (ffi_prep_cif(&host_cif, abi, 2, &ffi_type_uint64, host_args) != FFI_OK)
            exit(2);
        ffi_call(&host_cif, ms ? FFI_FN(ms_host) : FFI_FN(sysv_host), &result, args);
    } else {
        result = ms ? ms_host((ms_callback)entry, value) :
                      sysv_host((sysv_callback)entry, value);
    }
    if (closure)
        ffi_closure_free(closure);
    return result + 4;
}

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "ms") && strcmp(argv[1], "sysv")))
        return 2;
    const char *path = argv[2];
    int call = !strcmp(path, "call") || !strcmp(path, "both");
    int closure = !strcmp(path, "closure") || !strcmp(path, "both");
    if (!call && !closure && strcmp(path, "direct"))
        return 2;
    uint64_t result = matrix_outer(!strcmp(argv[1], "ms"), call, closure, 300000000);
    printf("%llu\n", (unsigned long long)result);
    return 0;
}
