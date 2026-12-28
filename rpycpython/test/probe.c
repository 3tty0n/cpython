#define Py_BUILD_CORE_MODULE 1
#include "Python.h"
#include "pycore_ceval.h"
#include "pycore_pystate.h"
#include "pycore_stackref.h"
#include <signal.h>
#include <sys/mman.h>

typedef struct {long kind, takes, or_takes, function;} Plain;
enum {NOT_PLAIN, TAKES_NONE, TAKES_ONE, TAKES_TWO, TAKES_MANY, TAKES_NAMES};
enum {NOTHING, ANYTHING, SMALL, MOST};
static Plain *(*plain_function)(long definition, long owner, long given);
static Plain *(*plain_slot)(long type, long which);
static long (*call_with_none)(long function, long receiver);
static long (*call_with_one)(long function, long receiver, long argument);
static long (*call_with_two)(long function, long receiver, long a, long b);
static long (*call_with_many)(long function, long takes_names, long receiver, long n, long a, long b, long c);
static long evaluations, turns;
static struct _PyInterpreterFrame *poison;

static PyObject *
evaluate(PyThreadState *tstate, struct _PyInterpreterFrame *frame, int throwflag)
{
    evaluations++;
    return _PyEval_EvalFrameDefault(tstate, frame, throwflag);
}

