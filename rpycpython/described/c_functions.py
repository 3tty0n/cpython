from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import show_line
from rpycpython.described.builtin_functions import finish_call, kind_of, layout as builtins
from rpycpython.described.data_structures import word_at
from rpycpython.groups import DECLINED, group, returned_to
from rpycpython.held import EMPTY, Ref
from rpycpython.host import internals
from rpycpython.numbers import allocation, known, layout as objects, leaf, retain_counted
from rpycpython.raw import fixed, load, load_constant, load_int

describes = group('c_functions')
NOT_PLAIN, TAKES_ONE, TAKES_MANY, TAKES_NAMES = range(4)
ANYTHING = 1
MOST = 3
plain_function = leaf('plain_function', [lltype.Signed] * 3)
call_with_one = allocation('call_with_one', [lltype.Signed] * 3)
call_with_many = allocation('call_with_many', [lltype.Signed] * 7)


class CConfig(object):
    _compilation_info_ = internals()
    FUNCTION = rffi_platform.ConstantInteger('offsetof(PyMethodDef, ml_meth) / 8')


layout = rffi_platform.configure(CConfig)


class Plain(object):
    _immutable_fields_ = ['kind', 'takes', 'or_takes']

    def __init__(self, answer):
        self.kind = load(answer, 0)
        self.takes = load(answer, 1)
        self.or_takes = load(answer, 2)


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
def accepts(held, plain, given):
    if plain is None or plain.kind == NOT_PLAIN:
        return False
    if plain.takes != ANYTHING:
        for i in range(given):
            kind = kind_of(held.peek(i + 1))
            if kind != plain.takes and kind != plain.or_takes:
                return False
    return True


def address_at(held, given, i):
    return word_at(held, given, i) & ~3


@describes('CALL')
def call_plain(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if oparg > MOST or not isinstance(function, Ref) or not isinstance(receiver, Ref):
        return DECLINED
    definition, target = definition_of(function.word & ~3, receiver)
    definition = fixed(definition) if target != 0 else 0
    if definition == 0:
        return DECLINED
    plain = plain_of(definition, target, oparg)
    if not accepts(held, plain, oparg):
        return DECLINED
    show_line(held, code.at(pc))
    address = load_constant(definition, layout['FUNCTION'])
    first = address_at(held, oparg, 0)
    if plain.kind == TAKES_ONE:
        result = call_with_one(address, target, first)
    else:
        result = call_with_many(address, int(plain.kind == TAKES_NAMES), target, oparg, first, address_at(held, oparg, 1), address_at(held, oparg, 2))
    if result == 0:
        held.complete()
        return returned_to(pc + 3)
    return finish_call(held, code, pc, oparg, Ref(result), 0)
