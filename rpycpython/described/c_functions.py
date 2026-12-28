from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype

from rpycpython.border import show_line
from rpycpython.described.builtin_functions import finish_call, kind_of, layout as builtins
from rpycpython.groups import DECLINED, group, returned_to
from rpycpython.held import EMPTY, Ref
from rpycpython.numbers import Int, allocation, known, layout as objects, leaf, number, retain_counted
from rpycpython.raw import fixed, load, load_int

describes = group('c_functions')
NOT_PLAIN, TAKES_NONE, TAKES_ONE, TAKES_TWO, TAKES_MANY, TAKES_NAMES = range(6)
NOTHING, ANYTHING, SMALL = range(3)
MOST = 3
plain_function = leaf('plain_function', [lltype.Signed] * 3)
call_with_none = allocation('call_with_none', [lltype.Signed] * 2)
call_with_one = allocation('call_with_one', [lltype.Signed] * 3)
call_with_two = allocation('call_with_two', [lltype.Signed] * 4)
call_with_many = allocation('call_with_many', [lltype.Signed] * 7)


class Plain(object):
    _immutable_fields_ = ['kind', 'takes', 'or_takes', 'function']

    def __init__(self, answer):
        self.kind = load(answer, 0)
        self.takes = load(answer, 1)
        self.or_takes = load(answer, 2)
        self.function = load(answer, 3)


def ask_plain(definition, owner, tag, given):
    return Plain(plain_function(definition, owner, given))


plains = LookupDomain(retain_counted).table('plain', ask_plain, lambda definition, owner, tag, given: (), [])


def definition_of(function, receiver):
    kind = load(function, objects['TYPE'])
    if kind == known.descriptor_type and receiver.word != EMPTY:
        return load(function, builtins['METHOD']), receiver.word & ~3
    if kind == known.builtin_type and receiver.word == EMPTY:
        return load(function, builtins['DEFINITION']), load(function, builtins['RECEIVER'])
    return 0, 0


def plain_of(definition, receiver, given):
    kind = fixed(load(receiver, objects['TYPE']))
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    owner = fixed(receiver) if kind == known.module_type else kind
    return plains.find(definition, owner, tag, given) if tag != 0 and owner != 0 else None


@jit.unroll_safe
def accepts(held, plain, places):
    if plain is None or plain.kind == NOT_PLAIN:
        return False
    if plain.takes != ANYTHING:
        for place in places:
            value = held.peek(place)
            if plain.takes == SMALL:
                if not isinstance(number(held, value), Int):
                    return False
                continue
            kind = kind_of(value)
            if kind != plain.takes and kind != plain.or_takes:
                return False
    return True


def address_at(held, places, i):
    return held.boxed(places[i]) & ~3 if i < len(places) else 0


def invoke(held, plain, receiver, places):
    first, second = address_at(held, places, 0), address_at(held, places, 1)
    if plain.kind == TAKES_NONE:
        return call_with_none(plain.function, receiver)
    if plain.kind == TAKES_ONE:
        return call_with_one(plain.function, receiver, first)
    if plain.kind == TAKES_TWO:
        return call_with_two(plain.function, receiver, first, second)
    return call_with_many(plain.function, int(plain.kind == TAKES_NAMES), receiver, len(places), first, second, address_at(held, places, 2))


def fail(held, target):
    held.complete()
    return returned_to(target)


@jit.unroll_safe
def arguments(given):
    return [given - i for i in range(given)]


def perform(held, code, pc, plain, receiver, given, operands, target):
    places = arguments(given)
    if not accepts(held, plain, places):
        return DECLINED
    show_line(held, code.at(pc))
    result = invoke(held, plain, receiver if receiver != 0 else held.boxed(operands) & ~3, places)
    if result == 0:
        return fail(held, target)
    return finish_call(held, code, pc, operands, Ref(result), 0, target)


@describes('CALL', of=['builtin_type', 'descriptor_type'])
def call_plain(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if oparg > MOST or not isinstance(function, Ref) or not isinstance(receiver, Ref):
        return DECLINED
    definition, target = definition_of(function.word & ~3, receiver)
    definition = fixed(definition) if target != 0 else 0
    if definition == 0:
        return DECLINED
    return perform(held, code, pc, plain_of(definition, target, oparg), target, oparg, oparg + 2, pc + 3)
