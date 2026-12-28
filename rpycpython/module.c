#include "bodies.h"
#include "pycore_debug_offsets.h"
#include "marshal.h"
#include "pycore_descrobject.h"
#include "pycore_moduleobject.h"

#ifdef Py_DEBUG
#define ABIFLAGS "d"
#else
#define ABIFLAGS ""
#endif

extern int rpython_startup_code(void);
extern void guest_start(void);
extern long (*guest_adopt)(long code, const char *text, long length);
extern void (*guest_drop)(long version);
extern long (*guest_evaluate)(long code, long frame, long tstate, long next_instr);
extern long (*guest_set_param)(const char *text);
enum {NOT_STARTED = 1};
extern void (*guest_changed)(long scope, long name);

static PyInterpreterState *home;
static PyThreadState *owner;
static long guest_frames, host_frames, handed_over;

enum {RECENT = 4096};
static uint64_t recent[RECENT];

static PyObject *consumers, *shims;

static void
drop_shims(uint32_t version)
{
    PyObject *raised = PyErr_GetRaisedException(), *key = PyLong_FromUnsignedLong(version);
    if (key == NULL || PyDict_Pop(shims, key, NULL) < 0) {
        PyErr_Clear();
    }
    Py_XDECREF(key);
    PyErr_SetRaisedException(raised);
}

static int
code_dies(PyCodeEvent event, PyCodeObject *code)
{
    if (event == PY_CODE_EVENT_DESTROY && code->co_version != 0) {
        recent[code->co_version % RECENT] = 0;
        if (!HOST_GENERATORS) {
            drop_shims(code->co_version);
        }
        guest_drop(code->co_version);
    }
    return 0;
}

static _Py_CODEUNIT *
text_of(PyCodeObject *code)
{
    _Py_CODEUNIT *text = calloc(Py_SIZE(code), sizeof(_Py_CODEUNIT));
    for (Py_ssize_t i = 0; text != NULL && i < Py_SIZE(code); i += 1 + _PyOpcode_Caches[text[i].op.code]) {
        text[i] = _Py_GetBaseCodeUnit(code, (int)i);
    }
    return text;
}

static long
code_of(PyCodeObject *code)
{
    uint32_t version = code->co_version;
    uint64_t *place = &recent[version % RECENT];
    if ((uint32_t)*place != version) {
        _Py_CODEUNIT *text = version == 0 ? NULL : text_of(code);
        if (text == NULL) {
            return 0;
        }
        long adopted = guest_adopt((long)code, (char *)text, Py_SIZE(code) * sizeof(_Py_CODEUNIT));
        free(text);
        *place = (uint64_t)adopted << 32 | version;
    }
    return (long)(*place >> 32);
}

static PyObject *
follow_step(PyObject *keys, PyObject *item)
{
    Py_ssize_t last = PyList_GET_SIZE(keys) - 1;
    PyObject *key = Py_NewRef(PyList_GET_ITEM(keys, last));
    if (PyList_SetSlice(keys, last, last + 1, NULL) < 0) {
        Py_CLEAR(key);
    }
    return key;
}

static PyObject *
follow(PyObject *module, PyObject *keys)
{
    static PyMethodDef step = {"follow_step", follow_step, METH_O};
    return PyList_Reverse(keys) < 0 ? NULL : PyCFunction_New(&step, keys);
}

void
guest_learn_consumers(const char *source)
{
    static PyMethodDef definition = {"follow", follow, METH_O};
    PyObject *scope = PyDict_New(), *builtins = PyDict_Copy(_PyInterpreterState_GET()->builtins_copy);
    PyObject *follower = PyCFunction_New(&definition, NULL), *code = Py_CompileString(source, "consumers.py", Py_file_input);
    if (scope == NULL || builtins == NULL || follower == NULL || code == NULL || PyDict_SetItemString(scope, "__builtins__", builtins) < 0 ||
        PyDict_SetItemString(scope, "follow", follower) < 0 || PyEval_EvalCode(code, scope, scope) == NULL) {
        PyErr_Print();
        Py_FatalError("the consumers do not compile");
    }
    consumers = PyDict_GetItemString(scope, "consumers");
}

static PyObject *
find_consumer(PyObject *callable)
{
    int may_be = PyCFunction_CheckExact(callable) || PyType_CheckExact(callable) || Py_IS_TYPE(callable, &PyMethodDescr_Type);
    return may_be ? PyDict_GetItem(consumers, callable) : NULL;
}

long
guest_is_consumer(long callable)
{
    return find_consumer((PyObject *)callable) != NULL;
}

static PyObject *
copy_as_shim(PyObject *function)
{
    PyObject *text = PyMarshal_WriteObjectToString(PyFunction_GET_CODE(function), Py_MARSHAL_VERSION);
    PyObject *code = text == NULL ? NULL : PyMarshal_ReadObjectFromString(PyBytes_AS_STRING(text), PyBytes_GET_SIZE(text));
    Py_XDECREF(text);
    if (code == NULL) {
        return NULL;
    }
    ((PyCodeObject *)code)->_co_firsttraceable = (int)Py_SIZE(code);
    ((PyCodeObject *)code)->co_flags |= CO_NO_MONITORING_EVENTS;
    PyObject *shim = PyFunction_New(code, PyFunction_GET_GLOBALS(function));
    Py_DECREF(code);
    if (shim != NULL) {
        PyObject *defaults = PyFunction_GET_DEFAULTS(function), *named = PyFunction_GET_KW_DEFAULTS(function);
        PyFunction_SetDefaults(shim, defaults == NULL ? Py_None : defaults);
        PyFunction_SetKwDefaults(shim, named == NULL ? Py_None : named);
    }
    return shim;
}

static int
takes(PyCodeObject *code, PyObject *defaults, int given, PyObject *names)
{
    int optional = defaults == NULL ? 0 : (int)PyTuple_GET_SIZE(defaults);
    if (given > code->co_argcount || given < code->co_argcount - optional) {
        return 0;
    }
    int first = given > code->co_posonlyargcount ? given : code->co_posonlyargcount;
    for (Py_ssize_t n = 0; names != NULL && n < PyTuple_GET_SIZE(names); n++) {
        int i = first, last = code->co_argcount + code->co_kwonlyargcount;
        while (i < last && !_PyUnicode_Equal(PyTuple_GET_ITEM(code->co_localsplusnames, i), PyTuple_GET_ITEM(names, n))) {
            i++;
        }
        if (i == last) {
            return 0;
        }
    }
    return 1;
}

