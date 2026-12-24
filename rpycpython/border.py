from rpython.rtyper.lltypesystem import lltype

from rpycpython.groups import opaque_call
from rpycpython.held import Ref
from rpycpython.host import functions, layout
from rpycpython.numbers import count, drop, droppable, owned
from rpycpython.raw import load, store

dispose = functions('guest_dispose', [lltype.Signed], lltype.Void, raises=False)


def reach_host(held, visible, runs_code):
    held.expose(visible)
    if opaque_call.described or runs_code and held.knows_locals() and load(held.frame, layout['FRAME_OBJECT']) != 0:
        held.complete()


def reach_host_at(held, instruction):
    reach_host(held, held.depth, True)
    store(held.frame, layout['INSTRUCTION'], instruction)


def discard(held, instruction, word):
    if droppable(word):
        drop(word)
    else:
        reach_host_at(held, instruction)
        dispose(word)


def discard_object(held, instruction, address):
    if address != 0:
        discard(held, instruction, address if count(address) >= 0 else address | 1)


def take(held, n):
    held.write(held.depth - n)
    value = held.peek(n)
    assert isinstance(value, Ref)
    return owned(value.word) & ~3
