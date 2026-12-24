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
#define LABEL(name) __attribute__((unused)) static _Py_CODEUNIT *label_##name(PARAMS)
#define JUMP_TO_LABEL(name) return label_##name(frame, stack_pointer, tstate, next_instr, oparg)
#define TARGET(op) \
    static inline _Py_CODEUNIT *run_##op(PARAMS); \
    __attribute__((visibility("hidden"))) long body_##op(long frame, long tstate, long next_instr, long oparg) \
    { \
        COUNT(op); \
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

LABEL(pop_2_error);
LABEL(pop_1_error);
LABEL(error);
LABEL(exception_unwind);
LABEL(exit_unwind);
LABEL(exit_unwind_notrace);
LABEL(start_frame);
LABEL(stop_tracing);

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
    _PyInterpreterFrame *entry = frame->previous;
    _Py_LeaveRecursiveCallPy(tstate);
    tstate->current_frame = entry->previous;
    PyObject *result = _PyEval_EvalFrameDefault(tstate, frame, 0);
    tstate->current_frame = entry;
    if (result != NULL) {
        *entry->stackpointer = PyStackRef_FromPyObjectSteal(result);
    }
}

static _Py_CODEUNIT *
next_instruction(_PyInterpreterFrame *frame, _PyStackRef *stack_pointer, PyThreadState *tstate, _Py_CODEUNIT *next_instr)
{
    _PyFrame_SetStackPointer(frame, stack_pointer);
    if (frame->owner == FRAME_OWNED_BY_INTERPRETER) {
        return NULL;
    }
    frame->instr_ptr = next_instr;
    if (is_monitored(frame)) {
        hand_over(frame, tstate);
        return NULL;
    }
    return next_instr;
}

#include "../Python/generated_cases.c.h"
