from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rlib.objectmodel import always_inline
from rpython.rlib.rstackovf import NotStarted
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard, dispose, reach_host, show_line, take
from rpycpython.codes import codes
from rpycpython.described.data_structures import items_of, size_of
from rpycpython.groups import DECLINED, LEFT, group, returned_to
from rpycpython.held import EMPTY, Held, Ref
from rpycpython.host import functions, internals
from rpycpython.host import layout as frames
from rpycpython.numbers import allocation, drop, droppable, known, layout as objects, leaf, owned, retain, retain_counted
from rpycpython.raw import (fixed, load, load_fixed, load_frame, load_int, load_thread, load_thread_int, store_frame, store_thread,
                            store, store_thread_int)

describes = group('function_calls')
constructed = functions('guest_constructed', [lltype.Signed] * 2, lltype.Void, raises=False)
host_constructor = leaf('constructor', [lltype.Signed])
allocate = allocation('allocate', [lltype.Signed])
new_function = allocation('new_function', [lltype.Signed] * 2)
host_attribute = leaf('function_attribute', [lltype.Signed])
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
    VECTORCALL = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, vectorcall) / 8')
    CODE = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_code) / 8')
    CODE_VERSION = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_version) / 4')
    FIRST_VERSION = rffi_platform.ConstantInteger('FUNC_VERSION_FIRST_VALID')
    GLOBALS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_globals) / 8')
    BUILTINS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_builtins) / 8')
    DEFAULTS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_defaults) / 8')
    METHOD_FUNCTION = rffi_platform.ConstantInteger('offsetof(PyMethodObject, im_func) / 8')
    METHOD_SELF = rffi_platform.ConstantInteger('offsetof(PyMethodObject, im_self) / 8')
    INSTRUMENTED = rffi_platform.ConstantInteger('offsetof(PyCodeObject, _co_instrumentation_version) / 8')
    MONITORING = rffi_platform.ConstantInteger('offsetof(PyCodeObject, _co_monitoring) / 8')
    ACTIVE = rffi_platform.ConstantInteger('offsetof(_PyCoMonitoringData, active_monitors) / 8')
    ACTIVE_WORDS = rffi_platform.ConstantInteger('sizeof(_Py_LocalMonitors) / 8')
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


@always_inline
def activation(frame, code, globals, builtins):
    return Held(frame, code.size, code.locals, globals, builtins)


@always_inline
def activation_of(frame, code):
    return activation(frame, code, load_frame(frame, layout['FRAME_GLOBALS']), load_frame(frame, layout['FRAME_BUILTINS']))


def code_of(function):
    if function == 0 or load_fixed(function, objects['TYPE']) != known.function_type:
        return None
    version = fixed(load_int(function, layout['VERSION']))
    if 0 <= version < layout['FIRST_VERSION']:
        if load(function, layout['VECTORCALL']) != known.vectorcall:
            return None
        version = fixed(load_int(load(function, layout['CODE']), layout['CODE_VERSION']))
        if 0 <= version < layout['FIRST_VERSION']:
            return None
    return codes.find(version)


@jit.unroll_safe
def is_monitored(code):
    data = load(code.address, layout['MONITORING'])
    if data != 0:
        for i in range(layout['ACTIVE_WORDS']):
            if load(data, layout['ACTIVE'] + i) != 0:
                return True
    return False


def guest_evaluates():
    return load(known.evaluator_place, 0) == known.evaluator


def may_enter(code, tstate):
    return guest_evaluates() and not is_monitored(code) and load_thread_int(tstate, layout['RECURSION']) > 1


def fits(code, tstate):
    room = load_thread(tstate, layout['LIMIT']) - load_thread(tstate, layout['TOP'])
    return room > code.frame_size and may_enter(code, tstate)