static PyObject *
shim_for(PyObject *callable, uint32_t version, int given, int bound, PyObject *names)
{
    PyObject *function = version == 0 ? NULL : find_consumer(callable);
    if (function == NULL || bound != Py_IS_TYPE(callable, &PyMethodDescr_Type) ||
        !takes((PyCodeObject *)PyFunction_GET_CODE(function), PyFunction_GET_DEFAULTS(function), given + bound, names)) {
        return NULL;
    }
    PyObject *key = PyLong_FromUnsignedLong(version), *made = NULL, *shim = NULL;
    if (key != NULL && PyDict_SetDefaultRef(shims, key, Py_None, &made) >= 0) {
        if (made == Py_None) {
            Py_DECREF(made);
            made = PyDict_New();
            if (made != NULL && PyDict_SetItem(shims, key, made) < 0) {
                Py_CLEAR(made);
            }
        }
        shim = made == NULL ? NULL : PyDict_GetItem(made, callable);
        if (made != NULL && shim == NULL && (shim = copy_as_shim(function)) != NULL) {
            int failed = PyDict_SetItem(made, callable, shim);
            Py_DECREF(shim);
            shim = failed ? NULL : shim;
        }
    }
    Py_XDECREF(key);
    Py_XDECREF(made);
    PyErr_Clear();
    return shim;
}

long
guest_shim(long callable, long version, long given, long bound)
{
    PyObject *raised = PyErr_GetRaisedException();
    PyObject *shim = shim_for((PyObject *)callable, (uint32_t)version, (int)given, (int)bound, NULL);
    PyErr_SetRaisedException(raised);
    return (long)shim;
}

static uint32_t
version_of_callback(PyObject *items, PyObject *names, _PyStackRef *named)
{
    if (PyGen_CheckExact(items)) {
        return _PyFrame_GetCode(&((PyGenObject *)items)->gi_iframe)->co_version;
    }
    for (Py_ssize_t n = 0; names != NULL && n < PyTuple_GET_SIZE(names); n++) {
        PyObject *value = PyStackRef_AsPyObjectBorrow(named[n]);
        if (PyFunction_Check(value) && PyUnicode_EqualToUTF8(PyTuple_GET_ITEM(names, n), "key")) {
            return ((PyCodeObject *)PyFunction_GET_CODE(value))->co_version;
        }
    }
    return 0;
}

static void
skip_instrumentation(PyCodeObject *code, PyThreadState *tstate)
{
    if (!HOST_GENERATORS && code->co_flags & CO_NO_MONITORING_EVENTS && code != (PyCodeObject *)&_Py_InitCleanup) {
        code->_co_instrumentation_version = tstate->eval_breaker & ~_PY_EVAL_EVENTS_MASK;
    }
}

static PyObject *
evaluate_in_host(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag)
{
    skip_instrumentation(_PyFrame_GetCode(frame), tstate);
    return _PyEval_EvalFrameDefault(tstate, frame, throwflag);
}

static PyObject *evaluate(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag);

static void
replace_consumer(_PyInterpreterFrame *frame, int has_names, int given)
{
    _PyStackRef *arguments = frame->stackpointer - has_names - given;
    PyObject *names = has_names ? PyStackRef_AsPyObjectBorrow(frame->stackpointer[-1]) : NULL;
    int positional = given - (has_names ? (int)PyTuple_GET_SIZE(names) : 0);
    if (positional == 0 || _PyFrame_GetCode(frame)->co_flags & CO_NO_MONITORING_EVENTS ||
        _PyInterpreterState_GET()->eval_frame != evaluate) {
        return;
    }
    uint32_t version = version_of_callback(PyStackRef_AsPyObjectBorrow(arguments[0]), names, arguments + positional);
    PyObject *callable = version == 0 ? NULL : PyStackRef_AsPyObjectBorrow(arguments[-2]);
    int bound = !PyStackRef_IsNull(arguments[-1]);
    if (callable == NULL || (bound && (!Py_IS_TYPE(callable, &PyMethodDescr_Type) ||
                                       PyStackRef_TYPE(arguments[-1]) != PyDescr_TYPE(callable)))) {
        return;
    }
    PyObject *shim = shim_for(callable, version, positional, bound, names);
    if (shim != NULL) {
        _PyStackRef old = arguments[-2];
        arguments[-2] = PyStackRef_FromPyObjectNew(shim);
        PyStackRef_CLOSE(old);
    }
}

void
guest_replace_consumer(long frame, long given)
{
    replace_consumer((_PyInterpreterFrame *)frame, 0, (int)given);
}

void
guest_hand_over(long frame, long tstate)
{
    handed_over++;
    hand_over((_PyInterpreterFrame *)frame, (PyThreadState *)tstate);
}

long
guest_returned(long frame_word, long tstate_word, long next_instr)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    PyThreadState *tstate = (PyThreadState *)tstate_word;
    _PyStackRef *stack_pointer = _PyFrame_GetStackPointer(frame);
    return (long)(_PyErr_Occurred(tstate) ? failed(frame, stack_pointer, frame->instr_ptr, FAILED_error) :
                  next_instruction(frame, stack_pointer, tstate, (_Py_CODEUNIT *)next_instr, frame));
}

static inline void
enter(_PyEntryFrame *here, PyThreadState *tstate, _PyInterpreterFrame *frame)
{
    _PyInterpreterFrame *entry = &here->frame;
    entry->f_executable = PyStackRef_None;
    entry->previous = tstate->current_frame;
    entry->instr_ptr = _PyFrame_GetBytecode(frame);
    entry->stackpointer = here->stack;
    entry->owner = FRAME_OWNED_BY_INTERPRETER;
    entry->visited = 0;
    entry->return_offset = 0;
#ifdef Py_DEBUG
    entry->lltrace = 0;
#endif
    here->stack[0] = PyStackRef_NULL;
    frame->previous = entry;
}

static int
is_taken(PyCodeObject *code)
{
    return !HOST_GENERATORS || !(code->co_flags & (CO_GENERATOR | CO_COROUTINE | CO_ASYNC_GENERATOR));
}

static long
choose_code(PyThreadState *tstate, _PyInterpreterFrame *frame)
{
    if (is_monitored(frame)) {
        make_way();
        return 0;
    }
    return (IN_EVERY_THREAD ? tstate->interp == home : tstate == owner) && is_taken(_PyFrame_GetCode(frame)) ? code_of(_PyFrame_GetCode(frame)) : 0;
}

