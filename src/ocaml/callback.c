// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

#include <caml/mlvalues.h>
#include <caml/memory.h>
#include <caml/callback.h>

CAMLprim value ocaml_call_back(value closure, value argument)
{
	CAMLparam2(closure, argument);
	CAMLreturn(caml_callback(closure, argument));
}
