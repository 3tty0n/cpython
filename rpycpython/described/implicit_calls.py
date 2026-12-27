from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype

from rpycpython.border import close
from rpycpython.codes import name_of
from rpycpython.described.function_calls import accepts, code_of, is_monitored, push_result, run, take_arguments
from rpycpython.described.member_lookup import PROPERTY, member_of
from rpycpython.described.primitive_operations import SUBSCRIPT
from rpycpython.groups import DECLINED, group, returned_to
from rpycpython.held import EMPTY, Ref
from rpycpython.host import functions
from rpycpython.numbers import layout as objects, leaf, owned, retain_counted
from rpycpython.raw import fixed, load, load_int

describes = group('implicit_calls')
GET_ITEM, SET_ITEM = range(2)
host_special = leaf('special', [lltype.Signed] * 2)
forget = functions('guest_forget', [lltype.Signed], lltype.Void, raises=False)


def ask_special(kind, tag, which):
    return host_special(kind, which)


specials = LookupDomain(retain_counted).table('special', ask_special, lambda kind, tag, which: (), [])


def special_of(value, which):
    kind = fixed(load(value.word & ~3, objects['TYPE'])) if isinstance(value, Ref) else 0
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    return specials.find(kind, tag, which) if tag != 0 else 0


@describes('LOAD_ATTR')
def read_property(held, code, tstate, pc, oparg):
    owner = held.peek(1)
    if oparg & 1 or not isinstance(owner, Ref):
        return DECLINED
    member = member_of(owner.word & ~3, name_of(code, oparg >> 1))
    if member is None or member.kind != PROPERTY:
        return DECLINED
    called = code_of(member.word)
    if not accepts(member.word, called, 1, tstate):
        return DECLINED
    result = run(held, code, tstate, pc, owned(member.word | 1), called, take_arguments(held, 1, 1))
    return push_result(held, code, pc + 9, result)


@describes('BINARY_OP')
def get_item(held, code, tstate, pc, oparg):
    function = special_of(held.peek(2), GET_ITEM) if oparg == SUBSCRIPT else 0
    called = code_of(function)
    if not accepts(function, called, 2, tstate):
        return DECLINED
    result = run(held, code, tstate, pc, owned(function | 1), called, take_arguments(held, 2, 2))
    return push_result(held, code, pc + 5, result)


def lend(held, n):
    held.settle(n)
    value = held.peek(n)
    if isinstance(value, Ref):
        return Ref(owned(value.word | 1), value.content)
    held.put(n, Ref(EMPTY))
    return value


@describes('STORE_SUBSCR')
@jit.unroll_safe
def set_item(held, code, tstate, pc, oparg):
    function = special_of(held.peek(2), SET_ITEM)
    called = code_of(function)
    if not accepts(function, called, 3, tstate):
        return DECLINED
    result = run(held, code, tstate, pc, owned(function | 1), called, [lend(held, 2), lend(held, 1), lend(held, 3)])
    if result is None:
        forget(held.frame)
        return returned_to(pc + 1)
    close(held, code.at(pc), result)
    for _ in range(3):
        close(held, code.at(pc), held.pop())
    if is_monitored(code):
        held.complete()
        return returned_to(pc + 1)
    return pc + 1
