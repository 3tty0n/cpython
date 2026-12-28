from rpython.rlib import jit
from rpython.rlib.objectmodel import specialize
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import close, discard, discard_object, show_line, take
from rpycpython.described.control_flow import truth
from rpycpython.described.primitive_operations import EQUAL, NOT_EQUAL, SUBSCRIPT
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import internals
from rpycpython.numbers import Int, allocation, drop, known, layout as objects, leaf, number, owned
from rpycpython.raw import load, store

describes = group('data_structures')
same_text = leaf('same_text', [lltype.Signed] * 2)
MOST = 4
new_tuple = allocation('new_tuple', [lltype.Signed] * (MOST + 1))
new_dict = allocation('new_dict', [])
new_list = allocation('new_list', [lltype.Signed] * (MOST + 1))


class CConfig(object):
    _compilation_info_ = internals('pycore_list.h')
    SIZE = rffi_platform.ConstantInteger('offsetof(PyVarObject, ob_size) / 8')
    LIST = rffi_platform.ConstantInteger('offsetof(PyListObject, ob_item) / 8')
    TUPLE = rffi_platform.ConstantInteger('offsetof(PyTupleObject, ob_item)')


layout = rffi_platform.configure(CConfig)


def size_of(address):
    return load(address, layout['SIZE'])


def is_sequence(address):
    kind = load(address, objects['TYPE'])
    return kind == known.list_type or kind == known.tuple_type


def items_of(address):
    kind = load(address, objects['TYPE'])
    if kind == known.list_type:
        return load(address, layout['LIST'])
    if kind == known.tuple_type:
        return address + layout['TUPLE']
    return 0


def place_of(held, container, index):
    if not isinstance(container, Ref):
        return 0
    address = container.word & ~3
    items = items_of(address)
    index = number(held, index) if items != 0 else None
    if not isinstance(index, Int):
        return 0
    i = index.value
    size = size_of(address)
    if i < 0:
        i += size
    if i < 0 or i >= size:
        return 0
    return items + 8 * i


@describes('BINARY_OP', of=['list_type', 'tuple_type'])
def subscript(held, code, tstate, pc, oparg):
    if oparg != SUBSCRIPT:
        return DECLINED
    index, container = held.peek(1), held.peek(2)
    place = place_of(held, container, index)
    if place == 0:
        return DECLINED
    held.pop()
    held.put(1, Ref(owned(load(place, 0) | 1)))
    close(held, code, pc, index)
    close(held, code, pc, container)
    return pc + 5


@describes('STORE_SUBSCR', of=['list_type'])
@jit.unroll_safe
def store_subscript(held, code, tstate, pc, oparg):
    index, container = held.peek(1), held.peek(2)
    place = place_of(held, container, index)
    if place == 0 or not isinstance(container, Ref) or load(container.word & ~3, objects['TYPE']) != known.list_type:
        return DECLINED
    old = load(place, 0)
    store(place, 0, take(held, 3))
    for _ in range(3):
        held.pop()
    close(held, code, pc, index)
    discard_object(held, code, pc, old)
    close(held, code, pc, container)
    return pc + 1


@describes('UNPACK_SEQUENCE')
@jit.unroll_safe
def unpack_sequence(held, code, tstate, pc, oparg):
    sequence = held.peek(1)
    if not isinstance(sequence, Ref):
        return DECLINED
    address = sequence.word & ~3
    items = items_of(address)
    if items == 0 or size_of(address) != oparg:
        return DECLINED
    held.pop()
    for i in range(oparg - 1, -1, -1):
        held.push(Ref(owned(load(items, i) | 1)))
    discard(held, code, pc, sequence.word)
    return pc + 1


@describes('COMPARE_OP', of=['text_type'])
def compare_texts(held, code, tstate, pc, oparg):
    right, left = held.peek(1), held.peek(2)
    if oparg >> 5 != EQUAL and oparg >> 5 != NOT_EQUAL or not isinstance(left, Ref) or not isinstance(right, Ref):
        return DECLINED
    a, b = left.word & ~3, right.word & ~3
    if load(a, objects['TYPE']) != known.text_type or load(b, objects['TYPE']) != known.text_type:
        return DECLINED
    same = a == b or same_text(a, b) != 0
    held.pop()
    held.pop()
    held.push(truth(same == (oparg >> 5 == EQUAL)))
    drop(left.word)
    drop(right.word)
    return pc + 1


def word_at(held, n, i):
    return held.boxed(n - i) if i < n else 0


@specialize.arg(1)
@jit.unroll_safe
def display(held, make, code, pc, n):
    if n > MOST:
        return DECLINED
    show_line(held, code.at(pc))
    made = make(n, word_at(held, n, 0), word_at(held, n, 1), word_at(held, n, 2), word_at(held, n, 3))
    if made == 0:
        return DECLINED
    for _ in range(n):
        held.pop()
    held.push(Ref(made))
    return pc


@describes('BUILD_TUPLE')
def build_tuple(held, code, tstate, pc, oparg):
    return display(held, new_tuple, code, pc, oparg)


@describes('BUILD_LIST')
def build_list(held, code, tstate, pc, oparg):
    return display(held, new_list, code, pc, oparg)


@describes('BUILD_MAP')
def build_map(held, code, tstate, pc, oparg):
    if oparg != 0:
        return DECLINED
    show_line(held, code.at(pc))
    made = new_dict()
    if made == 0:
        return DECLINED
    held.push(Ref(made))
    return pc