static void install(int guest);
static int choose(void *unused);

static void
run(long code, PyThreadState *tstate, _PyInterpreterFrame *frame)
{
    guest_frames++;
    int unseen = (_PyFrame_GetCode(frame)->co_flags & CO_NO_MONITORING_EVENTS) != 0;
    _PyInterpreterFrame *caller = frame->previous;
    tstate->current_frame = frame;
    tstate->py_recursion_remaining += unseen;
    long next_instr = (long)label_start_frame(frame, NULL, tstate, NULL, 0, frame, 1);
    long result = next_instr == 0 || next_instr & 1 ? 0 : guest_evaluate(code, (long)frame, (long)tstate, next_instr);
    if (result == NOT_STARTED) {
        install(0);
        guest_hand_over((long)frame, (long)tstate);
        choose(NULL);
    }
    else if (result != 0) {
        *caller->stackpointer++ = (_PyStackRef){.bits = (uintptr_t)result};
    }
    tstate->py_recursion_remaining -= unseen;
    tstate->current_frame = caller;
}

static void
tell_kind_of_return(PyThreadState *tstate, _PyInterpreterFrame *frame)
{
    ((_PyThreadStateImpl *)tstate)->generator_return_kind =
        _PyGen_GetGeneratorFromFrame(frame)->gi_frame_state == FRAME_CLEARED ? GENERATOR_RETURN : GENERATOR_YIELD;
}

static PyObject *
evaluate(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag)
{
    long code = throwflag ? 0 : choose_code(tstate, frame);
    if (code == 0) {
        host_frames++;
        return evaluate_in_host(tstate, frame, throwflag);
    }
    if (_Py_EnterRecursiveCallTstate(tstate, "")) {
        _PyEval_FrameClearAndPop(tstate, frame);
        return NULL;
    }
    int is_generator = frame->owner == FRAME_OWNED_BY_GENERATOR;
    _PyEntryFrame entry;
    enter(&entry, tstate, frame);
    run(code, tstate, frame);
    tstate->current_frame = entry.frame.previous;
    if (is_generator) {
        tell_kind_of_return(tstate, frame);
    }
    return PyStackRef_IsNull(entry.stack[0]) ? NULL : PyStackRef_AsPyObjectSteal(entry.stack[0]);
}

static _Py_CODEUNIT *
run_callee(_PyInterpreterFrame *callee, PyThreadState *tstate, _PyInterpreterFrame *entered)
{
    _PyInterpreterFrame *caller = callee->previous;
    long code = tstate->interp->eval_frame == evaluate ? choose_code(tstate, callee) : 0;
    if (code == 0) {
        tstate->current_frame = caller;
        skip_instrumentation(_PyFrame_GetCode(callee), tstate);
        PyObject *result = _PyEval_EvalFrame(tstate, callee, 0);
        if (result != NULL) {
            *caller->stackpointer++ = PyStackRef_FromPyObjectSteal(result);
        }
    }
    else if (_Py_EnterRecursiveCallTstate(tstate, "")) {
        tstate->current_frame = caller;
        _PyEval_FrameClearAndPop(tstate, callee);
    }
    else {
        run(code, tstate, callee);
    }
    if (caller != entered) {
        _PyInterpreterFrame *constructor = caller;
        caller = constructor->previous;
        constructor->instr_ptr += constructor->return_offset;
        hand_over(constructor, tstate);
    }
    _PyStackRef *stack_pointer = _PyFrame_GetStackPointer(caller);
    if (_PyErr_Occurred(tstate)) {
        return failed(caller, stack_pointer, caller->instr_ptr, FAILED_error);
    }
    return next_instruction(caller, stack_pointer, tstate, caller->instr_ptr + caller->return_offset, entered);
}

long
guest_unwind(long frame_word, long tstate, long failure)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    long failed = failure >> LABEL_SHIFT;
    _Py_CODEUNIT *next_instr = (_Py_CODEUNIT *)(failure & ((1L << LABEL_SHIFT) - 2));
    _PyStackRef *stack_pointer = failed < FAILED_exception_unwind ? _PyFrame_GetStackPointer(frame) : frame->stackpointer;
    _Py_CODEUNIT *next = NULL;
#define UNWIND(name) \
    if (failed == FAILED_##name) { \
        next = label_##name(frame, stack_pointer, (PyThreadState *)tstate, next_instr, 0, frame, 1); \
    } \
    else
    LABELS(UNWIND) {}
    return (long)next;
}

static long violations;
static struct {PyObject *object; long by;} notes[16];
static int noted;

static void
note(PyObject *object, long by)
{
    if (noted < 16) {
        notes[noted].object = object;
        notes[noted++].by = by;
    }
}

void
guest_start_notes(void)
{
    noted = 0;
}

long
guest_noted(long word)
{
    PyObject *object = (PyObject *)(word & ~3);
    long by = 0;
    for (int i = 0; i < noted && !_Py_IsImmortal(object); i++) {
        by += notes[i].object == object ? notes[i].by : 0;
    }
    return by;
}

static PyObject *
look_up(PyTypeObject *type, PyObject *name)
{
    struct type_cache *cache = &_PyInterpreterState_GET()->types.type_cache;
    size_t place = (type->tp_version_tag ^ (unsigned int)((Py_ssize_t)name >> 3)) & ((1 << MCACHE_SIZE_EXP) - 1);
    PyObject *before = cache->hashtable[place].name, *found = _PyType_Lookup(type, name);
    if (cache->hashtable[place].name != before) {
        note(before, -1);
        note(cache->hashtable[place].name, 1);
    }
    return found;
}

