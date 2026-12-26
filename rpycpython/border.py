from rpython.rtyper.lltypesystem import lltype

from rpycpython.held import Ref
from rpycpython.host import functions, layout
from rpycpython.numbers import count, drop, droppable, owned
from rpycpython.raw import store_frame

dispose = functions('guest_dispose', [lltype.Signed], lltype.Void, raises=False)


def show_line(held, instruction):
    store_frame(held.frame, layout['INSTRUCTION'], instruction)


def reach_host(held, code, pc):
    held.write_out(code.locals, not code.unseen)
    show_line(held, code.at(pc))


def discard(held, code, pc, word):
    if droppable(word):
        drop(word)
    else:
        reach_host(held, code, pc)
        dispose(word)


def close(held, code, pc, value):
    if isinstance(value, Ref):
        discard(held, code, pc, value.word)


def reference_to(address):
    return address if count(address) >= 0 else address | 1


def discard_object(held, code, pc, address):
    if address != 0:
        discard(held, code, pc, reference_to(address))


def take(held, n):
    return owned(held.boxed(n)) & ~3