def push_frame(tstate, code, previous, function, held):
    frame = held.frame
    store_frame(frame, layout['EXECUTABLE'], owned(code.address | 1))
    store_frame(frame, layout['PREVIOUS'], previous)
    store_frame(frame, layout['FUNCTION'], function)
    store_frame(frame, layout['FRAME_GLOBALS'], held.globals)
    store_frame(frame, layout['FRAME_BUILTINS'], held.builtins)
    store_frame(frame, layout['FRAME_LOCALS'], 0)
    store_frame(frame, frames['FRAME_OBJECT'], 0)
    store_frame(frame, frames['INSTRUCTION'], code.start)
    store_frame(frame, frames['STACK_POINTER'], frame + 8 * (frames['SLOTS'] + code.locals))
    store_frame(frame, layout['OWNER'], layout['OWNED_BY_THREAD'])
    store_thread(tstate, layout['TOP'], frame + code.frame_size)
    enter_frame(tstate, frame, -1)


def allow_levels(tstate, more):
    store_thread_int(tstate, layout['RECURSION'], load_thread_int(tstate, layout['RECURSION']) + more)


def enter_frame(tstate, frame, recursion):
    store_thread(tstate, layout['CURRENT_FRAME'], frame)
    allow_levels(tstate, recursion)


def defaults_for(function, code, given):
    defaults = load(function, layout['DEFAULTS'])
    missing = code.arguments - given
    if missing <= 0 or defaults == 0 or missing > size_of(defaults):
        return 0
    return items_of(defaults) + 8 * (size_of(defaults) - missing)


def accepts(function, code, given, tstate):
    return (code is not None and given <= code.arguments and fits(code, tstate) and
            (given == code.arguments or defaults_for(function, code, given) != 0))


def interpret_from(code, tstate, pc, held):
    from rpycpython.interp import enter_callee
    try:
        return enter_callee(code, tstate, pc, held)
    except NotStarted:
        held.complete()
        hand_over(held.frame, tstate)
        return None


@jit.unroll_safe
def take_arguments(held, given, taken):
    for i in range(1, given + 1):
        held.settle(i)
    arguments = [held.peek(given - i) for i in range(given)]
    for _ in range(taken):
        held.pop()
    return arguments


@jit.unroll_safe
def run(held, code, tstate, pc, function, called, arguments):
    given = len(arguments)
    reach_host(held, code, pc)
    frame = load_thread(tstate, layout['TOP'])
    jit.forget_raw_from(frame)
    scope = function & ~3
    inner = activation(frame, called, load_fixed(scope, layout['GLOBALS']), load_fixed(scope, layout['BUILTINS']))
    defaults = defaults_for(scope, called, given)
    for i in range(called.locals):
        if i < given:
            inner.set_local(i, arguments[i])
        elif i < called.arguments:
            inner.set_local(i, Ref(owned(load(defaults, i - given) | 1)))
        else:
            inner.store(i, EMPTY)
    push_frame(tstate, called, held.frame, owned(function), inner)
    return interpret_from(called, tstate, 0, inner)


def push_result(held, code, after, result):
    if result is None:
        return returned_to(after)
    held.push(result)
    if is_monitored(code):
        held.complete()
        return returned_to(after)
    return after


def ask_constructor(kind, tag):
    return host_constructor(kind)


constructors = LookupDomain(retain_counted).table('constructor', ask_constructor, lambda kind, tag: (), [])


def constructor_of(kind):
    kind = fixed(kind)
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    return constructors.find(kind, tag) if tag != 0 else 0


def construct(held, code, tstate, pc, oparg, kind):
    kind = fixed(kind)
    init = constructor_of(kind)
    called = code_of(init)
    if not accepts(init, called, oparg + 1, tstate):
        return DECLINED
    made = allocate(kind)
    if made == 0:
        return DECLINED
    retain(made)
    held.put(oparg + 1, Ref(made))
    result = run(held, code, tstate, pc, init | 1, called, take_arguments(held, oparg + 1, oparg + 2))
    return push_constructed(held, code, pc + 3, result, made)