long
guest_known_word(long which)
{
    PyObject *builtins = _PyInterpreterState_GET()->builtins_copy;
    struct callable_cache *functions = &_PyInterpreterState_GET()->callable_cache;
    PyObject *known[] = {(PyObject *)&PyLong_Type, (PyObject *)&PyFloat_Type, Py_True, Py_False, Py_None,
                         (PyObject *)&PyFunction_Type, (PyObject *)&PyList_Type, (PyObject *)&PyTuple_Type,
                         (PyObject *)&PyUnicode_Type, (PyObject *)&PyRangeIter_Type, (PyObject *)&PyType_Type,
                         (PyObject *)&PyMethod_Type, (PyObject *)&_PyRuntime.tracemalloc.config.tracing,
                         (PyObject *)&PyDict_Type, (PyObject *)&PySet_Type, (PyObject *)&PyBytes_Type, (PyObject *)&PyFrozenSet_Type,
                         (PyObject *)&PyCFunction_Type, functions->len, functions->isinstance,
                         _PyType_Lookup(&PyDict_Type, &_Py_ID(get)), functions->list_append,
                         (PyObject *)_PyFunction_Vectorcall, (PyObject *)&PyGen_Type, (PyObject *)&PyCoro_Type,
                         PyDict_GetItemString(builtins, "next"), (PyObject *)evaluate, (PyObject *)&home->eval_frame,
                         (PyObject *)&PyRange_Type, (PyObject *)&PyModule_Type, (PyObject *)&PyMethodDescr_Type};
    return which < 2 || which >= 5 ? (long)known[which] : (long)PyStackRef_FromPyObjectSteal(known[which]).bits;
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
guest_deallocate(long word)
{
    _Py_Dealloc((PyObject *)word);
}

void
guest_add_total(long delta)
{
#ifdef Py_REF_DEBUG
    delta > 0 ? _Py_INCREF_IncRefTotal() : _Py_DECREF_DecRefTotal();
#endif
}

void
guest_retain_counted(long word)
{
    note((PyObject *)word, 1);
    Py_INCREF((PyObject *)word);
}

long
guest_character(long text, long i)
{
    Py_ssize_t length = PyUnicode_GET_LENGTH((PyObject *)text);
    if (i < 0) {
        i += length;
    }
    if (i < 0 || i >= length) {
        return 0;
    }
    Py_UCS4 character = PyUnicode_READ_CHAR((PyObject *)text, i);
    return character < 256 ? (long)_Py_LATIN1_CHR(character) : 0;
}

static Py_ssize_t
entry_at(PyDictKeysObject *keys, size_t i)
{
    int size = DK_LOG_SIZE(keys);
    return size < 8 ? ((int8_t *)keys->dk_indices)[i] : size < 16 ? ((int16_t *)keys->dk_indices)[i] :
           size < 32 ? ((int32_t *)keys->dk_indices)[i] : ((int64_t *)keys->dk_indices)[i];
}

enum {UNUSUAL = -2, UNKNOWN, DIFFERENT, SAME, PERTURB_SHIFT = 5, LINEAR_PROBES = 9};

static int
compare_keys(PyObject *key, PyObject *wanted, long number)
{
    if (PyUnicode_CheckExact(key)) {
        return wanted != NULL && _PyUnicode_Equal(key, wanted) ? SAME : DIFFERENT;
    }
    if (!PyLong_CheckExact(key)) {
        return UNKNOWN;
    }
    PyLongObject *other = (PyLongObject *)key;
    return wanted == NULL && _PyLong_IsCompact(other) && _PyLong_CompactValue(other) == number ? SAME : DIFFERENT;
}

static Py_hash_t
hash_of(PyObject *wanted, long number)
{
    if (wanted != NULL) {
        return PyObject_Hash(wanted);
    }
    return labs(number) >= (long)PyLong_BASE ? -1 : number == -1 ? -2 : number;
}

static long
find_place(PyDictObject *dict, PyObject *wanted, long number)
{
    PyDictKeysObject *keys = dict->ma_keys;
    Py_hash_t hash = hash_of(wanted, number);
    if (hash == -1) {
        return UNKNOWN;
    }
    size_t mask = DK_SIZE(keys) - 1, i = (size_t)hash & mask, perturb = hash;
    for (;; perturb >>= PERTURB_SHIFT, i = mask & (i * 5 + perturb + 1)) {
        Py_ssize_t at = entry_at(keys, i);
        if (at == DKIX_EMPTY) {
            return 0;
        }
        if (at < 0) {
            continue;
        }
        PyObject *key, **place;
        if (DK_IS_UNICODE(keys)) {
            PyDictUnicodeEntry *entry = &DK_UNICODE_ENTRIES(keys)[at];
            key = entry->me_key;
            place = dict->ma_values != NULL ? &dict->ma_values->values[at] : &entry->me_value;
            if (key != wanted && ((PyASCIIObject *)key)->hash != hash) {
                continue;
            }
        }
        else {
            PyDictKeyEntry *entry = &DK_ENTRIES(keys)[at];
            key = entry->me_key;
            place = &entry->me_value;
            if (entry->me_hash != hash) {
                continue;
            }
        }
        int same = key == wanted ? SAME : compare_keys(key, wanted, number);
        if (same != DIFFERENT) {
            return same == SAME ? (long)place : UNKNOWN;
        }
    }
}

long
guest_find_in_dict(long dict, long text, long number)
{
    long place = find_place((PyDictObject *)dict, (PyObject *)text, number);
    return place > 0 ? *(long *)place : place;
}

long
guest_place_in_dict(long word, long text, long number)
{
    PyDictObject *dict = (PyDictObject *)word;
    return dict->_ma_watcher_tag & DICT_WATCHER_MASK || dict->ma_values != NULL ? UNKNOWN : find_place(dict, (PyObject *)text, number);
}

long
guest_add_to_dict(long dict, long key, long value)
{
    PyObject *object = (PyObject *)(value & ~3);
    if (PyDict_SetItem((PyObject *)dict, (PyObject *)key, object) < 0) {
        PyErr_Clear();
        return UNKNOWN;
    }
    if (!(value & 1)) {
        Py_DECREF(object);
    }
    return 0;
}

long
guest_parameter(long word, long name)
{
    PyCodeObject *code = (PyCodeObject *)word;
    for (int i = 0; i < code->co_argcount + code->co_kwonlyargcount; i++) {
        PyObject *parameter = PyTuple_GET_ITEM(code->co_localsplusnames, i);
        if (parameter == (PyObject *)name) {
            return i < code->co_posonlyargcount ? UNUSUAL : i;
        }
        if (_PyUnicode_Equal(parameter, (PyObject *)name)) {
            return UNUSUAL;
        }
    }
    return UNKNOWN;
}

long
guest_special(long word, long which)
{
    PyTypeObject *type = (PyTypeObject *)word;
    PyObject *found = look_up(type, which ? &_Py_ID(__setitem__) : &_Py_ID(__getitem__));
    return found != NULL && PyFunction_Check(found) ? (long)found : 0;
}

void
guest_forget(long frame_word)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
    if (!PyErr_Occurred()) {
        _PyStackRef result = *--frame->stackpointer;
        PyStackRef_CLOSE(result);
    }
}

