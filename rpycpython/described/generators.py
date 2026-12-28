from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import close, discard, reach_host, show_line
from rpycpython.check import check
from rpycpython.codes import codes
from rpycpython.described import argument_binding
from rpycpython.described.function_calls import (activation_of, allow_levels, begins_chunk, call, enter_frame, guest_evaluates,
                                                 interpret_from, is_seen, may_enter, outlive, pop_frame, push_result, release, words_of)
from rpycpython.described.function_calls import layout as calls
from rpycpython.groups import DECLINED, LEFT, group, numbers, returned_to
from rpycpython.held import EMPTY, Ref
from rpycpython.host import functions, internals
from rpycpython.host import layout as frames
from rpycpython.numbers import allocation, drop, known, layout as objects, leaf, owned, retain_counted
from rpycpython.options import described, options
from rpycpython.raw import (fixed, load, load_constant, load_fixed, load_frame, load_int, load_state, load_thread, store_frame, store_state,
                            store_thread)

describes = group('generators')
allocate = allocation('new_generator', [lltype.Signed])
is_consumer = leaf('is_consumer', [lltype.Signed])
host_shim = functions('guest_shim', [lltype.Signed] * 4, lltype.Signed, raises=False)
replace_consumer = functions('guest_replace_consumer', [lltype.Signed] * 2, lltype.Void, raises=False)
stop = functions('guest_stop', [lltype.Signed], lltype.Void, raises=False)


class CConfig(object):
    _compilation_info_ = internals('pycore_frame.h', 'pycore_interpframe_structs.h')
    FRAME = rffi_platform.ConstantInteger('offsetof(PyGenObject, gi_iframe)')
    ERRORS = rffi_platform.ConstantInteger('(long)offsetof(PyGenObject, gi_exc_state) - (long)offsetof(PyGenObject, gi_iframe)')
    HANDLED = rffi_platform.ConstantInteger('offsetof(_PyErr_StackItem, exc_value) / 8')
    OUTER_ERRORS = rffi_platform.ConstantInteger('offsetof(_PyErr_StackItem, previous_item) / 8')
    STATE = rffi_platform.ConstantInteger('(long)offsetof(PyGenObject, gi_frame_state) - (long)offsetof(PyGenObject, gi_iframe)')
    DESCRIBED_TYPE = rffi_platform.ConstantInteger('offsetof(PyMethodDescrObject, d_common.d_type) / 8')
    THREAD_ERRORS = rffi_platform.ConstantInteger('offsetof(PyThreadState, exc_info) / 8')
    CREATED = rffi_platform.ConstantInteger('FRAME_CREATED')
    SUSPENDED = rffi_platform.ConstantInteger('FRAME_SUSPENDED')
    EXECUTING = rffi_platform.ConstantInteger('FRAME_EXECUTING')
    CLEARED = rffi_platform.ConstantInteger('FRAME_CLEARED')
    OWNED_BY_GENERATOR = rffi_platform.ConstantInteger(
        '(long)FRAME_OWNED_BY_GENERATOR << 8 * (offsetof(_PyInterpreterFrame, owner) - offsetof(_PyInterpreterFrame, return_offset))')


layout = rffi_platform.configure(CConfig)
HANDLED = layout['ERRORS'] / 8 + layout['HANDLED']
OUTER_ERRORS = layout['ERRORS'] / 8 + layout['OUTER_ERRORS']
SCOPE = [calls[field] for field in ['FRAME_GLOBALS', 'FRAME_BUILTINS', 'FRAME_LOCALS']]
REFERENCES = [calls['EXECUTABLE'], calls['FUNCTION']]


def resume_frame(frame, tstate, previous):
    store_frame(frame, OUTER_ERRORS, load_thread(tstate, layout['THREAD_ERRORS']))
    store_thread(tstate, layout['THREAD_ERRORS'], frame + layout['ERRORS'])
    store_frame(frame, calls['PREVIOUS'], previous)
    store_state(frame, layout['STATE'], layout['EXECUTING'])
    enter_frame(tstate, frame, -1)


def leave_frame(frame, tstate, state):
    store_thread(tstate, layout['THREAD_ERRORS'], load_frame(frame, OUTER_ERRORS))
    store_frame(frame, OUTER_ERRORS, 0)
    enter_frame(tstate, load_frame(frame, calls['PREVIOUS']), 1)
    store_frame(frame, calls['PREVIOUS'], 0)
    store_state(frame, layout['STATE'], state)


