from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype

from rpycpython.border import close, show_line
from rpycpython.described.builtin_functions import character, kind_of
from rpycpython.described.c_functions import MOST, Plain, accepts, fail, invoke, perform
from rpycpython.described.iteration_protocol import layout as counters
from rpycpython.described.primitive_operations import ADD, INPLACE, SUBSCRIPT
from rpycpython.groups import DECLINED, group, numbers
from rpycpython.held import EMPTY, Ref
from rpycpython.numbers import known, layout as objects, leaf, retain_counted
from rpycpython.raw import fixed, load, load_int

SET_ITEM, SLICE, INVERT, NEGATIVE, NEW, ITER, NEXT = range(SUBSCRIPT + 1, SUBSCRIPT + 8)
plain_slot = leaf('plain_slot', [lltype.Signed] * 2)
subscripts, arithmetic, constructors, iterators = [group(name) for name in ['c_subscripts', 'c_numbers', 'c_types', 'c_iterators']]


def ask_slot(kind, tag, which):
    return Plain(plain_slot(kind, which))


slots = LookupDomain(retain_counted).table('slot', ask_slot, lambda kind, tag, which: (), [])


def slot_of(kind, which):
    kind = fixed(kind)
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    return slots.find(kind, tag, which) if tag != 0 else None


def call_slot(held, code, pc, which, given, target):
    return perform(held, code, pc, slot_of(kind_of(held.peek(given + 1)), which), 0, given, given + 1, target)


@subscripts('BINARY_OP')
def subscript(held, code, tstate, pc, oparg):
    return call_slot(held, code, pc, SUBSCRIPT, 1, pc + 5) if oparg == SUBSCRIPT else DECLINED


@subscripts('BINARY_SLICE')
def binary_slice(held, code, tstate, pc, oparg):
    return call_slot(held, code, pc, SLICE, 2, pc)


@subscripts('STORE_SUBSCR')
@jit.unroll_safe
def store_subscript(held, code, tstate, pc, oparg):
    plain, places = slot_of(kind_of(held.peek(2)), SET_ITEM), [1, 3]
    if not accepts(held, plain, places):
        return DECLINED
    show_line(held, code.at(pc))
    if invoke(held, plain, held.boxed(2) & ~3, places) == 0:
        return fail(held, pc + 1)
    for value in [held.pop() for _ in range(3)]:
        close(held, code, pc, value)
    return pc + 1


def grows_local(held, code, pc):
    left = held.peek(2)
    return code.opcode(pc) == numbers['STORE_FAST'] and isinstance(left, Ref) and held.local_word(code.oparg(pc)) & ~3 == left.word & ~3


@arithmetic('BINARY_OP')
def binary_op(held, code, tstate, pc, oparg):
    if oparg == SUBSCRIPT or oparg % INPLACE == ADD and kind_of(held.peek(2)) == known.text_type and grows_local(held, code, pc + 5):
        return DECLINED
    return call_slot(held, code, pc, oparg, 1, pc + 5)


@arithmetic('UNARY_INVERT')
def invert(held, code, tstate, pc, oparg):
    return call_slot(held, code, pc, INVERT, 0, pc)


@arithmetic('UNARY_NEGATIVE')
def negative(held, code, tstate, pc, oparg):
    return call_slot(held, code, pc, NEGATIVE, 0, pc)


@constructors('CALL', of=['type_type'])
def call_type(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if oparg > MOST or not isinstance(function, Ref) or not isinstance(receiver, Ref) or receiver.word != EMPTY:
        return DECLINED
    kind = function.word & ~3
    if load(kind, objects['TYPE']) != known.type_type:
        return DECLINED
    return perform(held, code, pc, slot_of(kind, NEW), kind, oparg, oparg + 2, pc + 3)


@iterators('GET_ITER')
def get_iter(held, code, tstate, pc, oparg):
    if kind_of(held.peek(1)) == known.text_type:
        held.push(Ref(counters['COUNTER']))
        return pc + 1
    target = call_slot(held, code, pc, ITER, 0, pc + 1)
    if target == pc + 1:
        held.push(Ref(EMPTY))
    return target


@iterators('FOR_ITER')
def for_iter(held, code, tstate, pc, oparg):
    counter, iterator = held.peek(1), held.peek(2)
    if not isinstance(counter, Ref) or not isinstance(iterator, Ref):
        return DECLINED
    address, kind = iterator.word & ~3, kind_of(iterator)
    if counter.word & 3 == counters['COUNTER']:
        found = character(address, counter.word >> counters['SHIFT']) if kind == known.text_type else 0
        if found == 0:
            return DECLINED
        held.put(1, Ref(counter.word + (1 << counters['SHIFT'])))
        held.push(Ref(found | 1))
        return pc + 1
    plain = slot_of(kind, NEXT)
    found = invoke(held, plain, address, []) if accepts(held, plain, []) else 0
    if found == 0:
        return DECLINED
    held.push(Ref(found))
    return pc + 1