long
guest_find_in_set(long word, long text, long number)
{
    PySetObject *set = (PySetObject *)word;
    PyObject *wanted = (PyObject *)text;
    Py_hash_t hash = hash_of(wanted, number);
    if (hash == -1) {
        return UNKNOWN;
    }
    size_t mask = set->mask, i = (size_t)hash & mask, perturb = hash;
    for (;; perturb >>= PERTURB_SHIFT, i = (i * 5 + 1 + perturb) & mask) {
        size_t last = i + LINEAR_PROBES <= mask ? i + LINEAR_PROBES : i;
        for (size_t at = i; at <= last; at++) {
            setentry *entry = &set->table[at];
            if (entry->key == NULL) {
                return 0;
            }
            if (entry->hash == hash) {
                int same = entry->key == wanted ? SAME : compare_keys(entry->key, wanted, number);
                if (same != DIFFERENT) {
                    return same;
                }
            }
        }
    }
}

long
guest_is_kind(long kind, long wanted)
{
    PyTypeObject *type = (PyTypeObject *)kind;
    if (PyType_IsSubtype(type, (PyTypeObject *)wanted)) {
        return SAME;
    }
    if (type->tp_getattro != PyObject_GenericGetAttr && type->tp_getattro != PyType_Type.tp_getattro) {
        return UNKNOWN;
    }
    PyObject *order = type->tp_mro;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(order); i++) {
        PyTypeObject *base = (PyTypeObject *)PyTuple_GET_ITEM(order, i);
        if (base != &PyBaseObject_Type && guest_find_in_dict((long)_PyType_GetDict(base), (long)&_Py_ID(__class__), 0) != 0) {
            return UNKNOWN;
        }
    }
    return DIFFERENT;
}

static int
compares_by_identity(PyTypeObject *type)
{
    return type->tp_richcompare == PyBaseObject_Type.tp_richcompare || type->tp_richcompare == Py_TYPE(Py_None)->tp_richcompare;
}

long
guest_protocols(long word)
{
    PyTypeObject *type = (PyTypeObject *)word;
    int has_truth = type->tp_as_number && type->tp_as_number->nb_bool || type->tp_as_mapping && type->tp_as_mapping->mp_length ||
        type->tp_as_sequence && type->tp_as_sequence->sq_length;
    return !has_truth | compares_by_identity(type) << 1;
}

long
guest_constructor(long word)
{
    PyTypeObject *type = (PyTypeObject *)word;
    if (type->tp_new != PyBaseObject_Type.tp_new || type->tp_alloc != PyType_GenericAlloc || !PyType_HasFeature(type, Py_TPFLAGS_HEAPTYPE)) {
        return 0;
    }
    PyObject *init = look_up(type, &_Py_ID(__init__));
    return init != NULL && PyFunction_Check(init) ? (long)init : 0;
}

static long
made(void *object)
{
    if (object == NULL) {
        PyErr_Clear();
    }
    return (long)object;
}

long
guest_allocate(long type)
{
    return made(PyType_GenericAlloc((PyTypeObject *)type, 0));
}

long
guest_new_function(long code, long globals)
{
    if (((PyDictObject *)globals)->ma_keys->dk_kind == DICT_KEYS_GENERAL) {
        return 0;
    }
    PyObject *function = PyFunction_New((PyObject *)code, (PyObject *)globals);
    if (function != NULL) {
        _PyFunction_SetVersion((PyFunctionObject *)function, ((PyCodeObject *)code)->co_version);
    }
    return made(function);
}

long
guest_function_attribute(long which)
{
    return _Py_FunctionAttributeOffsets[which] / 8;
}

long
guest_new_generator(long function)
{
    return _PyThreadState_GET()->coroutine_origin_tracking_depth ? 0 : made(_Py_MakeCoro((PyFunctionObject *)function));
}

enum {NOTHING, ANYTHING, SMALL};
static const struct {const char *owners, *names; PyTypeObject *takes, *or_takes;} plain_functions[] = {
    {"str", "replace find rfind index rindex count startswith endswith strip lstrip rstrip removeprefix removesuffix partition rpartition "
            "split rsplit lower upper casefold isspace isprintable isalnum isalpha isdigit isidentifier", &PyUnicode_Type, &PyLong_Type},
    {"str", "join", &PyList_Type, &PyTuple_Type},
    {"list", "append", (PyTypeObject *)ANYTHING},
    {"list", "pop", &PyLong_Type},
    {"list", "extend", &PyList_Type, &PyTuple_Type},
    {"dict", "keys values items", (PyTypeObject *)ANYTHING},
    {"collections.deque", "pop popleft", (PyTypeObject *)ANYTHING},
    {"_io.BytesIO", "read tell", &PyLong_Type},
    {"_io.BytesIO", "write", &PyBytes_Type},
    {"re.Match", "start end span", &PyLong_Type},
    {"math", "acos acosh asin asinh atan atan2 atanh cbrt ceil copysign cos cosh degrees exp fabs floor fmod hypot isfinite isinf isnan log log10 "
             "log1p log2 pow radians sin sinh sqrt tan tanh", &PyFloat_Type},
    {"builtins", "abs", &PyFloat_Type, &PyLong_Type},
    {"builtins", "ord", &PyUnicode_Type, &PyBytes_Type},
    {"builtins", "len", &PyRange_Type},
    {"builtins", "callable", (PyTypeObject *)ANYTHING},
    {"posix", "fspath getpid", &PyUnicode_Type},
    {"time", "time_ns", (PyTypeObject *)ANYTHING},
    {"_thread", "get_ident", (PyTypeObject *)ANYTHING},
    {"array.array bytes", "__getitem__", &PyLong_Type},
    {"array.array", "__setitem__", &PyFloat_Type, &PyLong_Type},
    {"str bytes list tuple", "[:]", &PyLong_Type, &_PyNone_Type},
    {"int", "__add__ __sub__ __and__ __or__ __xor__ __lshift__ __rshift__ __invert__ __neg__", &PyLong_Type},
    {"bool", "__and__ __or__ __xor__", &PyBool_Type},
    {"float", "__floordiv__ __mod__", &PyFloat_Type},
    {"str", "__add__", &PyUnicode_Type},
    {"bytes", "__add__", &PyBytes_Type},
    {"list", "__add__", &PyList_Type},
    {"tuple", "__add__", &PyTuple_Type},
    {"str bytes list tuple", "__mul__", &PyLong_Type},
    {"range", "__new__", (PyTypeObject *)SMALL},
    {"float", "__new__", &PyFloat_Type, &PyLong_Type},
    {"int", "__new__", &PyLong_Type, &PyFloat_Type},
    {"list tuple enumerate reversed", "__new__", &PyList_Type, &PyTuple_Type},
    {"set dict", "__new__", NOTHING},
    {"set frozenset dict dict_keys dict_values dict_items list_iterator list_reverseiterator set_iterator enumerate callable_iterator itertools.chain "
     "itertools.batched", "__iter__", NOTHING},
    {"list_iterator list_reverseiterator set_iterator", "__next__", NOTHING},
};