def is_generator(value):
    return isinstance(value, Ref) and load(value.word & ~3, objects['TYPE']) == known.generator_type


def is_coroutine(value):
    return isinstance(value, Ref) and load(value.word & ~3, objects['TYPE']) == known.coroutine_type


def frame_of(value):
    assert isinstance(value, Ref)
    return (value.word & ~3) + layout['FRAME']


def code_version(frame):
    return fixed(load_int(load_frame(frame, calls['EXECUTABLE']) & ~3, calls['CODE_VERSION']))


def waiting_code(frame, tstate):
    if load_state(frame, layout['STATE']) >= layout['EXECUTING']:
        return None
    version = code_version(frame)
    code = codes.find(version) if version != 0 else None
    return code if code is not None and may_enter(code, tstate) else None


def advance(held, code, tstate, pc, frame, called, start, sent):
    reach_host(held, code, pc)
    inner = activation_of(frame, called)
    inner.sync()
    inner.push(sent)
    resume_frame(frame, tstate, held.frame)
    return interpret_from(called, tstate, start, inner)


def has_ended(frame):
    return load_state(frame, layout['STATE']) == layout['CLEARED']


def step(held, code, tstate, pc, oparg, receiver, sends):
    if not is_generator(receiver) and not (sends and is_coroutine(receiver)):
        return DECLINED
    frame = frame_of(receiver)
    called = waiting_code(frame, tstate)
    start = fixed(load_frame(frame, frames['INSTRUCTION'])) if called is not None else 0
    if start == 0:
        return DECLINED
    sent = Ref(known.none)
    if sends:
        held.settle(1)
        sent = outlive(held.pop())
    result = advance(held, code, tstate, pc, frame, called, (start - called.start) >> 1, sent)
    target = pc + 1 + oparg if has_ended(frame) else pc + 1
    return push_result(held, code, target, result)


@describes('FOR_ITER', of=['generator_type'])
def for_iter(held, code, tstate, pc, oparg):
    return step(held, code, tstate, pc, oparg, held.peek(2), False)


@describes('SEND')
def send(held, code, tstate, pc, oparg):
    return step(held, code, tstate, pc, oparg, held.peek(3), True)


