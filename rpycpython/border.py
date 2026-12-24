from rpython.rtyper.lltypesystem import lltype

from rpycpython.groups import opaque_call
from rpycpython.host import functions, layout
from rpycpython.numbers import drop, droppable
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
