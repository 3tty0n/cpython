from rpython.rlib import jit
from rpython.rlib.directentry import new_entry
from rpython.rlib.objectmodel import always_inline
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
    LOCALS = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_nlocalsplus) / 4')
    STACK = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_stacksize) / 4')
    FRAME = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_framesize) / 4')
    OPTIMIZED = rffi_platform.ConstantInteger('CO_OPTIMIZED')
    RESUMABLE = rffi_platform.ConstantInteger('CO_GENERATOR | CO_COROUTINE | CO_ASYNC_GENERATOR')
    PACKED = rffi_platform.ConstantInteger('CO_VARARGS | CO_VARKEYWORDS')
    UNSEEN = rffi_platform.ConstantInteger('CO_NO_MONITORING_EVENTS')
    VERSION = rffi_platform.ConstantInteger('offsetof(PyCodeObject, co_version) / 4')
    TUPLE_SIZE = rffi_platform.ConstantInteger('offsetof(PyVarObject, ob_size) / 8')


layout = rffi_platform.configure(CConfig)
RESUMES = 'generators' in described


class Entry(object):
    _immutable_fields_ = ['pc', 'next', 'way']

    def __init__(self, pc, next):
        self.pc = pc
        self.next = next
        self.way = new_entry()


def version_of(address):
    return load_int(address, layout['VERSION'])


class Code(object):
    _immutable_fields_ = ['address', 'version', 'text', 'start', 'consts', 'names', 'locals', 'size', 'frame_size', 'plain', 'resumable',
                          'unseen', 'arguments', 'named', 'constants']

    def __init__(self, address, text):
        self.address = address
        self.version = version_of(address)
        self.index = 0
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
        self.unseen = flags & layout['UNSEEN'] != 0
        exact = (self.plain or RESUMES and self.resumable) and flags & layout['PACKED'] == 0
        self.arguments = load_int(address, layout['ARGUMENTS']) if exact else -1
        self.named = load_int(address, layout['KEYWORDS'])
        self.constants = [None] * load(self.consts, layout['TUPLE_SIZE'])
        self.entries = None

    @always_inline
    def way_at(self, pc):
        entry = self.entries
        if entry is not None and entry.pc == pc:
            return entry.way
        return self.find_way(pc)

    def find_way(self, pc):
        entry = self.entries
        while entry is not None:
            if entry.pc == pc:
                return entry.way
            entry = entry.next
        self.entries = Entry(pc, self.entries)
        return self.entries.way

    def at(self, pc):
        return self.start + 2 * (pc - 1)

    def opcode(self, pc):
        return ord(self.text[2 * pc])

    def oparg(self, pc):
        return ord(self.text[2 * pc + 1])


@jit.elidable
def name_of(code, i):
    return constant(code.names, i) & ~3


class Codes(object):
    def __init__(self):
        self.all = [None]
        self.free = []
        self.by_version = {}

    def adopt(self, code):
        self.by_version[code.version] = code
        if self.free:
            code.index = self.free.pop()
            self.all[code.index] = code
        else:
            code.index = len(self.all)
            self.all.append(code)
        return code

    def drop(self, version):
        code = self.by_version.get(version, None)
        if code is not None:
            del self.by_version[version]
            self.all[code.index] = None
            self.free.append(code.index)

    @jit.elidable
    def find(self, version):
        return self.by_version.get(version, None)


codes = Codes()
