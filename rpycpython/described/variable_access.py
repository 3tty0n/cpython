from rpython.rlib import jit

from rpycpython.border import discard
from rpycpython.groups import DECLINED, group
from rpycpython.held import EMPTY, Ref
from rpycpython.numbers import Int, constant, read_number, retain
from rpycpython.options import options

describes = group('variable_access')
BORROW = options.borrow


@jit.elidable
def constant_of(code, i):
    if code.constants[i] is None:
        word = constant(code.consts, i)
        code.constants[i] = Ref(word, read_number(word))
    return code.constants[i]


common = [None] * 256


@jit.elidable
def common_constant(i):
    if common[i] is None:
        common[i] = Ref(constant(0, i))
    return common[i]


def push_borrowed(held, i):
    if not BORROW:
        push_owned(held, i)
        return
    value = held.local(i)
    held.push(Ref(value.word | 1, value.content, i) if isinstance(value, Ref) else value)


def push_owned(held, i):
    value = held.local(i)
    if isinstance(value, Ref):
        word = held.local_word(i)
        retain(word)
        value = Ref(word, value.content)
    held.push(value)


@describes('NOP')
def nop(held, code, tstate, pc, oparg):
    return pc


@describes('LOAD_FAST')
def load_fast(held, code, tstate, pc, oparg):
    push_owned(held, oparg)
    return pc


@describes('LOAD_FAST_LOAD_FAST')
def load_fast_twice(held, code, tstate, pc, oparg):
    push_owned(held, oparg >> 4)
    push_owned(held, oparg & 15)
    return pc


@describes('LOAD_FAST_CHECK')
def load_fast_check(held, code, tstate, pc, oparg):
    value = held.local(oparg)
    if isinstance(value, Ref) and value.word == EMPTY:
        return DECLINED
    push_owned(held, oparg)
    return pc


@describes('LOAD_FAST_AND_CLEAR')
def load_fast_and_clear(held, code, tstate, pc, oparg):
    value = held.local(oparg)
    held.push(Ref(value.word, value.content) if isinstance(value, Ref) else value)
    held.set_local(oparg, Ref(EMPTY))
    return pc


@describes('LOAD_FAST_BORROW')
def load_fast_borrow(held, code, tstate, pc, oparg):
    push_borrowed(held, oparg)
    return pc


@describes('LOAD_FAST_BORROW_LOAD_FAST_BORROW')
def load_fast_borrow_twice(held, code, tstate, pc, oparg):
    push_borrowed(held, oparg >> 4)
    push_borrowed(held, oparg & 15)
    return pc


@describes('LOAD_SMALL_INT')
def load_small_int(held, code, tstate, pc, oparg):
    held.push(Int(oparg))
    return pc


@describes('LOAD_CONST')
def load_const(held, code, tstate, pc, oparg):
    held.push(constant_of(code, oparg))
    return pc


@describes('LOAD_COMMON_CONSTANT')
def load_common_constant(held, code, tstate, pc, oparg):
    held.push(common_constant(oparg))
    return pc


@describes('PUSH_NULL')
def push_null(held, code, tstate, pc, oparg):
    held.push(Ref(1))
    return pc


@describes('STORE_FAST')
def store_fast(held, code, tstate, pc, oparg):
    old = held.local_word(oparg)
    held.set_local(oparg, held.pop())
    discard(held, code, pc, old)
    return pc


@describes('STORE_FAST_LOAD_FAST')
def store_fast_load_fast(held, code, tstate, pc, oparg):
    store_fast(held, code, tstate, pc, oparg >> 4)
    push_owned(held, oparg & 15)
    return pc


@describes('STORE_FAST_STORE_FAST')
def store_fast_twice(held, code, tstate, pc, oparg):
    store_fast(held, code, tstate, pc, oparg >> 4)
    return store_fast(held, code, tstate, pc, oparg & 15)


@describes('POP_TOP', 'END_FOR')
def pop_top(held, code, tstate, pc, oparg):
    value = held.pop()
    if isinstance(value, Ref):
        discard(held, code, pc, value.word)
    return pc


@describes('COPY')
def copy(held, code, tstate, pc, oparg):
    value = held.peek(oparg)
    if isinstance(value, Ref):
        retain(value.word)
    held.push(value)
    return pc


@describes('SWAP')
def swap(held, code, tstate, pc, oparg):
    top, other = held.peek(1), held.peek(oparg)
    held.put(1, other)
    held.put(oparg, top)
    return pc
