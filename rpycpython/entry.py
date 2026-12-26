from rpython.rlib import jit
from rpython.rlib.debug import fatalerror
from rpython.rlib.directentry import entering
from rpython.rlib.entrypoint import entrypoint_lowlevel
from rpython.rlib.hoststubs import Envelope
from rpython.rlib.rstackovf import NotStarted
from rpython.rtyper.lltypesystem import lltype, rffi

from rpycpython.codes import Code, codes, version_of
from rpycpython.described.function_calls import activation_of
from rpycpython.described.name_resolution import changed
from rpycpython.held import Fresh, Ref
from rpycpython.host import functions, here, opcodes, stubs
from rpycpython.interp import interpret
from rpycpython.numbers import known
from rpycpython.options import described

enter = entering(interpret)


numbers = [number for name, number in opcodes]
has_body = ''.join([chr(number in numbers) for number in range(256)])


def is_complete(text):
    for i in range(0, len(text), 2):
        if text[i] != '\x00' and has_body[ord(text[i])] == '\x00':
            return False
    return True


def adopt(address, text, length):
    known.fill()
    code = codes.find(version_of(address))
    if code is None:
        text = rffi.charpsize2str(text, length)
        if not is_complete(text):
            return 0
        code = codes.adopt(Code(address, text))
    return code.index


def drop(version):
    codes.drop(version)


def evaluate(index, frame, tstate, next_instr):
    code = codes.all[index]
    held = activation_of(frame, code)
    held.sync()
    pc = (next_instr - code.start) >> 1
    result = enter(code.way_at(pc), code, tstate, pc, held)
    if result is None:
        return 0
    if isinstance(result, Ref):
        return result.word
    assert isinstance(result, Fresh)
    return result.box(1)


def set_param(text):
    jit.set_user_param(None, rffi.charp2str(text))
    return 0


consumers = here.join('consumers.py').read()
learn_consumers = functions('guest_learn_consumers', [rffi.CCHARP], lltype.Void, raises=False)


def nothing(e):
    pass


def refused(e):
    if not isinstance(e, NotStarted):
        fatalerror('an exception in the middle of a function: %s' % e)


failure = Envelope(report=refused, failed=1)
installs = [
    stubs.callback('adopt', 'long code, str text, long length', 'long')(adopt),
    stubs.callback('drop', 'long version', 'void')(drop),
    stubs.callback('evaluate', 'long code, long frame, long tstate, long next_instr', 'long',
                   calls_host=True)(evaluate, failure),
    stubs.callback('changed', 'long scope, long name', 'void')(changed),
    stubs.callback('set_param', 'str text', 'long')(set_param, Envelope(report=nothing, failed=1))]


@entrypoint_lowlevel('main', [], c_name='guest_start')
def start():
    for install in installs:
        install()
    if 'generators' in described:
        with rffi.scoped_str2charp(consumers) as source:
            learn_consumers(source)


def entry_point(argv):
    return 0
