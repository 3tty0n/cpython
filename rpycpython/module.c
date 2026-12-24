#include "bodies.h"

extern int rpython_startup_code(void);
extern void guest_start(void);
extern long (*guest_adopt)(long start, const char *text, long length, long size, long stack, long consts, long constants);
extern void (*guest_drop)(long code);
extern long (*guest_evaluate)(long code, long frame, long tstate, long next_instr);
extern long (*guest_set_param)(const char *text);
extern void (*guest_describe)(const char *text);
extern void (*guest_check)(long level);

static unsigned long owner_thread;
static PyInterpreterState *owner_interpreter;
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
    long adopted = guest_adopt((long)_PyCode_CODE(code), PyBytes_AS_STRING(text), PyBytes_GET_SIZE(text),
                               code->co_nlocalsplus + code->co_stacksize, code->co_nlocalsplus, (long)code->co_consts,
                               PyTuple_GET_SIZE(code->co_consts));
    Py_DECREF(text);
    if (PyUnstable_Code_SetExtra((PyObject *)code, extra_index, (void *)adopted) < 0) {
        PyErr_Clear();
        guest_drop(adopted);
        return 0;
    }
    return adopted;
}

static int
caller_is_shown(PyThreadState *tstate)
{
    if (running->frame != tstate->current_frame || running->frame->frame_obj == NULL || running->shown) {
        return 0;
    }
    running->shown = 1;
    return 1;
}

static PyObject *
evaluate(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag)
{
    long code = 0;
    if (running != NULL && (frame->frame_obj != NULL || caller_is_shown(tstate))) {
        guest_complete();
    }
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
    Activation here = {
        .entry.frame = {
            .f_executable = PyStackRef_None,
            .f_funcobj = PyStackRef_None,
            .previous = tstate->current_frame,
            .instr_ptr = _PyFrame_GetBytecode(frame),
            .stackpointer = here.entry.stack,
            .owner = FRAME_OWNED_BY_INTERPRETER,
        },
        .entry.stack = {PyStackRef_NULL},
        .outer = running,
        .frame = frame,
    };
    running = &here;
    frame->previous = &here.entry.frame;
    tstate->current_frame = frame;
    _Py_CODEUNIT *next_instr = label_start_frame(frame, NULL, tstate, NULL, 0, 1);
    if (next_instr != NULL && guest_evaluate(code, (long)frame, (long)tstate, (long)next_instr) != 0) {
        handed_over++;
        hand_over(frame, tstate);
    }
    running = here.outer;
    tstate->current_frame = here.entry.frame.previous;
    return PyStackRef_IsNull(here.entry.stack[0]) ? NULL : PyStackRef_AsPyObjectSteal(here.entry.stack[0]);
}

long
guest_unwind(long frame_word, long tstate, long next_instr)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    _PyStackRef *stack_pointer = running->failed < FAILED_exception_unwind ? _PyFrame_GetStackPointer(frame) : frame->stackpointer;
    _Py_CODEUNIT *next = NULL;
#define UNWIND(name) \
    if (running->failed == FAILED_##name) { \
        next = label_##name(frame, stack_pointer, (PyThreadState *)tstate, (_Py_CODEUNIT *)next_instr, 0, 1); \
    } \
    else
    LABELS(UNWIND) {}
    running->shown = next != NULL && frame->frame_obj != NULL;
    return (long)next;
}

static PyObject sentinel;
static PyTypeObject Hidden = {PyVarObject_HEAD_INIT(NULL, 0) "hidden", sizeof(PyObject)};
static long violations;

long
guest_known_word(long which)
{
    PyObject *known[] = {(PyObject *)&PyLong_Type, (PyObject *)&PyFloat_Type, Py_True, Py_False, Py_None};
    if (which == 5 || which == 6) {
        hole = which == 5 ? PyStackRef_NULL.bits : (uintptr_t)&sentinel | Py_TAG_REFCNT;
        return (long)hole;
    }
    return which < 2 ? (long)known[which] : (long)PyStackRef_FromPyObjectSteal(known[which]).bits;
}

long
guest_constant(long consts, long i)
{
    PyObject *constant = consts ? PyTuple_GET_ITEM((PyObject *)consts, i) : _PyInterpreterState_GET()->common_consts[i];
    return (long)PyStackRef_FromPyObjectBorrow(constant).bits;
}

