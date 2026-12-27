from rpython.rlib import jit
from rpython.rlib.hostlookups import HostObject, object_table
from rpython.rtyper.tool import rffi_platform

from rpycpython.host import internals
from rpycpython.numbers import constant
from rpycpython.options import described
from rpycpython.raw import load, load_int


class CConfig(object):
    _compilation_info_ = internals('pycore_code.h')
    START = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_code_adaptive)')
    CONSTS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_consts) / 8')
    NAMES = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_names) / 8')
    FLAGS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_flags) / 4')
    ARGUMENTS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_argcount) / 4')
    KEYWORDS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_kwonlyargcount) / 4')
    VARIABLES = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_localsplusnames) / 8')
    LOCALS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_nlocalsplus) / 4')
    STACK = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_stacksize) / 4')
    FRAME = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_framesize) / 4')
    OPTIMIZED = rffi_platform.ConstantInteger('CO_OPTIMIZED')
    RESUMABLE = rffi_platform.ConstantInteger('CO_GENERATOR | CO_COROUTINE | CO_ASYNC_GENERATOR')
    VARARGS = rffi_platform.ConstantInteger('CO_VARARGS')
    VARKEYWORDS = rffi_platform.ConstantInteger('CO_VARKEYWORDS')
    UNSEEN = rffi_platform.ConstantInteger('CO_NO_MONITORING_EVENTS')
    VERSION = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_version) / 4')
    TUPLE_SIZE = rffi_platform.ConstantInteger('offsetof(PyVarObject, ob_size) / 8')


layout = rffi_platform.configure(CConfig)
RESUMES = 'generators' in described


def version_of(address):
    return load_int(address, layout['VERSION'])


class Code(HostObject):
    _immutable_fields_ = ['address', 'text', 'start', 'consts', 'names', 'locals', 'size', 'frame_size', 'plain', 'resumable', 'inlinable',
                          'unseen', 'arguments', 'constants', 'variables', 'positional', 'keyword_only', 'varargs', 'varkeywords']

    def __init__(self, address, text):
        self.address = address
        self.text = text
        self.start = address + layout['START']
        self.consts = load(address, layout['CONSTS'])
        self.names = load(address, layout['NAMES'])
        self.locals = load_int(address, layout['LOCALS'])
        self.size = self.locals + load_int(address, layout['STACK'])
        self.frame_size = 8 * load_int(address, layout['FRAME'])
        flags = load_int(address, layout['FLAGS'])
        self.plain = flags & (layout['OPTIMIZED'] | layout['RESUMABLE']) == layout['OPTIMIZED']
        self.resumable = flags & layout['RESUMABLE'] != 0
        self.inlinable = self.plain or RESUMES and self.resumable
        self.unseen = flags & layout['UNSEEN'] != 0
        self.variables = load(address, layout['VARIABLES'])
        self.positional = load_int(address, layout['ARGUMENTS'])
        self.keyword_only = load_int(address, layout['KEYWORDS'])
        self.varargs = flags & layout['VARARGS'] != 0
        self.varkeywords = flags & layout['VARKEYWORDS'] != 0
        exact = self.inlinable and not self.varargs and not self.varkeywords and self.keyword_only == 0
        self.arguments = self.positional if exact else -1
        self.constants = [None] * load(self.consts, layout['TUPLE_SIZE'])

    def at(self, pc):
        return self.start + 2 * (pc - 1)

    def opcode(self, pc):
        return ord(self.text[2 * pc])

    def oparg(self, pc):
        return ord(self.text[2 * pc + 1])


@jit.elidable
def name_of(code, i):
    return constant(code.names, i) & ~3


codes = object_table(lambda version: None)
