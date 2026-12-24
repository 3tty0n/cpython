#include "bodies.h"

extern int rpython_startup_code(void);
extern void guest_start(void);
extern long (*guest_adopt)(long code, const char *text, long length);
extern void (*guest_drop)(long code);
extern long (*guest_evaluate)(long code, long frame, long tstate, long next_instr);
extern long (*guest_set_param)(const char *text);
enum {NOT_STARTED = 1};
extern void (*guest_changed)(long scope, long name);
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
code_of(PyCodeObject *code)
{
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
    long adopted = guest_adopt((long)code, PyBytes_AS_STRING(text), PyBytes_GET_SIZE(text));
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
    if (running->frame != tstate->current_frame || running->object == running->frame->frame_obj) {
        return 0;
    }
    begin(running->frame);
    return 1;
}

void
guest_hand_over(long frame, long tstate)
{
    handed_over++;
    guest_complete();
    hand_over((_PyInterpreterFrame *)frame, (PyThreadState *)tstate);
}

long
guest_returned(long frame_word, long tstate_word, long next_instr)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    PyThreadState *tstate = (PyThreadState *)tstate_word;
    begin(frame);
    _PyStackRef *stack_pointer = _PyFrame_GetStackPointer(frame);
    return (long)(_PyErr_Occurred(tstate) ? failed(frame, stack_pointer, frame->instr_ptr, FAILED_error) :
                  next_instruction(frame, stack_pointer, tstate, (_Py_CODEUNIT *)next_instr));
}

static PyObject *
evaluate(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag)
{
    long code = 0;
    if (running != NULL && (frame->frame_obj != NULL || caller_is_shown(tstate))) {
        guest_complete();
    }
    if (!throwflag && PyThread_get_thread_ident() == owner_thread && !is_monitored(frame)) {
        code = code_of(_PyFrame_GetCode(frame));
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
    long result = next_instr == NULL ? 0 : guest_evaluate(code, (long)frame, (long)tstate, (long)next_instr);
    if (result == NOT_STARTED) {
        guest_hand_over((long)frame, (long)tstate);
    }
    else if (result != 0) {
        here.entry.stack[0].bits = (uintptr_t)result;
    }
    running = here.outer;
    tstate->current_frame = here.entry.frame.previous;
    return PyStackRef_IsNull(here.entry.stack[0]) ? NULL : PyStackRef_AsPyObjectSteal(here.entry.stack[0]);
}

long
guest_unwind(long frame_word, long tstate, long next_instr)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    begin(frame);
    _PyStackRef *stack_pointer = running->failed < FAILED_exception_unwind ? _PyFrame_GetStackPointer(frame) : frame->stackpointer;
    _Py_CODEUNIT *next = NULL;
#define UNWIND(name) \
    if (running->failed == FAILED_##name) { \
        next = label_##name(frame, stack_pointer, (PyThreadState *)tstate, (_Py_CODEUNIT *)next_instr, 0, 1); \
    } \
    else
    LABELS(UNWIND) {}
    return (long)next;
}

static PyObject sentinel;
static PyTypeObject Hidden = {PyVarObject_HEAD_INIT(NULL, 0) "hidden", sizeof(PyObject)};
static long violations;

long
guest_known_word(long which)
{
    PyObject *known[] = {(PyObject *)&PyLong_Type, (PyObject *)&PyFloat_Type, Py_True, Py_False, Py_None, NULL, NULL,
                         (PyObject *)&PyFunction_Type, (PyObject *)&PyList_Type, (PyObject *)&PyTuple_Type,
                         (PyObject *)&PyUnicode_Type, (PyObject *)&PyRangeIter_Type, (PyObject *)&PyType_Type,
                         (PyObject *)&PyMethod_Type};
    if (which == 5 || which == 6) {
        hole = which == 5 ? PyStackRef_NULL.bits : (uintptr_t)&sentinel | Py_TAG_REFCNT;
        return (long)hole;
    }
    return which < 2 || which >= 7 ? (long)known[which] : (long)PyStackRef_FromPyObjectSteal(known[which]).bits;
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
guest_constructor(long word)
{
    PyTypeObject *type = (PyTypeObject *)word;
    if (type->tp_new != PyBaseObject_Type.tp_new || type->tp_alloc != PyType_GenericAlloc || !PyType_HasFeature(type, Py_TPFLAGS_HEAPTYPE)) {
        return 0;
    }
    PyObject *init = _PyType_Lookup(type, &_Py_ID(__init__));
    return init != NULL && PyFunction_Check(init) ? (long)init : 0;
}

long
guest_allocate(long type)
{
    PyObject *made = PyType_GenericAlloc((PyTypeObject *)type, 0);
    if (made == NULL) {
        PyErr_Clear();
    }
    return (long)made;
}

void
guest_constructed(long frame_word, long made)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    begin(frame);
    if (!PyErr_Occurred()) {
        _PyStackRef result = *--frame->stackpointer;
        if (PyStackRef_IsNone(result)) {
            *frame->stackpointer++ = PyStackRef_FromPyObjectSteal((PyObject *)made);
            return;
        }
        PyErr_Format(PyExc_TypeError, "__init__() should return None, not '%.200s'", Py_TYPE(PyStackRef_AsPyObjectBorrow(result))->tp_name);
        PyStackRef_CLOSE(result);
    }
    PyObject *raised = PyErr_GetRaisedException();
    Py_DECREF((PyObject *)made);
    PyErr_SetRaisedException(raised);
}

