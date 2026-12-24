#define Py_BUILD_CORE 1
#define NEED_OPCODE_METADATA
#include "Python.h"
#include "pycore_opcode_metadata.h"
#include <stdio.h>

int
main(void)
{
    int visible = HAS_ESCAPES_FLAG | HAS_ERROR_FLAG | HAS_ERROR_NO_POP_FLAG;
    for (int op = 1; op < MIN_INSTRUMENTED_OPCODE; op++) {
        if (_PyOpcode_opcode_metadata[op].valid_entry && _PyOpcode_Deopt[op] == op && op != RESERVED) {
            int flags = _PyOpcode_opcode_metadata[op].flags;
            printf("%s %d %d %d %d %d\n", _PyOpcode_OpName[op], op, (flags & visible) != 0, (flags & (HAS_LOCAL_FLAG | HAS_FREE_FLAG)) != 0,
                   _PyOpcode_num_popped(op, 0), _PyOpcode_num_popped(op, 1) - _PyOpcode_num_popped(op, 0));
        }
    }
    return 0;
}
