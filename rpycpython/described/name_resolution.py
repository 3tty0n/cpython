from rpython.rlib import jit
from rpython.rlib.hostanswers import AnswerDomain, Signal
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard_object, take
from rpycpython.codes import name_of
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import functions, internals
from rpycpython.numbers import owned, retain_counted
from rpycpython.raw import fixed, load, load_frame, store

describes = group('name_resolution')
host_binding = functions('guest_binding', [lltype.Signed] * 3, lltype.Signed, raises=False)
CHANGES = 6
CELLS = 1024


class CConfig(object):
    _compilation_info_ = internals('pycore_function.h', 'pycore_interpframe_structs.h')
    CELL = rffi_platform.ConstantInteger('offsetof(PyCellObject, ob_ref) / 8')
    CLOSURE = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_closure) / 8')
    ITEMS = rffi_platform.ConstantInteger('offsetof(PyTupleObject, ob_item) / 8')
    FUNCTION = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, f_funcobj) / 8')


layout = rffi_platform.configure(CConfig)


class Binding(Signal):
    asked = False
    changes = 0

    def change(self):
        if self.asked:
            self.asked = False
            self.changes += 1
            self.fire()


cells = [Binding() for _ in range(CELLS)]


def binding(scope, name):
    return cells[(scope ^ name ^ name >> 10) >> 4 & CELLS - 1]


def signals(globals, builtins, name):
    return binding(globals, name), binding(builtins, name), binding(globals, 0), binding(builtins, 0)


def ask_binding(globals, builtins, name):
    here, there, scope, outer = signals(globals, builtins, name)
    asked = [here, there, scope, outer]
    for cell in asked:
        if cell.changes > CHANGES:
            return 0
    for cell in asked:
        cell.asked = True
    return host_binding(globals, builtins, name)


def changed(scope, name):
    binding(scope, name).change()


bindings = AnswerDomain(retain_counted).table('binding', ask_binding, signals, [2])


@describes('LOAD_GLOBAL')
def load_global(held, code, tstate, pc, oparg):
    globals, builtins = fixed(held.globals), fixed(held.builtins)
    word = bindings.find(globals, builtins, name_of(code, oparg >> 1)) if globals != 0 and builtins != 0 else 0
    if word == 0:
        return DECLINED
    held.push(Ref(owned(word | 1)))
    if oparg & 1:
        held.push(Ref(1))
    return pc + 4


@describes('LOAD_DEREF')
def load_deref(held, code, tstate, pc, oparg):
    word = load(held.local_word(oparg) & ~3, layout['CELL'])
    if word == 0:
        return DECLINED
    held.push(Ref(owned(word | 1)))
    return pc


@describes('STORE_DEREF')
def store_deref(held, code, tstate, pc, oparg):
    cell = held.local_word(oparg) & ~3
    old = load(cell, layout['CELL'])
    store(cell, layout['CELL'], take(held, 1))
    held.pop()
    discard_object(held, code.at(pc), old)
    return pc


@describes('COPY_FREE_VARS')
@jit.unroll_safe
def copy_free_vars(held, code, tstate, pc, oparg):
    closure = load(load_frame(held.frame, layout['FUNCTION']) & ~3, layout['CLOSURE'])
    for i in range(oparg):
        held.set_local(code.locals - oparg + i, Ref(owned(load(closure, layout['ITEMS'] + i) | 1)))
    return pc
