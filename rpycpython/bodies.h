#include "pyconfig.h"
#undef _Py_TAIL_CALL_INTERP
#if !defined(NDEBUG) && !defined(Py_DEBUG)
#define NDEBUG
#endif
#define Py_BUILD_CORE 1
#define Py_BUILD_CORE_MODULE 1
#include "../Python/ceval.h"
#undef _Py_TIER2
#include "../Python/ceval_macros.h"

#undef TARGET
#undef LABEL
#undef DISPATCH
#undef DISPATCH_SAME_OPARG
#undef DISPATCH_GOTO
#undef DISPATCH_GOTO_NON_TRACING
#undef DISPATCH_INLINED
#undef JUMP_TO_LABEL
#undef JUMP_TO_PREDICTED
#undef IS_PEP523_HOOKED
#undef IS_JIT_TRACING
#undef STOP_TRACING
#undef ENABLE_SPECIALIZATION
#undef TAIL_CALL_PARAMS
#undef Py_PRESERVE_NONE_CC

#define _Py_TAIL_CALL_INTERP 1
#define ENABLE_SPECIALIZATION SPECIALISED_BODIES
#define IS_PEP523_HOOKED(tstate) (!MOVED_ARGUMENTS || opcode == SEND || opcode == SEND_GEN || opcode == FOR_ITER || opcode == FOR_ITER_GEN)
#define IS_JIT_TRACING() 0
#define STOP_TRACING() ((void)0)

#ifdef Py_DEBUG
static inline _Py_CODEUNIT
consumer_unit(PyCodeObject *code, int i)
{
    _Py_CODEUNIT unit = _Py_GetBaseCodeUnit(code, i);
    if (unit.op.code == CALL) {
        unit.op.code = FOR_ITER;
    }
    return unit;
}
#define _Py_GetBaseCodeUnit consumer_unit
#endif

#define UNREACHED() __builtin_trap()
#define DISPATCH_SAME_OPARG() return instruction_funcptr_handler_table[next_instr->op.code](frame, stack_pointer, tstate, next_instr, oparg)
#define DISPATCH_GOTO() UNREACHED()
#define DISPATCH_GOTO_NON_TRACING() UNREACHED()
#define DISPATCH_INLINED(callee) \
    _PyFrame_SetStackPointer(frame, stack_pointer); \
    return run_callee(callee, tstate)
#define JUMP_TO_PREDICTED(name) return _TAIL_CALL_##name(frame, stack_pointer, tstate, this_instr, oparg)

#define PARAMS _PyInterpreterFrame *frame, _PyStackRef *stack_pointer, PyThreadState *tstate, _Py_CODEUNIT *next_instr, int oparg
#define TAIL_CALL_PARAMS PARAMS
#define Py_PRESERVE_NONE_CC
typedef _Py_CODEUNIT *(*py_tail_call_funcptr)(PARAMS);
#define LABELS(F) F(pop_2_error) F(pop_1_error) F(error) F(stop_tracing) F(exception_unwind) F(exit_unwind) F(exit_unwind_notrace) F(start_frame)
#define LABEL(name) __attribute__((unused)) static _Py_CODEUNIT *label_##name(PARAMS, int in_label)
#define JUMP_TO_LABEL(name) \
    return in_label && frame == running->frame ? label_##name(frame, stack_pointer, tstate, next_instr, oparg, 1) : failed(frame, stack_pointer, next_instr, FAILED_##name)
