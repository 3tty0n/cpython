#ifndef NDEBUG
#include "pyconfig.h"
#ifndef Py_DEBUG
#define NDEBUG
#endif
#endif
#define Py_BUILD_CORE 1
#define Py_BUILD_CORE_MODULE 1
#include "../Python/ceval.h"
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
#undef _Py_TAIL_CALL_INTERP

#define _Py_TAIL_CALL_INTERP 1
#define ENABLE_SPECIALIZATION 0
#define IS_PEP523_HOOKED(tstate) 1
#define IS_JIT_TRACING() 0
#define STOP_TRACING() ((void)0)

#define UNREACHED() __builtin_trap()
#define DISPATCH_SAME_OPARG() UNREACHED()
#define DISPATCH_GOTO() UNREACHED()
#define DISPATCH_GOTO_NON_TRACING() UNREACHED()
#define DISPATCH_INLINED(frame) UNREACHED()
#define JUMP_TO_PREDICTED(name) UNREACHED()

#define PARAMS _PyInterpreterFrame *frame, _PyStackRef *stack_pointer, PyThreadState *tstate, _Py_CODEUNIT *next_instr, int oparg
#define LABELS(F) F(pop_2_error) F(pop_1_error) F(error) F(stop_tracing) F(exception_unwind) F(exit_unwind) F(exit_unwind_notrace) F(start_frame)
#define LABEL(name) __attribute__((unused)) static _Py_CODEUNIT *label_##name(PARAMS, int in_label)
#define JUMP_TO_LABEL(name) \
    return in_label && frame == running->frame ? label_##name(frame, stack_pointer, tstate, next_instr, oparg, 1) : failed(frame, stack_pointer, next_instr, FAILED_##name)
#define TARGET(op) \
    static inline _Py_CODEUNIT *run_##op(PARAMS); \
    __attribute__((visibility("hidden"))) long body_##op(long frame, long tstate, long next_instr, long oparg) \
    { \
        COUNT(op); \
        begin((_PyInterpreterFrame *)frame); \
        show_caller((_PyInterpreterFrame *)frame, op, (int)oparg); \
        return (long)run_##op((_PyInterpreterFrame *)frame, _PyFrame_GetStackPointer((_PyInterpreterFrame *)frame), \
                              (PyThreadState *)tstate, (_Py_CODEUNIT *)next_instr, (int)oparg); \
    } \
    static inline _Py_CODEUNIT *run_##op(PARAMS)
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
    _PyEntryFrame entry;
    struct Activation *outer;
    _PyInterpreterFrame *frame;
    PyFrameObject *object;
    int failed;
} Activation;

static Activation *running;
static uintptr_t hole;
extern void (*guest_complete)(void);

static inline void
begin(_PyInterpreterFrame *frame)
{
    running->frame = frame;
    running->object = frame->frame_obj;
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

static inline void
show_caller(_PyInterpreterFrame *frame, int op, int oparg)
{
    int is_super = op == LOAD_SUPER_ATTR ? !(oparg & 2) :
        op == CALL && PyStackRef_AsPyObjectBorrow(frame->stackpointer[-oparg - 2]) == (PyObject *)&PySuper_Type;
    if ((op == CALL_INTRINSIC_1 && oparg == INTRINSIC_IMPORT_STAR) || (is_super && frame->localsplus[0].bits == hole)) {
        guest_complete();
    }
}

static int
is_monitored(_PyInterpreterFrame *frame)
{
    static const _Py_LocalMonitors none;
    _PyCoMonitoringData *data = _PyFrame_GetCode(frame)->_co_monitoring;
    return data != NULL && memcmp(&data->active_monitors, &none, sizeof none) != 0;
}

static void
hand_over(_PyInterpreterFrame *frame, PyThreadState *tstate)
{
    _PyInterpreterFrame *caller = frame->previous;
    _Py_LeaveRecursiveCallPy(tstate);
    tstate->current_frame = caller->owner == FRAME_OWNED_BY_INTERPRETER ? caller->previous : caller;
    PyObject *result = _PyEval_EvalFrameDefault(tstate, frame, 0);
    tstate->current_frame = caller;
    if (result != NULL) {
        *caller->stackpointer++ = PyStackRef_FromPyObjectSteal(result);
    }
}

static _Py_CODEUNIT *
next_instruction(_PyInterpreterFrame *frame, _PyStackRef *stack_pointer, PyThreadState *tstate, _Py_CODEUNIT *next_instr)
{
    _PyFrame_SetStackPointer(frame, stack_pointer);
    if (frame != running->frame) {
        return NULL;
    }
    frame->instr_ptr = next_instr;
    if (is_monitored(frame)) {
        guest_complete();
        hand_over(frame, tstate);
        return NULL;
    }
    return next_instr;
}

#include "../Python/generated_cases.c.h"
