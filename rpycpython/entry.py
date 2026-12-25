from rpython.rlib import jit
from rpython.rlib.directentry import enter, starts_from_words
from rpython.rlib.entrypoint import entrypoint_lowlevel
from rpython.rlib.hoststubs import Envelope
from rpython.rtyper.lltypesystem import rffi

from rpycpython.codes import Code, codes, version_of
from rpycpython.described.function_calls import activation_of
from rpycpython.described.name_resolution import changed
from rpycpython.held import Fresh, Ref
from rpycpython.host import stubs
from rpycpython.interp import interpret
from rpycpython.numbers import known


def adopt(address, text, length):
    known.fill()
    code = codes.find(version_of(address))
    if code is None:
        code = codes.adopt(Code(address, rffi.charpsize2str(text, length)))
    return code.index


def drop(version):
    codes.drop(version)


def run(pc, code, frame, tstate):
    held = activation_of(frame, code)
    held.sync()
    result = interpret(code, tstate, pc, held)
    if result is None:
        return 0
    if isinstance(result, Ref):
        return result.word
    assert isinstance(result, Fresh)
    return result.box(1)


run = starts_from_words(run, greens=2)


def evaluate(index, frame, tstate, next_instr):
    code = codes.all[index]
    pc = (next_instr - code.start) >> 1
    return enter(code.way_at(pc), run, pc, code, frame, tstate)


def set_param(text):
    jit.set_user_param(None, rffi.charp2str(text))
    return 0


def nothing(e):
    pass


failure = Envelope(report=nothing, failed=1)
installs = [
    stubs.callback('adopt', 'long code, str text, long length', 'long')(adopt),
    stubs.callback('drop', 'long version', 'void')(drop),
    stubs.callback('evaluate', 'long code, long frame, long tstate, long next_instr', 'long',
                   calls_host=True)(evaluate, failure),
    stubs.callback('changed', 'long scope, long name', 'void')(changed),
    stubs.callback('set_param', 'str text', 'long')(set_param, failure)]


@entrypoint_lowlevel('main', [], c_name='guest_start')
def start():
    for install in installs:
        install()


def entry_point(argv):
    return 0
