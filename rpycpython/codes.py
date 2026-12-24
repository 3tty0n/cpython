from rpython.rlib.hostanswers import AnswerDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.host import functions, internals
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
    TUPLE_SIZE = rffi_platform.ConstantInteger('offsetof(PyVarObject, ob_size) / 8')


layout = rffi_platform.configure(CConfig)


class Code(object):
    _immutable_fields_ = ['address', 'text', 'start', 'consts', 'names', 'locals', 'size', 'frame_size', 'plain', 'arguments',
                          'constants']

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
        exact = self.plain and flags & layout['PACKED'] == 0 and load_int(address, layout['KEYWORDS']) == 0
        self.arguments = load_int(address, layout['ARGUMENTS']) if exact else -1
        self.constants = [None] * load(self.consts, layout['TUPLE_SIZE'])

    def at(self, pc):
        return self.start + 2 * (pc - 1)

    def opcode(self, pc):
        return ord(self.text[2 * pc])

    def oparg(self, pc):
        return ord(self.text[2 * pc + 1])


class Codes(object):
    def __init__(self):
        self.all = [None]
        self.free = []

    def adopt(self, code):
        if self.free:
            index = self.free.pop()
            self.all[index] = code
        else:
            index = len(self.all)
            self.all.append(code)
        return index

    def drop(self, index):
        self.all[index] = None
        self.free.append(index)


codes = Codes()
code_by_version = functions('guest_code_by_version', [lltype.Signed], lltype.Signed, raises=False)
retain_name = functions('guest_retain_counted', [lltype.Signed], lltype.Void, random_effects_on_gcobjs=False, host_collects=False)


def ask_code(version):
    return codes.all[code_by_version(version)]


answers = AnswerDomain(retain_name)
by_version = answers.table('code', ask_code, lambda version: (), [])
