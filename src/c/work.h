/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */
#ifndef WORK_H
#define WORK_H
typedef unsigned long (*work_cb_t)(unsigned long n);
unsigned long lib_outer(work_cb_t cb, unsigned long n);
#endif
