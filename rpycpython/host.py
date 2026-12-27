import os
import subprocess

import py
from rpython.rlib.hoststubs import Control, HostFunctions, HostStubs
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform
from rpython.tool.udir import udir
from rpython.translator.platform import platform
from rpython.translator.tool.cbuild import ExternalCompilationInfo

from rpycpython.options import described, options
from rpycpython.raw import FRAME, STATE, THREAD, load

here = py.path.local(__file__).dirpath()
source = here.dirpath()
config, flags = subprocess.check_output([options.host, '-c', '''
import sysconfig
print(sysconfig.get_config_h_filename())
print(sysconfig.get_config_var('PY_CORE_CFLAGS'))
''']).splitlines()

headers = ExternalCompilationInfo(
    compile_extra=[flag for flag in flags.split() if flag.startswith('-D_Py_')],
    include_dirs=[os.path.dirname(config)] + [str(source.join(path)) for path in [
        'Include', 'Include/internal', 'Include/internal/mimalloc']])


def internals(*includes):
    return headers.merge(ExternalCompilationInfo(pre_include_bits=['#define Py_BUILD_CORE 1'], includes=['Python.h'] + list(includes)))


def read_opcodes():
    program = udir.join('opcodes.c')
    here.join('opcodes.c').copy(program)
    exe = platform.compile([program], headers)
    return [(name, int(number)) for name, number in [line.split() for line in platform.execute(exe).out.splitlines()]]


opcodes = read_opcodes()
MOST_C_STACK = 1 << 20
EXTENDED_ARG = dict(opcodes)['EXTENDED_ARG']

functions = HostFunctions(headers.merge(ExternalCompilationInfo(
    include_dirs=[str(here)],
    separate_module_files=[str(here.join('module.c'))],
    compile_extra=['-DSPECIALISED_BODIES=%d' % (options.host_bodies == 'specialised'),
                   '-DHOST_GENERATORS=%d' % ('generators' not in described),
                   '-DMOVED_ARGUMENTS=%d' % options.moved_arguments,
                   '-DIN_EVERY_THREAD=%d' % options.threads] + (
        ['-DCOUNT_INSTRUCTIONS', '-fsanitize=thread', '--param=tsan-instrument-func-entry-exit=0'] if options.count else []),
    link_extra=['-Wl,--unresolved-symbols=ignore-all'])), ('long', lltype.Signed),
    memory=(FRAME, STATE) + THREAD if options.known_callbacks else None)


def bounds_of_c_stack(tstate):
    end = load(tstate, layout['C_STACK_TOP'])
    return end, min(MOST_C_STACK, end - load(tstate, layout['C_STACK_LIMIT']))


stubs = HostStubs(functions, 'guest_', control=Control('tstate', bounds_of_c_stack) if options.threads else None)

bodies = [(number, functions('body_' + name, [lltype.Signed] * 4, lltype.Signed, raises=False))
          for name, number in opcodes if number != EXTENDED_ARG]
unwind = functions('guest_unwind', [lltype.Signed] * 3, lltype.Signed, raises=False)
returned = functions('guest_returned', [lltype.Signed] * 3, lltype.Signed, raises=False)


class CConfig(object):
    _compilation_info_ = internals('pycore_interpframe_structs.h', 'pycore_tstate.h')
    SLOTS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, localsplus) / 8')
    STACK_POINTER = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, stackpointer) / 8')
    FRAME_OBJECT = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, frame_obj) / 8')
    C_STACK_TOP = rffi_platform.ConstantInteger('offsetof(_PyThreadStateImpl, c_stack_top) / 8')
    C_STACK_LIMIT = rffi_platform.ConstantInteger('offsetof(_PyThreadStateImpl, c_stack_soft_limit) / 8')
    INSTRUCTION = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, instr_ptr) / 8')


layout = rffi_platform.configure(CConfig)