#define TARGET(name) \
    __attribute__((visibility("hidden"))) long body_##name(long frame, long tstate, long next_instr, long oparg) \
    { \
        int now = ((_Py_CODEUNIT *)next_instr)->op.code; \
        COUNT(_PyOpcode_Deopt[now] == name ? now : name); \
        begin((_PyInterpreterFrame *)frame); \
        if (!HOST_GENERATORS && name == CALL_KW) { \
            replace_consumer((_PyInterpreterFrame *)frame, 1, (int)oparg); \
        } \
        if (name == RESUME) { \
            skip_instrumentation(_PyFrame_GetCode((_PyInterpreterFrame *)frame), (PyThreadState *)tstate); \
        } \
        return (long)(SPECIALISED_BODIES && _PyOpcode_Deopt[now] == name ? instruction_funcptr_handler_table[now] : _TAIL_CALL_##name)( \
            (_PyInterpreterFrame *)frame, _PyFrame_GetStackPointer((_PyInterpreterFrame *)frame), \
            (PyThreadState *)tstate, (_Py_CODEUNIT *)next_instr, (int)oparg); \
    } \
    static _Py_CODEUNIT *_TAIL_CALL_##name(PARAMS)
#define DISPATCH() return next_instruction(frame, stack_pointer, tstate, next_instr);

#ifdef COUNT_INSTRUCTIONS
static long counts[256];
#define COUNT(op) counts[op]++
#else
#define COUNT(op) ((void)0)
#endif

#define FAILED(name) FAILED_##name,
enum {in_label = 0, LABELS(FAILED)};
#define FORWARD(name) LABEL(name);
LABELS(FORWARD)

typedef struct Activation {
    struct Activation *outer;
    _PyInterpreterFrame *frame;
    int failed;
} Activation;

static Activation *running;

static inline void
begin(_PyInterpreterFrame *frame)
{
    running->frame = frame;
}

static _Py_CODEUNIT *
failed(_PyInterpreterFrame *frame, _PyStackRef *stack_pointer, _Py_CODEUNIT *next_instr, int label)
{
    if (label < FAILED_exception_unwind) {
        _PyFrame_SetStackPointer(frame, stack_pointer);
    }
    running->failed = label;
    return (_Py_CODEUNIT *)((uintptr_t)next_instr | 1);
}

static int
is_monitored(_PyInterpreterFrame *frame)
{
    static const _Py_LocalMonitors none;
    _PyCoMonitoringData *data = _PyFrame_GetCode(frame)->_co_monitoring;
    return data != NULL && memcmp(&data->active_monitors, &none, sizeof none) != 0;
}

static void make_way(void);
static void skip_instrumentation(PyCodeObject *code, PyThreadState *tstate);
static PyObject *evaluate_in_host(PyThreadState *tstate, _PyInterpreterFrame *frame, int throwflag);
static void replace_consumer(_PyInterpreterFrame *frame, int has_names, int given);

static void
hand_over(_PyInterpreterFrame *frame, PyThreadState *tstate)
{
    _PyInterpreterFrame *caller = frame->previous;
    _Py_LeaveRecursiveCallPy(tstate);
    tstate->current_frame = caller->owner == FRAME_OWNED_BY_INTERPRETER ? caller->previous : caller;
    PyObject *result = evaluate_in_host(tstate, frame, _PyErr_Occurred(tstate) != NULL);
    tstate->current_frame = caller;
    if (result != NULL) {
        *caller->stackpointer++ = PyStackRef_FromPyObjectSteal(result);
    }
}

static _Py_CODEUNIT *run_callee(_PyInterpreterFrame *callee, PyThreadState *tstate);

static _Py_CODEUNIT *
next_instruction(_PyInterpreterFrame *frame, _PyStackRef *stack_pointer, PyThreadState *tstate, _Py_CODEUNIT *next_instr)
{
    _PyFrame_SetStackPointer(frame, stack_pointer);
    if (frame != running->frame) {
        _PyInterpreterFrame *caller = frame->previous;
        if (caller == NULL || (caller != running->frame && caller->previous != running->frame)) {
            return NULL;
        }
        tstate->py_recursion_remaining++;
        return run_callee(frame, tstate);
    }
    frame->instr_ptr = next_instr;
    if (is_monitored(frame)) {
        make_way();
        hand_over(frame, tstate);
        return NULL;
    }
    return next_instr;
}

#define PyObject _Py_CODEUNIT
#include "../Python/opcode_targets.h"
#undef PyObject
#include "../Python/generated_cases.c.h"
#undef _Py_GetBaseCodeUnit
