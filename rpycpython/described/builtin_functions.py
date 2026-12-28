from rpython.rlib import jit
from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import close, discard_object, show_line, take
from rpycpython.described.control_flow import truth
from rpycpython.described.data_structures import items_of, size_of
from rpycpython.described.data_structures import layout as sizes
from rpycpython.described.primitive_operations import SUBSCRIPT
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import internals
from rpycpython.numbers import Int, allocation, known, layout as objects, leaf, number, owned, retain_counted
from rpycpython.raw import fixed, load, load_constant, load_int, store

describes = group('builtin_functions')
UNKNOWN = -1
character = leaf('character', [lltype.Signed] * 2)
find_in_dict = leaf('find_in_dict', [lltype.Signed] * 3)
find_in_set = leaf('find_in_set', [lltype.Signed] * 3)
place_in_dict = leaf('place_in_dict', [lltype.Signed] * 3)
add_to_dict = allocation('add_to_dict', [lltype.Signed] * 3)
ask_kind = leaf('is_kind', [lltype.Signed] * 2)


class CConfig(object):
    _compilation_info_ = internals('pycore_dict.h', 'pycore_unicodeobject.h')
    TEXT = rffi_platform.ConstantInteger('offsetof(PyASCIIObject, length) / 8')
    DICT = rffi_platform.ConstantInteger('offsetof(PyDictObject, ma_used) / 8')
    SET = rffi_platform.ConstantInteger('offsetof(PySetObject, used) / 8')
    ALLOCATED = rffi_platform.ConstantInteger('offsetof(PyListObject, allocated) / 8')
    METHOD = rffi_platform.ConstantInteger('offsetof(PyMethodDescrObject, d_method) / 8')
    DEFINITION = rffi_platform.ConstantInteger('offsetof(PyCFunctionObject, m_ml) / 8')
    RECEIVER = rffi_platform.ConstantInteger('offsetof(PyCFunctionObject, m_self) / 8')


layout = rffi_platform.configure(CConfig)


def size_field(kind):
    if kind == known.text_type:
        return layout['TEXT']
    if kind == known.dict_type:
        return layout['DICT']
    if kind == known.set_type or kind == known.frozenset_type:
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


kinds = LookupDomain(retain_counted).table('kind', ask_kinds, lambda kind, tag, wanted, wanted_tag: (), [])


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
        if value.content is None:
            return load(value.word & ~3, objects['TYPE'])
        value = value.content
    return known.int_type if isinstance(value, Int) else known.float_type


@jit.unroll_safe
def is_instance(value, wanted):
    if not isinstance(wanted, Ref):
        return UNKNOWN
    kind, wanted = kind_of(value), wanted.word & ~3
    if load(wanted, objects['TYPE']) != known.tuple_type:
        return is_kind(kind, wanted)
    for i in range(jit.promote(size_of(wanted))):
        result = is_kind(kind, load(items_of(wanted), i))
        if result != 0:
            return result
    return 0


def type_of(value):
    return load(value.word & ~3, objects['TYPE']) if isinstance(value, Ref) else 0


def key_of(held, value):
    content = number(held, value)
    if isinstance(content, Int):
        return 0, content.value
    if isinstance(value, Ref) and type_of(value) == known.text_type:
        return value.word & ~3, 0
    return UNKNOWN, 0


def find(held, container, key):
    kind = type_of(container)
    if kind != known.dict_type and kind != known.set_type and kind != known.frozenset_type:
        return UNKNOWN
    text, content = key_of(held, key)
    if text == UNKNOWN:
        return UNKNOWN
    assert isinstance(container, Ref)
    address = container.word & ~3
    return find_in_dict(address, text, content) if kind == known.dict_type else find_in_set(address, text, content)


def append(held, receiver):
    if type_of(receiver) != known.list_type:
        return False
    address = receiver.word & ~3
    size = size_of(address)
    if size >= load(address, layout['ALLOCATED']):
        return False
    store(items_of(address), size, take(held, 1))
    store(address, sizes['SIZE'], size + 1)
    return True


def binds(function, method):
    return load(function, layout['DEFINITION']) == load_constant(method, layout['METHOD'])


def unbound(function, receiver):
    if receiver.word == 1 and load(function, objects['TYPE']) == known.builtin_type:
        method = known.dict_get if binds(function, known.dict_get) else known.list_append if binds(function, known.list_append) else 0
        if method != 0:
            return method, Ref(load(function, layout['RECEIVER']) | 1)
    return function, receiver


