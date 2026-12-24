from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard
from rpycpython.described.data_structures import items_of, size_of
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import internals
from rpycpython.numbers import Int, known, layout as objects, owned
from rpycpython.raw import load, store

describes = group('iteration_protocol')


class CConfig(object):
    _compilation_info_ = internals('pycore_range.h', 'pycore_stackref.h')
    START = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, start) / 8')
    STEP = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, step) / 8')
    LEFT = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, len) / 8')
    COUNTER = rffi_platform.ConstantInteger('Py_INT_TAG')
    SHIFT = rffi_platform.ConstantInteger('Py_TAGGED_SHIFT')


layout = rffi_platform.configure(CConfig)


@describes('GET_ITER')
def get_iter(held, code, tstate, pc, oparg):
    iterable = held.peek(1)
    if not isinstance(iterable, Ref):
        return DECLINED
    kind = load(iterable.word & ~3, objects['TYPE'])
    if kind != known.list_type and kind != known.tuple_type:
        return DECLINED
    held.push(Ref(layout['COUNTER']))
    return pc + 1


@describes('FOR_ITER')
def for_iter(held, code, tstate, pc, oparg):
    counter, iterator = held.peek(1), held.peek(2)
    if not isinstance(iterator, Ref) or not isinstance(counter, Ref):
        return DECLINED
    address = iterator.word & ~3
    if counter.word & 3 == layout['COUNTER']:
        items = items_of(address)
        if items == 0:
            return DECLINED
        i = counter.word >> layout['SHIFT']
        if i >= size_of(address):
            return pc + 2 + oparg
        held.put(1, Ref(counter.word + (1 << layout['SHIFT'])))
        held.push(Ref(owned(load(items, i) | 1)))
        return pc + 1
    if load(address, objects['TYPE']) != known.range_type:
        return DECLINED
    left = load(address, layout['LEFT'])
    if left <= 0:
        return pc + 2 + oparg
    value = load(address, layout['START'])
    store(address, layout['START'], value + load(address, layout['STEP']))
    store(address, layout['LEFT'], left - 1)
    held.push(Int(value))
    return pc + 1


@describes('POP_ITER')
def pop_iter(held, code, tstate, pc, oparg):
    iterator = held.peek(2)
    if not isinstance(iterator, Ref):
        return DECLINED
    held.pop()
    held.pop()
    discard(held, code.at(pc), iterator.word)
    return pc
