from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype

from rpycpython.border import close, show_line
from rpycpython.described.builtin_functions import kind_of
from rpycpython.described.c_functions import Plain, accepts, fail, invoke, perform
from rpycpython.described.primitive_operations import SUBSCRIPT
from rpycpython.groups import DECLINED, group
from rpycpython.numbers import layout as objects, leaf, retain_counted
from rpycpython.raw import fixed, load_int

SET_ITEM, SLICE = range(SUBSCRIPT + 1, SUBSCRIPT + 3)
plain_slot = leaf('plain_slot', [lltype.Signed] * 2)
subscripts = group('c_subscripts')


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