static PyObject *
connect(PyObject *self, PyObject *args)
{
    if (!PyArg_ParseTuple(args, "llllll", &plain_function, &plain_slot, &call_with_none, &call_with_one, &call_with_two, &call_with_many)) {
        return NULL;
    }
    enum {WORDS = 1 << 10};
    static void *words[WORDS];
    void *nowhere = mmap(NULL, 1 << 20, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    for (int i = 0; i < WORDS; i++) {
        words[i] = (char *)nowhere + (1 << 19);
    }
    poison = (struct _PyInterpreterFrame *)words;
    Py_RETURN_NONE;
}

static PyObject *
turn(PyObject *self, PyObject *unused)
{
    turns++;
    Py_RETURN_NONE;
}

typedef struct {_PyFrameEvalFunction evaluator; struct _PyInterpreterFrame *frame; long evaluations, turns; uintptr_t pending;} Trap;
static const uintptr_t PENDING = _PY_SIGNALS_PENDING_BIT | _PY_GC_SCHEDULED_BIT;

static Trap
set_trap(PyThreadState *tstate, int hides_frame)
{
    Trap trap = {_PyInterpreterState_GetEvalFrameFunc(tstate->interp), tstate->current_frame, evaluations, turns};
    _PyInterpreterState_SetEvalFrameFunc(tstate->interp, evaluate);
    PyErr_SetInterruptEx(SIGUSR1);
    _Py_set_eval_breaker_bit(tstate, PENDING);
    trap.pending = _Py_atomic_load_uintptr(&tstate->eval_breaker) & PENDING;
    if (hides_frame) {
        tstate->current_frame = poison;
    }
    return trap;
}

static PyObject *
open_trap(PyThreadState *tstate, Trap trap)
{
    uintptr_t left = _Py_atomic_load_uintptr(&tstate->eval_breaker) & PENDING;
    tstate->current_frame = trap.frame;
    _Py_unset_eval_breaker_bit(tstate, _PY_GC_SCHEDULED_BIT);
    long entered = evaluations - trap.evaluations, other = turns - trap.turns;
    _PyInterpreterState_SetEvalFrameFunc(tstate->interp, trap.evaluator);
    PyObject *raised = PyErr_GetRaisedException();
    PyObject *found = Py_BuildValue("{sisisisisO}", "trapped", trap.pending == PENDING, "evaluator", entered != 0, "signals or collection", left != PENDING,
                                    "lock given up", other != 0, "error", raised == NULL ? Py_None : (PyObject *)Py_TYPE(raised));
    Py_XDECREF(raised);
    return found;
}

static PyObject *
describe(Plain plain)
{
    if (plain.kind == NOT_PLAIN) {
        Py_RETURN_NONE;
    }
    if (plain.takes <= SMALL) {
        return Py_BuildValue("(i)", (int)plain.takes);
    }
    return plain.or_takes ? Py_BuildValue("OO", plain.takes, plain.or_takes) : Py_BuildValue("(O)", plain.takes);
}

static PyObject *
admits(PyObject *self, PyObject *args)
{
    PyObject *callable, *owner;
    long n;
    if (!PyArg_ParseTuple(args, "OOl", &callable, &owner, &n)) {
        return NULL;
    }
    PyMethodDef *definition = PyCFunction_Check(callable) ? ((PyCFunctionObject *)callable)->m_ml : ((PyMethodDescrObject *)callable)->d_method;
    return describe(*plain_function((long)definition, (long)owner, n));
}

static PyObject *
admits_slot(PyObject *self, PyObject *args)
{
    PyObject *type;
    long which;
    return PyArg_ParseTuple(args, "Ol", &type, &which) ? describe(*plain_slot((long)type, which)) : NULL;
}

static PyObject *
call_trapped(Plain plain, PyObject *receiver, PyObject *given, int hides_frame)
{
    long words[MOST] = {0};
    Py_ssize_t n = PyTuple_GET_SIZE(given);
    for (Py_ssize_t i = 0; i < n; i++) {
        words[i] = (long)PyTuple_GET_ITEM(given, i);
    }
    PyThreadState *tstate = _PyThreadState_GET();
    Trap trap = set_trap(tstate, hides_frame);
    long result = plain.kind == TAKES_NONE ? call_with_none(plain.function, (long)receiver) :
        plain.kind == TAKES_ONE ? call_with_one(plain.function, (long)receiver, words[0]) :
        plain.kind == TAKES_TWO ? call_with_two(plain.function, (long)receiver, words[0], words[1]) :
        call_with_many(plain.function, plain.kind == TAKES_NAMES, (long)receiver, n, words[0], words[1], words[2]);
    PyObject *found = open_trap(tstate, trap);
    if (result != 0) {
        PyStackRef_CLOSE((_PyStackRef){.bits = result});
    }
    return found;
}

static PyObject *
plain_call(PyObject *self, PyObject *args)
{
    PyObject *callable, *receiver, *given;
    int anyway, hides_frame;
    if (!PyArg_ParseTuple(args, "OOO!pp", &callable, &receiver, &PyTuple_Type, &given, &anyway, &hides_frame)) {
        return NULL;
    }
    int bound = PyCFunction_Check(callable);
    PyMethodDef *definition = bound ? ((PyCFunctionObject *)callable)->m_ml : ((PyMethodDescrObject *)callable)->d_method;
    receiver = bound ? PyCFunction_GET_SELF(callable) : receiver;
    PyObject *owner = receiver != NULL && PyModule_Check(receiver) ? receiver : (PyObject *)Py_TYPE(receiver);
    Plain plain = *plain_function((long)definition, (long)owner, PyTuple_GET_SIZE(given));
    if (anyway) {
        int flags = definition->ml_flags & ~(METH_STATIC | METH_COEXIST);
        plain = (Plain){flags & METH_FASTCALL ? flags & METH_KEYWORDS ? TAKES_NAMES : TAKES_MANY : TAKES_ONE, ANYTHING, 0, (long)definition->ml_meth};
    }
    return call_trapped(plain, receiver, given, hides_frame);
}

static PyObject *
slot_call(PyObject *self, PyObject *args)
{
    PyObject *type, *receiver, *given;
    long which;
    if (!PyArg_ParseTuple(args, "OlOO!", &type, &which, &receiver, &PyTuple_Type, &given)) {
        return NULL;
    }
    return call_trapped(*plain_slot((long)type, which), receiver, given, 1);
}

static PyMethodDef methods[] = {
    {"connect", connect, METH_VARARGS},
    {"turn", turn, METH_NOARGS},
    {"admits", admits, METH_VARARGS},
    {"admits_slot", admits_slot, METH_VARARGS},
    {"slot_call", slot_call, METH_VARARGS},
    {"plain_call", plain_call, METH_VARARGS},
    {NULL},
};
static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "probe", NULL, -1, methods};

PyMODINIT_FUNC
PyInit_probe(void)
{
    return PyModule_Create(&definition);
}