@describes('CALL', of=['builtin_type'])
@jit.unroll_safe
def call_next(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if (oparg != 1 and oparg != 2 or not isinstance(function, Ref) or function.word & ~3 != known.next or
            not isinstance(receiver, Ref) or receiver.word != 1 or not is_generator(held.peek(oparg))):
        return DECLINED
    frame = frame_of(held.peek(oparg))
    called = waiting_code(frame, tstate)
    start = fixed(load_frame(frame, frames['INSTRUCTION'])) if called is not None else 0
    if start == 0:
        return DECLINED
    waiting = [held.pop() for _ in range(oparg + 2)]
    for i in range(oparg - 1, -1, -1):
        held.push(waiting[i])
    drop(function.word)
    result = advance(held, code, tstate, pc, frame, called, (start - called.start) >> 1, Ref(known.none))
    if result is None:
        before = held.depth
        held.sync()
        if held.depth == before:
            return returned_to(pc + 3)
        result = held.pop()
    ended = int(has_ended(frame))
    if ended:
        if oparg == 1:
            held.push(result)
            word = held.boxed(1)
            held.pop()
            held.complete()
            stop(word)
            return returned_to(pc + 3)
        close(held, code, pc, result)
        result = outlive(held.peek(1))
    arguments = [held.pop() for _ in range(oparg)]
    held.push(result)
    for i in range(ended, oparg):
        close(held, code, pc, arguments[i])
    return pc + 3


def prepare(op, frame, oparg):
    if 'generators' in described and op == numbers['CALL']:
        replace_consumer(frame, oparg)


def ask_consumer(callee):
    return is_consumer(callee)


def ask_shim(callee, version, given, bound):
    return host_shim(callee, version, given, bound)


lookups = LookupDomain(retain_counted)
consumers = lookups.table('consumer', ask_consumer, lambda callee: (), [])
shims = lookups.table('shim', ask_shim, lambda callee, version, given, bound: (), [])


@describes('CALL', of=['builtin_type', 'descriptor_type', 'type_type'])
def call_consumer(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if oparg == 0 or code.unseen or not isinstance(function, Ref) or not isinstance(receiver, Ref):
        return DECLINED
    callee = function.word & ~3
    if jit.isconstant(callee) and consumers.find(callee) == 0:
        return DECLINED
    items = held.peek(oparg)
    if not is_generator(items) or not guest_evaluates():
        return DECLINED
    callee = fixed(callee) if load_fixed(callee, objects['TYPE']) != known.function_type else 0
    if callee == 0 or consumers.find(callee) == 0:
        return DECLINED
    bound = 1 if receiver.word != EMPTY else 0
    if bound and load(receiver.word & ~3, objects['TYPE']) != load_constant(callee, layout['DESCRIBED_TYPE']):
        return DECLINED
    version = code_version(frame_of(items))
    shim = shims.find(callee, version, oparg, bound) if version != 0 else 0
    if shim == 0:
        return DECLINED
    held.put(oparg + 2, Ref(owned(shim | 1)))
    drop(function.word)
    if options.check:
        check.before(held)
    allow_levels(tstate, 1)
    target = call(held, code, tstate, pc, oparg)
    if target == DECLINED:
        target = argument_binding.call(held, code, tstate, pc, oparg)
    allow_levels(tstate, -1)
    return target


@describes('GET_ITER', of=['generator_type'])
def get_iter(held, code, tstate, pc, oparg):
    if not is_generator(held.peek(1)):
        return DECLINED
    held.push(Ref(EMPTY))
    return pc + 1


@describes('END_SEND')
def end_send(held, code, tstate, pc, oparg):
    receiver, value = held.peek(3), held.peek(1)
    if not isinstance(receiver, Ref):
        return DECLINED
    held.put(3, value)
    held.pop()
    held.pop()
    discard(held, code, pc, receiver.word)
    return pc


@describes('YIELD_VALUE')
def yield_value(held, code, tstate, pc, oparg):
    frame = held.frame
    held.settle(1)
    value = outlive(held.pop())
    reach_host(held, code, pc + 1)
    leave_frame(frame, tstate, layout['SUSPENDED'] + oparg)
    top = frame + 8 * (frames['SLOTS'] + held.depth)
    held.push(value)
    jit.forget_raw_from(top)
    return LEFT


@describes('RETURN_VALUE')
def return_from_generator(held, code, tstate, pc, oparg):
    frame = held.frame
    if not code.resumable or is_seen(frame) or load_frame(frame, HANDLED) != 0:
        return DECLINED
    held.put(1, outlive(held.peek(1)))
    words = words_of(held, code)
    store_frame(frame, calls['FUNCTION'], EMPTY)
    store_frame(frame, frames['STACK_POINTER'], frame + 8 * frames['SLOTS'])
    leave_frame(frame, tstate, layout['CLEARED'])
    jit.forget_raw_from(frame + 8 * frames['SLOTS'])
    release(words)
    return LEFT


def lasting(word):
    return owned(word) if word & 3 == EMPTY and word != EMPTY else word


@describes('RETURN_GENERATOR')
@jit.unroll_safe
def return_generator(held, code, tstate, pc, oparg):
    frame = held.frame
    if begins_chunk(frame, tstate):
        return DECLINED
    show_line(held, code.at(pc))
    generator = allocate(load_frame(frame, calls['FUNCTION']) & ~3)
    if generator == 0:
        return DECLINED
    held.complete()
    references = REFERENCES + [frames['SLOTS'] + i for i in range(held.depth)]
    moved = SCOPE + references
    words = [load_frame(frame, i) for i in SCOPE] + [lasting(load_frame(frame, i)) for i in references]
    pop_frame(frame, tstate)
    made = generator + layout['FRAME']
    for i in range(len(moved)):
        store_frame(made, moved[i], words[i])
    store_frame(made, calls['PREVIOUS'], 0)
    store_frame(made, frames['FRAME_OBJECT'], 0)
    store_frame(made, frames['INSTRUCTION'], code.at(pc + 1))
    store_frame(made, frames['STACK_POINTER'], made + 8 * (frames['SLOTS'] + held.depth))
    store_frame(made, calls['OWNER'], layout['OWNED_BY_GENERATOR'])
    store_state(made, layout['STATE'], layout['CREATED'])
    held.push(Ref(generator))
    return LEFT