static const char *
owner_of(PyMethodDef *definition, PyObject *owner)
{
    if (PyModule_Check(owner)) {
        PyModuleDef *module = _PyModule_GetDefOrNull(owner);
        for (PyMethodDef *each = module == NULL ? NULL : module->m_methods; each != NULL && each->ml_name != NULL; each++) {
            if (each == definition) {
                return module->m_name;
            }
        }
        return NULL;
    }
    PyTypeObject *type = (PyTypeObject *)owner;
    PyObject *name = PyUnicode_InternFromString(definition->ml_name);
    PyObject *found = name == NULL ? NULL : look_up(type, name);
    Py_XDECREF(name);
    return found != NULL && Py_IS_TYPE(found, &PyMethodDescr_Type) && ((PyMethodDescrObject *)found)->d_method == definition &&
        PyDescr_TYPE(found) == type && _PyType_HasFeature(type, Py_TPFLAGS_IMMUTABLETYPE) ? type->tp_name : NULL;
}

static int
is_among(const char *names, const char *name)
{
    size_t length = strlen(name);
    for (const char *at = strstr(names, name); at != NULL; at = strstr(at + 1, name)) {
        if ((at == names || at[-1] == ' ') && (at[length] == ' ' || at[length] == 0)) {
            return 1;
        }
    }
    return 0;
}

enum {NOT_PLAIN, TAKES_NONE, TAKES_ONE, TAKES_TWO, TAKES_MANY, TAKES_NAMES};
typedef struct Plain {
    long kind, takes, or_takes, function;
} Plain;

static long
admit(const char *owner, const char *name, long kind, void *function)
{
    static Plain answer;
    answer.kind = NOT_PLAIN;
    for (size_t i = 0; owner != NULL && function != NULL && i < Py_ARRAY_LENGTH(plain_functions); i++) {
        if (is_among(plain_functions[i].owners, owner) && is_among(plain_functions[i].names, name)) {
            answer = (Plain){kind, (long)plain_functions[i].takes, (long)plain_functions[i].or_takes, (long)function};
        }
    }
    return (long)&answer;
}

long
guest_plain_function(long word, long owner, long given)
{
    PyMethodDef *definition = (PyMethodDef *)word;
    int flags = definition->ml_flags & ~(METH_STATIC | METH_COEXIST);
    int kind = flags == (given ? METH_O : METH_NOARGS) && given < 2 ? TAKES_ONE : flags == METH_FASTCALL ? TAKES_MANY :
        flags == (METH_FASTCALL | METH_KEYWORDS) ? TAKES_NAMES : NOT_PLAIN;
    return admit(kind == NOT_PLAIN ? NULL : owner_of(definition, (PyObject *)owner), definition->ml_name, kind, definition->ml_meth);
}

static PyObject *
set_item(PyObject *container, PyObject *key, PyObject *value)
{
    return Py_TYPE(container)->tp_as_mapping->mp_ass_subscript(container, key, value) < 0 ? NULL : Py_None;
}

static PyObject *
slice_of(PyObject *container, PyObject *start, PyObject *stop)
{
    PyObject *slice = PySlice_New(start, stop, NULL);
    PyObject *part = slice == NULL ? NULL : Py_TYPE(container)->tp_as_mapping->mp_subscript(container, slice);
    Py_XDECREF(slice);
    return part;
}

static PyObject *
repeat(PyObject *sequence, PyObject *times)
{
    Py_ssize_t n = PyNumber_AsSsize_t(times, PyExc_OverflowError);
    return n == -1 && PyErr_Occurred() ? NULL : Py_TYPE(sequence)->tp_as_sequence->sq_repeat(sequence, n);
}

static PyObject *
next_of_list(PyObject *iterator)
{
    _PyListIterObject *it = (_PyListIterObject *)iterator;
    PyListObject *list = it->it_seq;
    return list != NULL && it->it_index < Py_SIZE(list) ? Py_NewRef(list->ob_item[it->it_index++]) : NULL;
}

static PyObject *
next_of_reversed_list(PyObject *iterator)
{
    struct {PyObject_HEAD Py_ssize_t index; PyListObject *list;} *it = (void *)iterator;
    return it->list != NULL && 0 <= it->index && it->index < Py_SIZE(it->list) ? Py_NewRef(it->list->ob_item[it->index--]) : NULL;
}

static PyObject *
next_of_set(PyObject *iterator)
{
    struct {PyObject_HEAD PySetObject *set; Py_ssize_t used, place, left;} *it = (void *)iterator;
    if (it->set == NULL || it->used != it->set->used) {
        return NULL;
    }
    for (Py_ssize_t i = it->place; i <= it->set->mask; i++) {
        setentry *entry = &it->set->table[i];
        if (entry->key != NULL && entry->hash != -1) {
            it->place = i + 1;
            it->left--;
            return Py_NewRef(entry->key);
        }
    }
    return NULL;
}

enum {SET_ITEM = NB_SUBSCR + 1, SLICE, INVERT, NEGATIVE, NEW, ITER, NEXT};

static const struct {const char *name; size_t offset;} number_slots[] = {
    [NB_ADD] = {"__add__", offsetof(PyNumberMethods, nb_add)}, [NB_SUBTRACT] = {"__sub__", offsetof(PyNumberMethods, nb_subtract)},
    [NB_MULTIPLY] = {"__mul__", offsetof(PyNumberMethods, nb_multiply)}, [NB_AND] = {"__and__", offsetof(PyNumberMethods, nb_and)},
    [NB_OR] = {"__or__", offsetof(PyNumberMethods, nb_or)}, [NB_XOR] = {"__xor__", offsetof(PyNumberMethods, nb_xor)},
    [NB_LSHIFT] = {"__lshift__", offsetof(PyNumberMethods, nb_lshift)}, [NB_RSHIFT] = {"__rshift__", offsetof(PyNumberMethods, nb_rshift)},
    [NB_FLOOR_DIVIDE] = {"__floordiv__", offsetof(PyNumberMethods, nb_floor_divide)},
    [NB_REMAINDER] = {"__mod__", offsetof(PyNumberMethods, nb_remainder)},
    [INVERT] = {"__invert__", offsetof(PyNumberMethods, nb_invert)}, [NEGATIVE] = {"__neg__", offsetof(PyNumberMethods, nb_negative)},
};

