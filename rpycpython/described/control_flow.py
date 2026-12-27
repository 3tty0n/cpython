from rpython.rtyper.tool import rffi_platform

from rpycpython.border import close, discard
from rpycpython.groups import DECLINED, group, numbers
from rpycpython.held import Ref
from rpycpython.host import internals
from rpycpython.numbers import Float, Int, drop, known, number
from rpycpython.raw import load, load_thread

describes = group('control_flow')


class CConfig(object):
    _compilation_info_ = internals('pycore_ceval.h')
    BREAKER = rffi_platform.ConstantInteger('offsetof(PyThreadState, eval_breaker) / 8')
    EVENTS = rffi_platform.ConstantInteger('_PY_EVAL_EVENTS_MASK')


layout = rffi_platform.configure(CConfig)


def truth(condition):
    return Ref(known.true if condition else known.false)


def branch(code, pc, oparg, taken):
    if taken:
        return pc + 1 + oparg
    return pc + 1 + (code.opcode(pc + 1) == numbers['NOT_TAKEN'])


@describes('POP_JUMP_IF_FALSE')
def pop_jump_if_false(held, code, tstate, pc, oparg):
    value = held.pop()
    assert isinstance(value, Ref)
    return branch(code, pc, oparg, value.word == known.false)


@describes('POP_JUMP_IF_TRUE')
def pop_jump_if_true(held, code, tstate, pc, oparg):
    value = held.pop()
    assert isinstance(value, Ref)
    return branch(code, pc, oparg, value.word == known.true)


def branch_on_none(held, code, pc, oparg, wanted):
    value = held.pop()
    is_none = isinstance(value, Ref) and value.word | 1 == known.none
    if isinstance(value, Ref) and not is_none:
        discard(held, code, pc, value.word)
    return branch(code, pc, oparg, is_none == wanted)


@describes('POP_JUMP_IF_NONE')
def pop_jump_if_none(held, code, tstate, pc, oparg):
    return branch_on_none(held, code, pc, oparg, True)


@describes('POP_JUMP_IF_NOT_NONE')
def pop_jump_if_not_none(held, code, tstate, pc, oparg):
    return branch_on_none(held, code, pc, oparg, False)


@describes('JUMP_FORWARD')
def jump_forward(held, code, tstate, pc, oparg):
    return pc + oparg


@describes('JUMP_BACKWARD')
def jump_backward(held, code, tstate, pc, oparg):
    if load_thread(tstate, layout['BREAKER']) & layout['EVENTS']:
        return DECLINED
    return pc + 1 - oparg


@describes('JUMP_BACKWARD_NO_INTERRUPT')
def jump_backward_without_interrupt(held, code, tstate, pc, oparg):
    return pc - oparg


@describes('IS_OP')
def is_op(held, code, tstate, pc, oparg):
    left, right = held.peek(2), held.peek(1)
    if not isinstance(left, Ref) or not isinstance(right, Ref):
        return DECLINED
    same = left.word | 1 == right.word | 1
    held.pop()
    held.pop()
    held.push(truth(same != (oparg != 0)))
    close(held, code, pc, right)
    close(held, code, pc, left)
    return pc


@describes('UNARY_NOT')
def unary_not(held, code, tstate, pc, oparg):
    value = held.pop()
    assert isinstance(value, Ref)
    held.push(truth(value.word == known.false))
    return pc


@describes('TO_BOOL')
def to_bool(held, code, tstate, pc, oparg):
    value = held.peek(1)
    if isinstance(value, Ref):
        word = value.word | 1
        if word == known.true or word == known.false or word == known.none:
            held.pop()
            held.push(truth(word == known.true))
            return pc + 3
    content = number(held, value)
    if isinstance(content, Int):
        result = content.value != 0
    elif isinstance(content, Float):
        result = content.value != 0.0
    else:
        return DECLINED
    held.pop()
    held.push(truth(result))
    if isinstance(value, Ref):
        drop(value.word)
    return pc + 3