long
guest_same_text(long a, long b)
{
    return _PyUnicode_Equal((PyObject *)a, (PyObject *)b);
}

void
guest_dispose(long word)
{
    begin(_PyThreadState_GET()->current_frame);
    Py_DECREF((PyObject *)word);
}

enum {OTHER, FIELD, SLOT, METHOD, ATTRIBUTE};
typedef struct Member {
    long kind, offset, values, word, keys, settable;
} Member;

static Member
member_of(PyTypeObject *type, PyObject *name)
{
    Member member = {.kind = OTHER, .settable = type->tp_setattro == PyObject_GenericSetAttr};
    PyObject *found = _PyType_Lookup(type, name);
    if (type->tp_getattro != PyObject_GenericGetAttr ||
        (found != NULL && !_PyType_HasFeature(Py_TYPE(found), Py_TPFLAGS_IMMUTABLETYPE))) {
        return member;
    }
    if (found != NULL && Py_TYPE(found)->tp_descr_set != NULL) {
        PyMemberDef *slot = Py_IS_TYPE(found, &PyMemberDescr_Type) ? ((PyMemberDescrObject *)found)->d_member : NULL;
        if (slot != NULL && PyType_IsSubtype(type, PyDescr_TYPE(found)) && slot->type == Py_T_OBJECT_EX && slot->flags == 0 && slot->offset % 8 == 0) {
            member.kind = SLOT;
            member.offset = slot->offset / 8;
        }
        return member;
    }
    if (type->tp_flags & Py_TPFLAGS_INLINE_VALUES) {
        PyDictKeysObject *keys = ((PyHeapTypeObject *)type)->ht_cached_keys;
        Py_ssize_t index = _PyDictKeys_StringLookupSplit(keys, name);
        member.values = type->tp_basicsize / 8;
        if (index >= 0) {
            member.kind = FIELD;
            member.offset = member.values + offsetof(PyDictValues, values) / 8 + index;
            return member;
        }
        if (index != DKIX_EMPTY) {
            return member;
        }
        member.keys = (long)&keys->dk_version;
    }
    else if (type->tp_dictoffset != 0 || type->tp_flags & Py_TPFLAGS_MANAGED_DICT) {
        return member;
    }
    if (found != NULL) {
        member.word = (long)found;
        member.kind = _PyType_HasFeature(Py_TYPE(found), Py_TPFLAGS_METHOD_DESCRIPTOR) ? METHOD :
            Py_TYPE(found)->tp_descr_get == NULL ? ATTRIBUTE : OTHER;
    }
    return member;
}

long
guest_member(long type, long name)
{
    static Member member;
    member = member_of((PyTypeObject *)type, (PyObject *)name);
    return (long)&member;
}

static int
changed(PyDict_WatchEvent event, PyObject *dict, PyObject *key, PyObject *value)
{
    guest_changed((long)dict, (long)key);
    return 0;
}

static int
watch(PyObject *dict)
{
    static int watcher = -1;
    if (watcher < 0) {
        watcher = PyDict_AddWatcher(changed);
    }
    return watcher >= 0 && PyDict_CheckExact(dict) && ((PyDictObject *)dict)->ma_keys->dk_kind != DICT_KEYS_GENERAL &&
        PyDict_Watch(watcher, dict) == 0;
}

long
guest_binding(long globals, long builtins, long name)
{
    PyObject *raised = PyErr_GetRaisedException();
    PyObject *value = NULL;
    if (watch((PyObject *)globals) && watch((PyObject *)builtins)) {
        value = PyDict_GetItemWithError((PyObject *)globals, (PyObject *)name);
        if (value == NULL) {
            value = PyDict_GetItemWithError((PyObject *)builtins, (PyObject *)name);
        }
    }
    PyErr_SetRaisedException(raised);
    return value != NULL && PyLazyImport_CheckExact(value) ? 0 : (long)value;
}

long
guest_keys_version(long address)
{
    PyDictKeysObject *keys = (PyDictKeysObject *)(address - offsetof(PyDictKeysObject, dk_version));
    return (int32_t)_PyDictKeys_GetVersionForCurrentState(_PyInterpreterState_GET(), keys);
}

void
guest_order(long values, long index)
{
    _PyDictValues_AddToInsertionOrder((PyDictValues *)values, index);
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