def called(held, function, receiver, oparg):
    if receiver.word == 1 and oparg == 1:
        if function == known.len:
            return length(held.peek(1)), 0
        if function == known.type_type:
            return Ref(owned(kind_of(held.peek(1)) | 1)), 0
    if receiver.word == 1 and oparg == 2 and function == known.isinstance:
        result = is_instance(held.peek(2), held.peek(1))
        return truth(result != 0) if result != UNKNOWN else None, 0
    function, receiver = unbound(function, receiver)
    if receiver.word == 1:
        return None, 0
    if function == known.list_append and oparg == 1 and append(held, receiver):
        return Ref(known.none), 1
    if function == known.dict_get and 1 <= oparg <= 2 and type_of(receiver) == known.dict_type:
        found = find(held, receiver, held.peek(oparg))
        if found > 0:
            return Ref(owned(found | 1)), 0
        if found == 0:
            return (kept(held.peek(1)), 1) if oparg == 2 else (Ref(known.none), 0)
    return None, 0


def kept(value):
    return Ref(owned(value.word)) if isinstance(value, Ref) and value.word & 1 != 0 else value


@describes('TO_BOOL')
def filled(held, code, tstate, pc, oparg):
    value = held.peek(1)
    size = length(value)
    if size is None:
        return DECLINED
    held.pop()
    held.push(truth(size.value != 0))
    close(held, code, pc, value)
    return pc + 3


@describes('LIST_APPEND')
def list_append(held, code, tstate, pc, oparg):
    container = held.peek(oparg + 1)
    if not isinstance(container, Ref) or not append(held, container):
        return DECLINED
    held.pop()
    return pc


@jit.unroll_safe
def finish_call(held, code, pc, operands, result, moved, target):
    values = [held.pop() for _ in range(operands)]
    held.push(result)
    for i in range(moved, operands):
        close(held, code, pc, values[i])
    return target


@describes('CALL', of=['builtin_type', 'descriptor_type', 'type_type'])
def call_builtin(held, code, tstate, pc, oparg):
    function, receiver = held.peek(oparg + 2), held.peek(oparg + 1)
    if not isinstance(function, Ref) or not isinstance(receiver, Ref):
        return DECLINED
    result, moved = called(held, function.word & ~3, receiver, oparg)
    return DECLINED if result is None else finish_call(held, code, pc, oparg + 2, result, moved, pc + 3)


@describes('LIST_APPEND')
def list_append(held, code, tstate, pc, oparg):
    values = held.peek(oparg + 1)
    held.settle(1)
    if not isinstance(values, Ref) or not append(held, values):
        return DECLINED
    held.pop()
    return pc


@describes('BINARY_OP', of=['text_type', 'dict_type'])
def subscript(held, code, tstate, pc, oparg):
    if oparg != SUBSCRIPT:
        return DECLINED
    index, container = held.peek(1), held.peek(2)
    if type_of(container) == known.text_type:
        assert isinstance(container, Ref)
        place = number(held, index)
        found = character(container.word & ~3, place.value) if isinstance(place, Int) else 0
        result = found | 1
    elif type_of(container) == known.dict_type:
        found = find(held, container, index)
        result = owned(found | 1) if found > 0 else 0
    else:
        return DECLINED
    if found <= 0:
        return DECLINED
    held.pop()
    held.put(1, Ref(result))
    close(held, code, pc, index)
    close(held, code, pc, container)
    return pc + 5


@describes('CONTAINS_OP', of=['dict_type', 'set_type', 'frozenset_type'])
def contains(held, code, tstate, pc, oparg):
    container, value = held.peek(1), held.peek(2)
    found = find(held, container, value)
    if found == UNKNOWN:
        return DECLINED
    held.pop()
    held.put(1, truth((found != 0) != (oparg != 0)))
    close(held, code, pc, value)
    close(held, code, pc, container)
    return pc + 1


@describes('STORE_SUBSCR', of=['dict_type'])
@jit.unroll_safe
def store_in_dict(held, code, tstate, pc, oparg):
    index, container = held.peek(1), held.peek(2)
    if type_of(container) != known.dict_type:
        return DECLINED
    text, content = key_of(held, index)
    if text == UNKNOWN:
        return DECLINED
    assert isinstance(container, Ref)
    address = container.word & ~3
    place = place_in_dict(address, text, content)
    if place == UNKNOWN:
        return DECLINED
    old = 0
    if place != 0:
        old = load(place, 0)
        store(place, 0, take(held, 3))
    else:
        size = load(address, layout['DICT'])
        show_line(held, code.at(pc))
        if add_to_dict(address, held.boxed(1) & ~3, held.boxed(3)) == UNKNOWN:
            return DECLINED
        store(address, layout['DICT'], size + 1)
    index = held.pop()
    held.pop()
    held.pop()
    close(held, code, pc, index)
    discard_object(held, code, pc, old)
    close(held, code, pc, container)
    return pc + 1
