(* SPDX-License-Identifier: MIT *)
(* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> *)
(* Hot chains, innermost last (runtime frames omitted):
   effect:   scenario_effect > resume_effect > effect_body > ocaml_spin
   callback: scenario_callback > ocaml_call_back (C) > callback_body > ocaml_spin *)

type _ Effect.t += Yield : unit Effect.t

external call_back : (int -> int) -> int -> int = "ocaml_call_back"

let[@inline never] ocaml_spin n =
  let value = ref 0 in
  for i = 0 to n - 1 do
    value := !value + (i lxor (!value lsr 3))
  done;
  !value

let[@inline never] effect_body n =
  Effect.perform Yield;
  ocaml_spin n + 1

let[@inline never] resume_effect continuation =
  Effect.Deep.continue continuation () + 2

let[@inline never] scenario_effect n =
  Effect.Deep.try_with effect_body n
    {
      effc =
        (fun (type a) (request : a Effect.t) ->
          match request with
          | Yield ->
              Some (fun (k : (a, int) Effect.Deep.continuation) ->
                  resume_effect k)
          | _ -> None);
    }
  + 3

let[@inline never] callback_body n = ocaml_spin n + 4
let[@inline never] scenario_callback n = call_back callback_body n + 5

let usage () =
  Printf.eprintf "Usage: %s [rounds [ocaml_effect|ocaml_callback]]\n" Sys.argv.(0);
  exit 2

let parse_rounds value =
  match int_of_string_opt value with
  | Some n when n > 0 -> n
  | _ -> usage ()

let () =
  let all = [ scenario_effect; scenario_callback ] in
  let rounds, scenarios =
    match Array.to_list Sys.argv with
    | [ _ ] -> (40, all)
    | [ _; rounds ] -> (parse_rounds rounds, all)
    | [ _; rounds; "ocaml_effect" ] -> (parse_rounds rounds, [ scenario_effect ])
    | [ _; rounds; "ocaml_callback" ] ->
        (parse_rounds rounds, [ scenario_callback ])
    | _ -> usage ()
  in
  let checksum = ref 0 in
  for _ = 1 to rounds do
    List.iter
      (fun run -> checksum := !checksum + run 2_000_000)
      scenarios
  done;
  Printf.printf "OCaml checksum: %d\n" !checksum
