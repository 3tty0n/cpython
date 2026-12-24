#include "bodies.h"

extern int rpython_startup_code(void);
extern void guest_start(void);
extern long (*guest_adopt)(long start, const char *text, long size);
extern void (*guest_drop)(long code);
extern long (*guest_evaluate)(long code, long frame, long tstate, long next_instr);
extern long (*guest_set_param)(const char *text);

static unsigned long owner_thread;
static Py_ssize_t extra_index;
static long guest_frames, host_frames, handed_over;

static void
drop(void *extra)
{
    guest_drop((long)extra);
}

static long
code_of(_PyInterpreterFrame *frame)
{
    PyCodeObject *code = _PyFrame_GetCode(frame);
    void *extra = NULL;
    PyUnstable_Code_GetExtra((PyObject *)code, extra_index, &extra);
    if (extra != NULL) {
        return (long)extra;
    }
    PyObject *text = PyCode_GetCode(code);
    if (text == NULL) {
        PyErr_Clear();
        return 0;
    }
    long adopted = guest_adopt((long)_PyCode_CODE(code), PyBytes_AS_STRING(text), PyBytes_GET_SIZE(text));
    Py_DECREF(text);
    if (PyUnstable_Code_SetExtra((PyObject *)code, extra_index, (void *)adopted) < 0) {
        PyErr_Clear();
        guest_drop(adopted);
        return 0;
    }
    return adopted;
}

static PyObject *
evaluate(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag)
{
    long code = 0;
    if (!throwflag && PyThread_get_thread_ident() == owner_thread && !is_monitored(frame)) {
        code = code_of(frame);
    }
    if (code == 0) {
        host_frames++;
        return _PyEval_EvalFrameDefault(tstate, frame, throwflag);
    }
    if (_Py_EnterRecursiveCallTstate(tstate, "")) {
        _PyEval_FrameClearAndPop(tstate, frame);
        return NULL;
    }
    guest_frames++;
    _PyEntryFrame entry = {
        .frame = {
            .f_executable = PyStackRef_None,
            .f_funcobj = PyStackRef_None,
            .previous = tstate->current_frame,
            .instr_ptr = _PyFrame_GetBytecode(frame),
            .stackpointer = entry.stack,
            .owner = FRAME_OWNED_BY_INTERPRETER,
        },
        .stack = {PyStackRef_NULL},
    };
    frame->previous = &entry.frame;
    tstate->current_frame = frame;
    _Py_CODEUNIT *next_instr = label_start_frame(frame, NULL, tstate, NULL, 0);
    if (next_instr != NULL && guest_evaluate(code, (long)frame, (long)tstate, (long)next_instr) != 0) {
        handed_over++;
        hand_over(frame, tstate);
    }
    tstate->current_frame = entry.frame.previous;
    return PyStackRef_IsNull(entry.stack[0]) ? NULL : PyStackRef_AsPyObjectSteal(entry.stack[0]);
}

static PyObject *
enable(PyObject *module, PyObject *flag)
{
    _PyInterpreterState_SetEvalFrameFunc(PyInterpreterState_Get(), flag == Py_True ? evaluate : _PyEval_EvalFrameDefault);
    Py_RETURN_NONE;
}

static PyObject *
set_param(PyObject *module, PyObject *text)
{
    const char *param = PyUnicode_AsUTF8(text);
    if (param == NULL) {
        return NULL;
    }
    if (guest_set_param(param) != 0) {
        PyErr_SetObject(PyExc_ValueError, text);
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyObject *
stats(PyObject *module, PyObject *unused)
{
    PyObject *result = Py_BuildValue("{slslsl}", "guest_frames", guest_frames, "host_frames", host_frames, "handed_over", handed_over);
#ifdef COUNT_INSTRUCTIONS
    for (int op = 0; op < 256 && result != NULL; op++) {
        PyObject *count = counts[op] ? PyLong_FromLong(counts[op]) : NULL;
        if (count != NULL) {
            PyDict_SetItemString(result, _PyOpcode_OpName[op], count);
            Py_DECREF(count);
        }
    }
#endif
    return result;
}

static PyMethodDef methods[] = {
    {"enable", enable, METH_O},
    {"set_param", set_param, METH_O},
    {"stats", stats, METH_NOARGS},
    {NULL},
};

static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "rpycpython", NULL, -1, methods};

PyMODINIT_FUNC
PyInit_rpycpython(void)
{
    owner_thread = PyThread_get_thread_ident();
    extra_index = PyUnstable_Eval_RequestCodeExtraIndex(drop);
    if (extra_index < 0) {
        PyErr_SetString(PyExc_ImportError, "no free slot in code objects");
        return NULL;
    }
    rpython_startup_code();
    guest_start();
    return PyModule_Create(&definition);
}
