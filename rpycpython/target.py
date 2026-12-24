import sys

import py
sys.path.insert(0, str(py.path.local(__file__).dirpath().dirpath()))

from rpython.rlib import jit
from rpython.rlib.entrypoint import entrypoint_lowlevel
from rpython.rlib.hoststubs import Envelope
from rpython.rtyper.lltypesystem import rffi

from rpycpython.check import check
from rpycpython.groups import describe
from rpycpython.held import Held
from rpycpython.host import layout, stubs
from rpycpython.interp import Code, interpret
from rpycpython.numbers import known
from rpycpython.running import running


class Codes(object):
    def __init__(self):
        self.all = [None]
        self.free = []


codes = Codes()


def adopt(start, text, length, size, stack, consts, constants):
    code = Code(start, rffi.charpsize2str(text, length), size, stack, consts, constants)
    if codes.free:
        index = codes.free.pop()
        codes.all[index] = code
    else:
        index = len(codes.all)
        codes.all.append(code)
    return index


def drop(index):
    codes.all[index] = None
    codes.free.append(index)


def evaluate(index, frame, tstate, next_instr):
    code = codes.all[index]
    known.fill()
    held = Held(frame + layout['SLOTS'], code.size, code.stack, frame + layout['STACK_POINTER'], running.held)
    held.sync()
    running.held = held
    try:
        interpret(code, frame, tstate, (next_instr - code.start) >> 1, held)
    except Exception:
        held.complete()
        raise
    finally:
        running.held = held.outer
    return 0


def complete():
    held = running.held
    while held is not None:
        held.complete()
        held = held.outer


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
    stubs.callback('adopt', 'long start, str text, long length, long size, long stack, long consts, long constants', 'long')(adopt),
    stubs.callback('drop', 'long code', 'void')(drop),
    stubs.callback('evaluate', 'long code, long frame, long tstate, long next_instr', 'long',
                   calls_host=True)(evaluate, failure),
    stubs.callback('complete', '', 'void')(complete),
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
