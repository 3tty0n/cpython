from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard, show_line
from rpycpython.described.data_structures import is_sequence, items_of, size_of
from rpycpython.groups import DECLINED, group
from rpycpython.held import EMPTY, Ref
from rpycpython.host import internals
from rpycpython.numbers import Int, allocation, drop, known, layout as objects, owned
from rpycpython.raw import load, store

describes = group('iteration_protocol')
new_range_iterator = allocation('new_range_iterator', [lltype.Signed])


class CConfig(object):
    _compilation_info_ = internals('pycore_range.h', 'pycore_stackref.h')
    START = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, start) / 8')
    STEP = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, step) / 8')
    LEFT = rffi_platform.ConstantInteger('offsetof(_PyRangeIterObject, len) / 8')
    COUNTER = rffi_platform.ConstantInteger('Py_INT_TAG')
    SHIFT = rffi_platform.ConstantInteger('Py_TAGGED_SHIFT')


layout = rffi_platform.configure(CConfig)


@describes('GET_ITER', of=['list_type', 'tuple_type', 'range_object_type'])
def get_iter(held, code, tstate, pc, oparg):
    iterable = held.peek(1)
    if not isinstance(iterable, Ref):
        return DECLINED
    address = iterable.word & ~3
    if is_sequence(address):
        held.push(Ref(layout['COUNTER']))
        return pc + 1
    if load(address, objects['TYPE']) != known.range_object_type:
        return DECLINED
    show_line(held, code.at(pc))
    iterator = new_range_iterator(address)
    if iterator == 0:
        return DECLINED
    held.put(1, Ref(iterator))
    held.push(Ref(EMPTY))
    drop(iterable.word)
    return pc + 1


@describes('FOR_ITER', of=['list_type', 'tuple_type', 'range_type'])
def for_iter(held, code, tstate, pc, oparg):
    counter, iterator = held.peek(1), held.peek(2)
    if not isinstance(iterator, Ref) or not isinstance(counter, Ref):
        return DECLINED
    address = iterator.word & ~3
    if counter.word & 3 == layout['COUNTER']:
        if not is_sequence(address):
            return DECLINED
        i = counter.word >> layout['SHIFT']
        if i >= size_of(address):
            return pc + 2 + oparg
        held.put(1, Ref(counter.word + (1 << layout['SHIFT'])))
        held.push(Ref(owned(load(items_of(address), i) | 1)))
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
    discard(held, code, pc, iterator.word)
    return pc
