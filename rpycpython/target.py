import sys

import py
sys.path.insert(0, str(py.path.local(__file__).dirpath().dirpath()))

from rpython.rlib import jit
from rpython.rlib.entrypoint import entrypoint_lowlevel
from rpython.rlib.hoststubs import Envelope
from rpython.rtyper.lltypesystem import rffi

from rpycpython.host import stubs
from rpycpython.interp import Code, interpret


class Codes(object):
    """The running code objects.  Their index is what the host keeps; 0 is none."""

    def __init__(self):
        self.all = [None]
        self.free = []


codes = Codes()


def adopt(start, text, size):
    code = Code(start, rffi.charpsize2str(text, size))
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
    interpret(code, frame, tstate, (next_instr - code.start) >> 1)
    return 0


def set_param(text):
    jit.set_user_param(None, rffi.charp2str(text))
    return 0


def nothing(e):
    pass


failure = Envelope(report=nothing, failed=1)
installs = [
    stubs.callback('adopt', 'long start, str text, long size', 'long')(adopt),
    stubs.callback('drop', 'long code', 'void')(drop),
    stubs.callback('evaluate', 'long code, long frame, long tstate, long next_instr', 'long',
                   calls_host=True)(evaluate, failure),
    stubs.callback('set_param', 'str text', 'long')(set_param, failure)]


@entrypoint_lowlevel('main', [], c_name='guest_start')
def start():
    for install in installs:
        install()


def entry_point(argv):
    return 0


def target(driver, args):
    return entry_point, None
