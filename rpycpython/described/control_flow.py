from rpython.rtyper.lltypesystem import lltype, rffi
from rpython.rtyper.tool import rffi_platform

from rpycpython.groups import DECLINED, group, numbers
from rpycpython.held import Ref
from rpycpython.host import headers
from rpycpython.numbers import Float, Int, drop, droppable, known, number

describes = group('control_flow')


class CConfig(object):
    _compilation_info_ = headers.merge(headers.__class__(
        pre_include_bits=['#define Py_BUILD_CORE 1'], includes=['Python.h', 'pycore_ceval.h']))
    BREAKER = rffi_platform.ConstantInteger('offsetof(PyThreadState, eval_breaker)')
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
    value = held.peek(1)
    if isinstance(value, Ref):
        if not droppable(value.word):
            return DECLINED
        is_none = value.word | 1 == known.none
        held.pop()
        drop(value.word)
    else:
        is_none = False
        held.pop()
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
    if rffi.cast(rffi.CArrayPtr(lltype.Signed), tstate + layout['BREAKER'])[0] & layout['EVENTS']:
        return DECLINED
    return pc + 1 - oparg


@describes('IS_OP')
def is_op(held, code, tstate, pc, oparg):
    left, right = held.peek(2), held.peek(1)
    if not isinstance(left, Ref) or not isinstance(right, Ref) or left.word == right.word and left.word & 1 == 0:
        return DECLINED
    if not droppable(left.word) or not droppable(right.word):
        return DECLINED
    same = left.word | 1 == right.word | 1
    held.pop()
    held.pop()
    held.push(truth(same != (oparg != 0)))
    drop(left.word)
    drop(right.word)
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