static long
box(PyObject *number, long owners)
{
    if (number == NULL) {
        Py_FatalError("no memory for a number");
    }
    _PyStackRef ref = PyStackRef_FromPyObjectSteal(number);
    if (PyStackRef_RefcountOnObject(ref)) {
        for (long i = 1; i < owners; i++) {
            Py_INCREF(number);
        }
    }
    return (long)ref.bits;
}

long
guest_box_int(long value, long owners)
{
    return box(PyLong_FromLong(value), owners);
}

long
guest_box_float(double value, long owners)
{
    return box(PyFloat_FromDouble(value), owners);
}

void
guest_release(long word)
{
    Py_DECREF((PyObject *)word);
}

void
guest_retain_counted(long word)
{
    Py_INCREF((PyObject *)word);
}

long
guest_hole_seen(void)
{
    int seen = Py_REFCNT(&sentinel) != 1 << 20;
    Py_SET_REFCNT(&sentinel, 1 << 20);
    return seen;
}

void
guest_report(long kind, long op)
{
    violations++;
    fprintf(stderr, "check: %s %s in %s\n", kind ? "a hole was read in" : "a declined shortcut changed something:",
            _PyOpcode_OpName[op], PyUnicode_AsUTF8(_PyFrame_GetCode(running->frame)->co_qualname));
}

static void
show_frames(void)
{
    if (running != NULL && PyInterpreterState_Get() == owner_interpreter) {
        guest_complete();
    }
}

typedef PyObject *(*Reader)(void *, void *, void *, void *);
#define CALLER_READERS(F) F(locals) F(vars) F(dir) F(eval) F(exec)
#define READER(name) \
    static Reader read_##name; \
    static PyObject * \
    show_and_##name(void *module, void *args, void *count, void *names) \
    { \
        show_frames(); \
        return read_##name(module, args, count, names); \
    }
CALLER_READERS(READER)

static int
audit(const char *event, PyObject *args, void *unused)
{
    int frame = strcmp(event, "sys._getframe") == 0 || strcmp(event, "sys._current_frames") == 0;
    if (!frame && strcmp(event, "object.__getattr__") == 0) {
        const char *name = PyUnicode_AsUTF8(PyTuple_GET_ITEM(args, 1));
        frame = name != NULL && strstr(name, "_frame") != NULL;
    }
    if (frame) {
        show_frames();
    }
    return 0;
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
describe(PyObject *module, PyObject *text)
{
    guest_describe(PyUnicode_AsUTF8(text));
    Py_RETURN_NONE;
}

static PyObject *
check(PyObject *module, PyObject *level)
{
    guest_check(PyLong_AsLong(level));
    Py_RETURN_NONE;
}

static PyObject *
stats(PyObject *module, PyObject *unused)
{
    PyObject *result = Py_BuildValue("{slslslsl}", "guest_frames", guest_frames, "host_frames", host_frames, "handed_over", handed_over,
                                     "violations", violations);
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
    {"describe", describe, METH_O},
    {"check", check, METH_O},
    {"stats", stats, METH_NOARGS},
    {NULL},
};

static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "rpycpython", NULL, -1, methods};

PyMODINIT_FUNC
PyInit_rpycpython(void)
{
    owner_thread = PyThread_get_thread_ident();
    owner_interpreter = PyInterpreterState_Get();
    extra_index = PyUnstable_Eval_RequestCodeExtraIndex(drop);
    if (extra_index < 0) {
        PyErr_SetString(PyExc_ImportError, "no free slot in code objects");
        return NULL;
    }
    if (PyType_Ready(&Hidden) < 0 || PySys_AddAuditHook(audit, NULL) < 0) {
        return NULL;
    }
    Py_SET_TYPE(&sentinel, &Hidden);
    Py_SET_REFCNT(&sentinel, 1 << 20);
#define SHOW_FIRST(name) { \
        PyMethodDef *method = ((PyCFunctionObject *)PyDict_GetItemString(PyEval_GetBuiltins(), #name))->m_ml; \
        read_##name = (Reader)method->ml_meth; \
        method->ml_meth = (PyCFunction)show_and_##name; \
    }
    CALLER_READERS(SHOW_FIRST)
    rpython_startup_code();
    guest_start();
    return PyModule_Create(&definition);
}