def push_constructed(held, code, after, result, made):
    if isinstance(result, Ref) and result.word | 1 == known.none:
        return push_result(held, code, after, Ref(made))
    if result is not None:
        held.push(result)
        held.complete()
    constructed(held.frame, made)
    return returned_to(after)


@describes('CALL', of=['function_type', 'method_type', 'type_type'])
def call(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if not isinstance(function, Ref):
        return DECLINED
    alone = isinstance(receiver, Ref) and receiver.word == 1
    callee = function.word & ~3
    if callee != 0 and load_fixed(callee, objects['TYPE']) == known.type_type:
        target = construct(held, code, tstate, pc, oparg, callee) if alone else DECLINED
        if target != DECLINED:
            drop(function.word)
        return target
    bound = alone and callee != 0 and load_fixed(callee, objects['TYPE']) == known.method_type
    word = load(callee, layout['METHOD_FUNCTION']) | 1 if bound else function.word
    called = code_of(word & ~3)
    given = oparg if alone and not bound else oparg + 1
    if not accepts(word & ~3, called, given, tstate):
        return DECLINED
    if bound:
        word = owned(word)
        held.put(oparg + 1, Ref(owned(load(callee, layout['METHOD_SELF']) | 1)))
        drop(function.word)
    return push_result(held, code, pc + 3, run(held, code, tstate, pc, word, called, take_arguments(held, given, oparg + 2)))


@describes('MAKE_FUNCTION')
def make_function(held, code, tstate, pc, oparg):
    body = held.peek(1)
    if not isinstance(body, Ref):
        return DECLINED
    show_line(held, code.at(pc))
    function = new_function(body.word & ~3, held.globals)
    if function == 0:
        return DECLINED
    held.put(1, Ref(function))
    discard(held, code, pc, body.word)
    return pc


@jit.elidable
def attribute_place(which):
    return host_attribute(which)


@describes('SET_FUNCTION_ATTRIBUTE')
def set_function_attribute(held, code, tstate, pc, oparg):
    function = held.peek(1)
    if not isinstance(function, Ref):
        return DECLINED
    store(function.word & ~3, attribute_place(oparg), take(held, 2))
    held.pop()
    held.put(1, function)
    return pc


@describes('RESUME')
def resume(held, code, tstate, pc, oparg):
    if load_thread(tstate, layout['BREAKER']) != load(code.address, layout['INSTRUMENTED']):
        return DECLINED
    return pc + 1


def is_seen(frame):
    return load_frame(frame, frames['FRAME_OBJECT']) != 0 or load_frame(frame, layout['FRAME_LOCALS']) != 0


def begins_chunk(frame, tstate):
    return load_thread(tstate, layout['CHUNK']) + layout['CHUNK_START'] == frame


def pop_frame(frame, tstate):
    store_thread(tstate, layout['TOP'], frame)
    enter_frame(tstate, load_frame(frame, layout['PREVIOUS']), 1)
    jit.forget_raw_from(frame)


def outlive(value):
    return Ref(owned(value.word), value.content) if isinstance(value, Ref) else value


@jit.unroll_safe
def words_of(held, code):
    words = [held.local_word(i) for i in range(code.locals - 1, -1, -1)]
    words.append(load_frame(held.frame, layout['FUNCTION']))
    return words


@jit.unroll_safe
def release(words):
    for word in words:
        if droppable(word):
            drop(word)
        else:
            dispose(word)


@describes('RETURN_VALUE')
def return_value(held, code, tstate, pc, oparg):
    frame = held.frame
    if not code.plain or is_seen(frame) or begins_chunk(frame, tstate):
        return DECLINED
    held.put(1, outlive(held.peek(1)))
    words = words_of(held, code)
    words.append(load_frame(frame, layout['EXECUTABLE']))
    pop_frame(frame, tstate)
    release(words)
    return LEFT
