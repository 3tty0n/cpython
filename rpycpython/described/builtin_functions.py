from rpython.rlib import jit
from rpython.rlib.hostanswers import AnswerDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.described.control_flow import truth
from rpycpython.described.data_structures import close, items_of, size_of
from rpycpython.described.data_structures import layout as sizes
from rpycpython.described.primitive_operations import SUBSCRIPT
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import internals
from rpycpython.numbers import Int, known, layout as objects, leaf, number, owned, retain_counted
from rpycpython.raw import fixed, load, load_int

describes = group('builtin_functions')
UNKNOWN = -1
DEFAULT = Ref(0)
character = leaf('character', [lltype.Signed] * 2)
find_in_dict = leaf('find_in_dict', [lltype.Signed] * 3)
ask_kind = leaf('is_kind', [lltype.Signed] * 2)


class CConfig(object):
    _compilation_info_ = internals('pycore_dict.h', 'pycore_unicodeobject.h')
    TEXT = rffi_platform.ConstantInteger('offsetof(PyASCIIObject, length) / 8')
    DICT = rffi_platform.ConstantInteger('offsetof(PyDictObject, ma_used) / 8')
    SET = rffi_platform.ConstantInteger('offsetof(PySetObject, used) / 8')


layout = rffi_platform.configure(CConfig)


def size_field(kind):
    if kind == known.text_type:
        return layout['TEXT']
    if kind == known.dict_type:
        return layout['DICT']
    if kind == known.set_type:
        return layout['SET']
    if kind == known.list_type or kind == known.tuple_type or kind == known.bytes_type:
        return sizes['SIZE']
    return -1


def length(value):
    if not isinstance(value, Ref):
        return None
    address = value.word & ~3
    field = size_field(fixed(load(address, objects['TYPE'])))
    return Int(load(address, field)) if field >= 0 else None


def ask_kinds(kind, tag, wanted, wanted_tag):
    return ask_kind(kind, wanted)


kinds = AnswerDomain(retain_counted).table('kind', ask_kinds, lambda kind, tag, wanted, wanted_tag: (), [])


def is_kind(kind, wanted):
    if kind == wanted:
        return 1
    if load(wanted, objects['TYPE']) != known.type_type:
        return UNKNOWN
    one, other = fixed(kind), fixed(wanted)
    if one != 0 and other != 0:
        tag, other_tag = fixed(load_int(one, objects['VERSION'])), fixed(load_int(other, objects['VERSION']))
        if tag != 0 and other_tag != 0:
            return kinds.find(one, tag, other, other_tag)
    return ask_kind(kind, wanted)


def kind_of(value):
    if isinstance(value, Ref):
        return load(value.word & ~3, objects['TYPE'])
    return known.int_type if isinstance(value, Int) else known.float_type


@jit.unroll_safe
def is_instance(value, wanted):
    if not isinstance(wanted, Ref):
        return UNKNOWN
    kind, wanted = kind_of(value), wanted.word & ~3
    if load(wanted, objects['TYPE']) != known.tuple_type:
        return is_kind(kind, wanted)
    for i in range(jit.promote(size_of(wanted))):
        answer = is_kind(kind, load(items_of(wanted), i))
        if answer != 0:
            return answer
    return 0


def look_up(held, container, key):
    address = container.word & ~3
    if load(address, objects['TYPE']) != known.dict_type:
        return UNKNOWN
    value = number(held, key)
    if isinstance(value, Int):
        return find_in_dict(address, 0, value.value)
    if not isinstance(key, Ref) or load(key.word & ~3, objects['TYPE']) != known.text_type:
        return UNKNOWN
    return find_in_dict(address, key.word & ~3, 0)


def kept(value):
    return Ref(owned(value.word)) if isinstance(value, Ref) and value.word & 1 != 0 else value


def called(held, function, oparg):
    receiver = held.peek(oparg + 1)
    if not isinstance(receiver, Ref):
        return None
    if receiver.word == 1:
        if function == known.len and oparg == 1:
            return length(held.peek(1))
        if function == known.isinstance and oparg == 2:
            answer = is_instance(held.peek(2), held.peek(1))
            return truth(answer != 0) if answer != UNKNOWN else None
    elif function == known.dict_get and 1 <= oparg <= 2:
        found = look_up(held, receiver, held.peek(oparg))
        if found > 0:
            return Ref(owned(found | 1))
        if found == 0:
            return DEFAULT if oparg == 2 else Ref(known.none)
    return None


@describes('CALL')
@jit.unroll_safe
def call_builtin(held, code, tstate, pc, oparg):
    function = held.peek(oparg + 2)
    if not isinstance(function, Ref):
        return DECLINED
    result = called(held, function.word & ~3, oparg)
    if result is None:
        return DECLINED
    values = [held.pop() for _ in range(oparg + 2)]
    returned = result is DEFAULT
    held.push(kept(values[0]) if returned else result)
    for i in range(returned, len(values)):
        close(held, code.at(pc), values[i])
    return pc + 3


@describes('BINARY_OP')
def text_subscript(held, code, tstate, pc, oparg):
    index, text = held.peek(1), held.peek(2)
    if oparg != SUBSCRIPT or not isinstance(text, Ref) or load(text.word & ~3, objects['TYPE']) != known.text_type:
        return DECLINED
    place = number(held, index)
    found = character(text.word & ~3, place.value) if isinstance(place, Int) else 0
    if found == 0:
        return DECLINED
    held.pop()
    held.put(1, Ref(found | 1))
    close(held, code.at(pc), index)
    close(held, code.at(pc), text)
    return pc + 5
