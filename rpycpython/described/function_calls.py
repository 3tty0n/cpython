from rpython.rlib import jit
from rpython.rlib.rstackovf import StackOverflow
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import dispose, reach_host_at
from rpycpython.codes import codes
from rpycpython.groups import DECLINED, LEFT, RETURNED, group
from rpycpython.held import Held, Ref
from rpycpython.host import functions, internals
from rpycpython.host import layout as frames
from rpycpython.numbers import drop, droppable, known, layout as objects, owned
from rpycpython.raw import load, load_fixed, load_int, store, store_int
from rpycpython.running import running

describes = group('function_calls')
hand_over = functions('guest_hand_over', [lltype.Signed] * 2, lltype.Void, raises=False)


class CConfig(object):
    _compilation_info_ = internals('pycore_frame.h', 'pycore_interpframe_structs.h', 'pycore_function.h', 'pycore_code.h')
    CURRENT_FRAME = rffi_platform.ConstantInteger('offsetof(PyThreadState, current_frame) / 8')
    TOP = rffi_platform.ConstantInteger('offsetof(PyThreadState, datastack_top) / 8')
    LIMIT = rffi_platform.ConstantInteger('offsetof(PyThreadState, datastack_limit) / 8')
    CHUNK = rffi_platform.ConstantInteger('offsetof(PyThreadState, datastack_chunk) / 8')
    CHUNK_START = rffi_platform.ConstantInteger('offsetof(_PyStackChunk, data)')
    RECURSION = rffi_platform.ConstantInteger('offsetof(PyThreadState, py_recursion_remaining) / 4')
    BREAKER = rffi_platform.ConstantInteger('offsetof(PyThreadState, eval_breaker) / 8')
    VERSION = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_version) / 4')
    FIRST_VERSION = rffi_platform.ConstantInteger('FUNC_VERSION_FIRST_VALID')
    GLOBALS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_globals) / 8')
    BUILTINS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_builtins) / 8')
    INSTRUMENTED = rffi_platform.ConstantInteger('offsetof(PyCodeObject, _co_instrumentation_version) / 8')
    MONITORING = rffi_platform.ConstantInteger('offsetof(PyCodeObject, _co_monitoring) / 8')
    PREVIOUS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, previous) / 8')
    FUNCTION = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_funcobj) / 8')
    EXECUTABLE = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_executable) / 8')
    FRAME_GLOBALS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_globals) / 8')
    FRAME_BUILTINS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_builtins) / 8')
    FRAME_LOCALS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_locals) / 8')
    OWNER = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, return_offset) / 8')
    OWNED_BY_THREAD = rffi_platform.ConstantInteger(
        '(long)FRAME_OWNED_BY_THREAD << 8 * (offsetof(_PyInterpreterFrame, owner) - offsetof(_PyInterpreterFrame, return_offset))')


layout = rffi_platform.configure(CConfig)


def activation(frame, code, globals, builtins):
    return Held(frame, frame + frames['SLOTS'], code.size, code.locals, frame + frames['STACK_POINTER'], globals, builtins)


def activation_of(frame, code):
    return activation(frame, code, load(frame, layout['FRAME_GLOBALS']), load(frame, layout['FRAME_BUILTINS']))


def code_of(word):
    function = word & ~3
    if function == 0 or load_fixed(function, objects['TYPE']) != known.function_type:
        return None
    version = jit.promote(load_int(function, layout['VERSION']))
    if 0 <= version < layout['FIRST_VERSION']:
        return None
    return codes.find(version)


def fits(code, tstate):
    room = load(tstate, layout['LIMIT']) - load(tstate, layout['TOP'])
    return (load(code.address, layout['MONITORING']) == 0 and room > code.frame_size and
            load_int(tstate, layout['RECURSION']) > 1)


def push_frame(tstate, code, previous, function, held):
    frame = load(tstate, layout['TOP'])
    store(frame, layout['EXECUTABLE'], owned(code.address | 1))
    store(frame, layout['PREVIOUS'], previous)
    store(frame, layout['FUNCTION'], function)
    store(frame, layout['FRAME_GLOBALS'], held.globals)
    store(frame, layout['FRAME_BUILTINS'], held.builtins)
    store(frame, layout['FRAME_LOCALS'], 0)
    store(frame, frames['FRAME_OBJECT'], 0)
    store(frame, frames['INSTRUCTION'], code.start)
    store(frame + frames['STACK_POINTER'], 0, frame + frames['SLOTS'] + 8 * code.locals)
    store(frame, layout['OWNER'], layout['OWNED_BY_THREAD'])
    store(tstate, layout['TOP'], frame + code.frame_size)
    enter_frame(tstate, frame, -1)
    return frame


def enter_frame(tstate, frame, recursion):
    store(tstate, layout['CURRENT_FRAME'], frame)
    store_int(tstate, layout['RECURSION'], load_int(tstate, layout['RECURSION']) + recursion)


@describes('CALL')
@jit.unroll_safe
def call(held, code, tstate, pc, oparg):
    from rpycpython.interp import interpret
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if not isinstance(function, Ref):
        return DECLINED
    called = code_of(function.word)
    given = oparg if isinstance(receiver, Ref) and receiver.word == 1 else oparg + 1
    if called is None or called.arguments != given or not fits(called, tstate):
        return DECLINED
    for i in range(1, given + 1):
        held.settle(held.depth - i)
    frame = load(tstate, layout['TOP'])
    scope = function.word & ~3
    inner = activation(frame, called, load_fixed(scope, layout['GLOBALS']), load_fixed(scope, layout['BUILTINS']))
    for i in range(called.locals):
        if i < given:
            inner.set_local(i, held.peek(given - i))
        else:
            store(inner.slots, i, 1)
    for _ in range(oparg + 2):
        held.pop()
    reach_host_at(held, code.at(pc))
    push_frame(tstate, called, held.frame, owned(function.word), inner)
    running.enter(inner)
    try:
        result = interpret(called, tstate, 0, inner)
    except StackOverflow:
        hand_over(frame, tstate)
        result = None
    finally:
        running.leave(inner)
    if result is None:
        return RETURNED
    held.push(result)
    return pc + 3


@describes('RESUME')
def resume(held, code, tstate, pc, oparg):
    if load(tstate, layout['BREAKER']) != load(code.address, layout['INSTRUMENTED']):
        return DECLINED
    return pc + 1


@describes('RETURN_VALUE')
@jit.unroll_safe
def return_value(held, code, tstate, pc, oparg):
    frame = held.frame
    if (not code.plain or load(frame, frames['FRAME_OBJECT']) != 0 or load(frame, layout['FRAME_LOCALS']) != 0 or
            load(tstate, layout['CHUNK']) + layout['CHUNK_START'] == frame):
        return DECLINED
    value = held.peek(1)
    if isinstance(value, Ref):
        value = Ref(owned(value.word), value.content)
    held.put(1, value)
    held.abandon()
    words = [held.local_word(i) for i in range(code.locals)]
    words.append(load(frame, layout['FUNCTION']))
    words.append(load(frame, layout['EXECUTABLE']))
    store(tstate, layout['TOP'], frame)
    enter_frame(tstate, load(frame, layout['PREVIOUS']), 1)
    for word in words:
        if droppable(word):
            drop(word)
        else:
            dispose(word)
    return LEFT
