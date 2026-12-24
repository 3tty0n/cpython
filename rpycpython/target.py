import sys

import py
sys.path.insert(0, str(py.path.local(__file__).dirpath().dirpath()))

from rpython.rlib import jit
from rpython.rlib.entrypoint import entrypoint_lowlevel
from rpython.rlib.hoststubs import Envelope
from rpython.rtyper.lltypesystem import rffi

from rpycpython.check import check
from rpycpython.codes import Code, codes
from rpycpython.described.function_calls import activation_of
from rpycpython.described.name_resolution import changed
from rpycpython.groups import describe
from rpycpython.held import Fresh, Ref
from rpycpython.host import stubs
from rpycpython.interp import interpret
from rpycpython.numbers import known
from rpycpython.running import running


def adopt(address, text, length):
    return codes.adopt(Code(address, rffi.charpsize2str(text, length)))


def drop(index):
    codes.drop(index)


def evaluate(index, frame, tstate, next_instr):
    code = codes.all[index]
    known.fill()
    held = activation_of(frame, code)
    held.sync()
    running.enter(held)
    try:
        result = interpret(code, tstate, (next_instr - code.start) >> 1, held)
    finally:
        running.leave(held)
    if result is None:
        return 0
    if isinstance(result, Ref):
        return result.word
    assert isinstance(result, Fresh)
    return result.box(1)


def complete():
    running.complete()


def set_groups(text):
    describe(rffi.charp2str(text))


def set_check(level):
    check.set(level)


def set_param(text):
    jit.set_user_param(None, rffi.charp2str(text))
    return 0


def nothing(e):
    pass


failure = Envelope(report=nothing, failed=1)
installs = [
    stubs.callback('adopt', 'long code, str text, long length', 'long')(adopt),
    stubs.callback('drop', 'long code', 'void')(drop),
    stubs.callback('evaluate', 'long code, long frame, long tstate, long next_instr', 'long',
                   calls_host=True)(evaluate, failure),
    stubs.callback('complete', '', 'void')(complete),
    stubs.callback('changed', 'long scope, long name', 'void')(changed),
    stubs.callback('describe', 'str text', 'void')(set_groups),
    stubs.callback('check', 'long level', 'void')(set_check),
    stubs.callback('set_param', 'str text', 'long')(set_param, failure)]


@entrypoint_lowlevel('main', [], c_name='guest_start')
def start():
    for install in installs:
        install()


def entry_point(argv):
    return 0


def target(driver, args):
    return entry_point, None
