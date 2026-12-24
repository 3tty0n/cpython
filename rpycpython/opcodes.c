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
            printf("%s %d %d\n", _PyOpcode_OpName[op], op, (_PyOpcode_opcode_metadata[op].flags & visible) != 0);
        }
    }
    return 0;
}