static long
admit_number(PyTypeObject *type, const char *owner, long which)
{
    PySequenceMethods *sequence = type->tp_as_sequence;
    if (NB_INPLACE_ADD <= which && which < NB_SUBSCR) {
        which = sequence != NULL && sequence->sq_inplace_concat != NULL ? NB_POWER : which - NB_INPLACE_ADD;
    }
    const char *name = number_slots[which].name;
    void *function = name == NULL || type->tp_as_number == NULL ? NULL : *(void **)((char *)type->tp_as_number + number_slots[which].offset);
    if (function == NULL && sequence != NULL && (which == NB_ADD || which == NB_MULTIPLY)) {
        function = which == NB_ADD ? (void *)sequence->sq_concat : (void *)repeat;
    }
    return admit(name == NULL ? NULL : owner, name, which > NB_SUBSCR ? TAKES_NONE : TAKES_ONE, function);
}

long
guest_plain_slot(long word, long which)
{
    PyTypeObject *type = (PyTypeObject *)word;
    PyMappingMethods *mapping = type->tp_as_mapping;
    const char *owner = _PyType_HasFeature(type, Py_TPFLAGS_IMMUTABLETYPE) ? type->tp_name : NULL;
    switch (which) {
    case NB_SUBSCR:
        return admit(owner, "__getitem__", TAKES_ONE, mapping == NULL ? NULL : mapping->mp_subscript);
    case SET_ITEM:
        return admit(owner, "__setitem__", TAKES_TWO, set_item);
    case SLICE:
        return admit(owner, "[:]", TAKES_TWO, type == &PyUnicode_Type ? _PyUnicode_BinarySlice : type == &PyList_Type ? _PyList_BinarySlice :
                     type == &PyTuple_Type ? _PyTuple_BinarySlice : slice_of);
    case NEW:
        return admit(owner, "__new__", TAKES_NAMES, type->tp_vectorcall);
    case ITER:
        return admit(owner, "__iter__", TAKES_NONE, type->tp_iter);
    case NEXT:
        return admit(owner, "__next__", TAKES_NONE, type == &PyListIter_Type ? next_of_list : type == &PyListRevIter_Type ? next_of_reversed_list :
                     type == &PySetIter_Type ? next_of_set : NULL);
    }
    return admit_number(type, owner, which);
}

static long
as_word(PyObject *result)
{
    return result == NULL ? 0 : (long)PyStackRef_FromPyObjectSteal(result).bits;
}

long
guest_call_with_none(long function, long receiver)
{
    return as_word(((unaryfunc)function)((PyObject *)receiver));
}

long
guest_call_with_one(long function, long receiver, long argument)
{
    return as_word(((PyCFunction)function)((PyObject *)receiver, (PyObject *)argument));
}

long
guest_call_with_two(long function, long receiver, long a, long b)
{
    return as_word(((ternaryfunc)function)((PyObject *)receiver, (PyObject *)a, (PyObject *)b));
}

long
guest_call_with_many(long function, long takes_names, long receiver, long n, long a, long b, long c)
{
    PyObject *arguments[] = {(PyObject *)a, (PyObject *)b, (PyObject *)c}, *self = (PyObject *)receiver;
    return as_word(takes_names ? ((PyCFunctionFastWithKeywords)function)(self, arguments, n, NULL) :
                   ((PyCFunctionFast)function)(self, arguments, n));
}

void
guest_stop(long word)
{
    PyObject *value = PyStackRef_AsPyObjectSteal((_PyStackRef){.bits = word});
    value == Py_None ? PyErr_SetNone(PyExc_StopIteration) : (void)_PyGen_SetStopIterationValue(value);
    Py_DECREF(value);
}

long
guest_new_tuple(long n, long a, long b, long c, long d)
{
    long items[] = {a, b, c, d};
    return made(_PyTuple_FromStackRefStealOnSuccess((_PyStackRef *)items, n));
}

long
guest_new_keywords(long n, long name0, long word0, long name1, long word1, long name2, long word2, long name3, long word3)
{
    long pairs[] = {name0, word0, name1, word1, name2, word2, name3, word3};
    PyObject *dict = PyDict_New();
    for (long i = 0; dict != NULL && i < n; i++) {
        if (PyDict_SetItem(dict, (PyObject *)pairs[2 * i], (PyObject *)(pairs[2 * i + 1] & ~3)) < 0) {
            Py_CLEAR(dict);
        }
    }
    return made(dict);
}

long
guest_new_dict(void)
{
    return made(PyDict_New());
}

long
guest_new_range_iterator(long range)
{
    return made(PyRange_Type.tp_iter((PyObject *)range));
}

long
guest_new_list(long n, long a, long b, long c, long d)
{
    long items[] = {a, b, c, d};
    return made(_PyList_FromStackRefStealOnSuccess((_PyStackRef *)items, n));
}

void
guest_constructed(long frame_word, long made)
{
    _PyInterpreterFrame *frame = (_PyInterpreterFrame *)frame_word;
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
    Py_DECREF((PyObject *)word);
}

enum {OTHER, FIELD, SLOT, METHOD, ATTRIBUTE, PROPERTY, CLASS, MODULE};
typedef struct Member {
    long kind, offset, values, word, keys, settable;
} Member;

