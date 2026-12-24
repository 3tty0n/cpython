import os
import subprocess

import py
from rpython.rlib.hoststubs import HostFunctions, HostStubs
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform
from rpython.tool.udir import udir
from rpython.translator.platform import platform
from rpython.translator.tool.cbuild import ExternalCompilationInfo

here = py.path.local(__file__).dirpath()
source = here.dirpath()
python = os.environ['HOST_PYTHON']
config = subprocess.check_output([python, '-c', 'import sysconfig; print(sysconfig.get_config_h_filename())'])

headers = ExternalCompilationInfo(
    include_dirs=[os.path.dirname(config.strip())] + [str(source.join(path)) for path in [
        'Include', 'Include/internal', 'Include/internal/mimalloc']])


def internals(*includes):
    return headers.merge(ExternalCompilationInfo(pre_include_bits=['#define Py_BUILD_CORE 1'], includes=['Python.h'] + list(includes)))


def read_opcodes():
    program = udir.join('opcodes.c')
    here.join('opcodes.c').copy(program)
    exe = platform.compile([program], headers)
    rows = [line.split() for line in platform.execute(exe).out.splitlines()]
    return [(name, int(number), visible == '1', max(1, name.count('_FAST')) if local == '1' else 0,
             int(popped), int(more)) for name, number, visible, local, popped, more in rows]


opcodes = read_opcodes()
EXTENDED_ARG = dict([(name, number) for name, number, _, _, _, _ in opcodes])['EXTENDED_ARG']

functions = HostFunctions(headers.merge(ExternalCompilationInfo(
    include_dirs=[str(here)],
    separate_module_files=[str(here.join('module.c'))],
    compile_extra=['-DCOUNT_INSTRUCTIONS'] if os.environ.get('COUNT_INSTRUCTIONS') else [],
    link_extra=['-Wl,--unresolved-symbols=ignore-all'])), ('long', lltype.Signed))
stubs = HostStubs(functions, 'guest_')

bodies = [(number, functions('body_' + name, [lltype.Signed] * 4, lltype.Signed, random_effects_on_gcobjs=visible,
                             host_collects=visible, raises=False))
          for name, number, visible, _, _, _ in opcodes if number != EXTENDED_ARG]
unwind = functions('guest_unwind', [lltype.Signed] * 3, lltype.Signed, raises=False)
returned = functions('guest_returned', [lltype.Signed] * 3, lltype.Signed, raises=False)


class CConfig(object):
    _compilation_info_ = internals('pycore_interpframe_structs.h')
    SLOTS = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, localsplus)')
    STACK_POINTER = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, stackpointer)')
    FRAME_OBJECT = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, frame_obj) / 8')
    INSTRUCTION = rffi_platform.ConstantInteger('offsetof(_PyInterpreterFrame, instr_ptr) / 8')


layout = rffi_platform.configure(CConfig)
