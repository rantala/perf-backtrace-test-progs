// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

#include <Python.h>
#include <stdint.h>

static PyObject *py_hot(PyObject *self, PyObject *arg)
{
	(void)self;
	unsigned long rounds = PyLong_AsUnsignedLong(arg);
	if (rounds == (unsigned long)-1 && PyErr_Occurred())
		return NULL;

	uint32_t value = 1;
	for (unsigned long i = 0; i < rounds; ++i)
		value = (value ^ (value >> 13)) * UINT32_C(0x5bd1e995);
	return PyLong_FromUnsignedLong(value);
}

static PyObject *py_bridge(PyObject *self, PyObject *args)
{
	(void)self;
	PyObject *callback, *rounds;
	if (!PyArg_UnpackTuple(args, "bridge", 2, 2, &callback, &rounds))
		return NULL;
	return PyObject_CallOneArg(callback, rounds);
}

static PyMethodDef methods[] = {
	{"hot", py_hot, METH_O, NULL},
	{"bridge", py_bridge, METH_VARARGS, NULL},
	{NULL},
};

static struct PyModuleDef module = {
	.m_base = PyModuleDef_HEAD_INIT,
	.m_name = "_pywork",
	.m_size = -1,
	.m_methods = methods,
};

PyMODINIT_FUNC PyInit__pywork(void)
{
	return PyModule_Create(&module);
}