static Member
member_of(PyTypeObject *type, PyObject *name)
{
    Member member = {.kind = OTHER, .settable = type->tp_setattro == PyObject_GenericSetAttr};
    PyObject *found = look_up(type, name);
    if (found != NULL && !_PyType_HasFeature(Py_TYPE(found), Py_TPFLAGS_IMMUTABLETYPE)) {
        return member;
    }
    if (type->tp_getattro == PyModule_Type.tp_getattro) {
        if (found == NULL || Py_TYPE(found)->tp_descr_set == NULL) {
            member.kind = MODULE;
            member.offset = offsetof(PyModuleObject, md_dict) / 8;
        }
        return member;
    }
    if (_PyType_HasFeature(type, Py_TPFLAGS_TYPE_SUBCLASS)) {
        if (type->tp_getattro == PyType_Type.tp_getattro &&
            (found == NULL || Py_TYPE(found)->tp_descr_set == NULL)) {
            member.kind = CLASS;
        }
        return member;
    }
    if (type->tp_getattro != PyObject_GenericGetAttr) {
        return member;
    }
    if (found != NULL && Py_TYPE(found)->tp_descr_set != NULL) {
        PyMemberDef *slot = Py_IS_TYPE(found, &PyMemberDescr_Type) ? ((PyMemberDescrObject *)found)->d_member : NULL;
        if (slot != NULL && PyType_IsSubtype(type, PyDescr_TYPE(found)) && slot->type == Py_T_OBJECT_EX && slot->flags == 0 && slot->offset % 8 == 0) {
            member.kind = SLOT;
            member.offset = slot->offset / 8;
        }
        if (Py_IS_TYPE(found, &PyProperty_Type)) {
            PyObject *getter = ((_PyPropertyObject *)found)->prop_get;
            if (getter != NULL && PyFunction_Check(getter)) {
                member.kind = PROPERTY;
                member.word = (long)getter;
            }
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

long
guest_class_member(long type, long name)
{
    static Member member;
    PyTypeObject *cls = (PyTypeObject *)type;
    PyObject *found = look_up(cls, (PyObject *)name);
    member = (Member){.kind = OTHER};
    if (found != NULL) {
        PyTypeObject *kind = Py_TYPE(found);
        if (kind->tp_descr_set == NULL &&
            (_PyType_HasFeature(kind, Py_TPFLAGS_IMMUTABLETYPE) ?
             kind->tp_descr_get == NULL || _PyType_HasFeature(kind, Py_TPFLAGS_METHOD_DESCRIPTOR) :
             kind == cls && kind->tp_descr_get == NULL)) {
            member.kind = ATTRIBUTE;
            member.word = (long)found;
        }
    }
    return (long)&member;
}

long
guest_hash(long name)
{
    return PyObject_Hash((PyObject *)name);
}

static int
changed(PyDict_WatchEvent event, PyObject *dict, PyObject *key, PyObject *value)
{
    guest_changed((long)dict, key != NULL && PyUnicode_CheckExact(key) ? guest_hash((long)key) : 0);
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

void
guest_report(long op, long skipped)
{
    violations++;
    fprintf(stderr, "check: %s: %s in %s\n",
            skipped ? "a shortcut serves a type that it does not state" : "a declined shortcut changed something", _PyOpcode_OpName[op],
            PyUnicode_AsUTF8(_PyFrame_GetCode(_PyThreadState_GET()->current_frame)->co_qualname));
}

static int wanted;

static int
is_watched(PyInterpreterState *interp)
{
    for (int tool = 0; tool < PY_MONITORING_SYS_PROFILE_ID; tool++) {
        for (int event = 0; event < _PY_MONITORING_EVENTS; event++) {
            if (interp->monitoring_callables[tool][event] != NULL) {
                return 1;
            }
        }
    }
    return interp->sys_profiling_threads != 0 || interp->sys_tracing_threads != 0;
}

static void
install(int guest)
{
    _PyFrameEvalFunction now = _PyInterpreterState_GetEvalFrameFunc(home);
    if (now == evaluate || now == _PyEval_EvalFrameDefault) {
        _PyInterpreterState_SetEvalFrameFunc(home, guest ? evaluate : _PyEval_EvalFrameDefault);
        _PyInterpreterState_SetEvalFrameAllowSpecialization(home, guest);
    }
}

static int
choose(void *unused)
{
    install(wanted && !is_watched(home));
    return 0;
}

static int
hear(const char *event, PyObject *args, void *unused)
{
    if (strcmp(event, "sys.monitoring.register_callback") == 0 || strcmp(event, "sys.setprofile") == 0 ||
        strcmp(event, "sys.settrace") == 0) {
        Py_AddPendingCall(choose, NULL);
    }
    return 0;
}

static void
make_way(void)
{
    static int hears;
    if (!is_watched(home)) {
        return;
    }
    install(0);
    if (!hears) {
        hears = 1;
        if (PySys_AddAuditHook(hear, NULL) < 0) {
            PyErr_Clear();
        }
    }
}

static PyObject *
enable(PyObject *module, PyObject *flag)
{
    wanted = flag == Py_True;
    choose(NULL);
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
    {"stats", stats, METH_NOARGS},
    {NULL},
};

static struct PyModuleDef definition = {PyModuleDef_HEAD_INIT, "rpycpython", NULL, -1, methods};

static int
is_known_layout(void)
{
    static const _Py_DebugOffsets layout = _Py_DebugOffsets_INIT(_Py_Debug_Cookie);
    static const int64_t jit_tracer_state = offsetof(_PyThreadStateImpl, lazy_imports) >
        offsetof(_PyThreadStateImpl, mem_free_queue) + sizeof(struct llist_node) ? -(int64_t)sizeof(void *) : (int64_t)sizeof(void *);
    _Py_DebugOffsets host = _PyRuntime.debug_offsets;
    if ((int64_t)(host.interpreter_state.size - layout.interpreter_state.size) == jit_tracer_state) {
        host.interpreter_state.size -= jit_tracer_state;
        host.runtime_state.size -= jit_tracer_state;
    }
    const uint64_t *ours = (const uint64_t *)&layout, *theirs = (const uint64_t *)&host;
    for (size_t word = 0; word < sizeof layout / sizeof *ours; word++) {
        if (ours[word] != theirs[word]) {
            PyErr_Format(PyExc_ImportError, "this CPython %s was built with other options than the one this library is made for: "
                         "word %zu of _PyRuntime.debug_offsets is %llu, not %llu", PY_VERSION, word,
                         (unsigned long long)theirs[word], (unsigned long long)ours[word]);
            return 0;
        }
    }
    return 1;
}

static int
is_known_host(void)
{
    PyObject *flags = PySys_GetObject("abiflags");
    if (Py_Version == PY_VERSION_HEX && flags != NULL && PyUnicode_EqualToUTF8(flags, ABIFLAGS)) {
        return is_known_layout();
    }
    PyErr_Format(PyExc_ImportError, "made for CPython %s with the flags '%s'; this is %s with '%S'",
                 PY_VERSION, ABIFLAGS, Py_GetVersion(), flags);
    return 0;
}

PyMODINIT_FUNC
PyInit_rpycpython(void)
{
    if (!is_known_host()) {
        return NULL;
    }
    owner = PyThreadState_Get();
    home = owner->interp;
    shims = PyDict_New();
    if (shims == NULL || PyCode_AddWatcher(code_dies) < 0) {
        return NULL;
    }
    rpython_startup_code();
    guest_start();
    return PyModule_Create(&definition);
}
