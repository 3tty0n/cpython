from rpython.rtyper.lltypesystem import lltype

from rpycpython.held import Ref
from rpycpython.host import functions, layout
from rpycpython.numbers import count, drop, droppable, owned
from rpycpython.raw import store_frame

dispose = functions('guest_dispose', [lltype.Signed], lltype.Void, raises=False)


def show_line(held, instruction):
    store_frame(held.frame, layout['INSTRUCTION'], instruction)


def reach_host(held, instruction):
    held.complete()
    show_line(held, instruction)


def discard(held, instruction, word):
    if droppable(word):
        drop(word)
    else:
        reach_host(held, instruction)
        dispose(word)


def close(held, instruction, value):
    if isinstance(value, Ref):
        discard(held, instruction, value.word)


def reference_to(address):
    return address if count(address) >= 0 else address | 1


def discard_object(held, instruction, address):
    if address != 0:
        discard(held, instruction, reference_to(address))


def take(held, n):
    return owned(held.boxed(n)) & ~3
