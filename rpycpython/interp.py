from rpython.rlib import jit
from rpython.rlib.unroll import unrolling_iterable

from rpycpython.border import reach_host
from rpycpython.check import check
from rpycpython.described import (control_flow, data_structures, function_calls, iteration_protocol, member_lookup, name_resolution,
                                  primitive_operations, variable_access)
from rpycpython.groups import DECLINED, LEFT, RETURNED, shortcuts
from rpycpython.host import EXTENDED_ARG, bodies, opcodes, returned, unwind

unrolled_bodies = unrolling_iterable(bodies)
unrolled_shortcuts = unrolling_iterable(shortcuts)
names = dict([(row[1], row[0]) for row in opcodes])


def table(column):
    by_number = dict([(row[1], int(column(row))) for row in opcodes])
    return ''.join([chr(by_number.get(i, 0)) for i in range(256)])


runs_code = table(lambda row: row[2])
named_locals = table(lambda row: row[3])
popped = table(lambda row: row[4])
popped_per_oparg = table(lambda row: row[5])
keeps_frame = table(lambda row: row[0] in ('YIELD_VALUE', 'RETURN_GENERATOR'))
ends_frame = table(lambda row: row[0] == 'RETURN_VALUE')


def location(pc, code):
    return '%d %s' % (pc, names[code.opcode(pc)])


driver = jit.JitDriver(greens=['pc', 'code'], reds=['tstate', 'held'], virtualizables=['held'], is_recursive=True,
                       get_printable_location=location)


def run_body(op, frame, tstate, next_instr, oparg):
    for number, body in unrolled_bodies:
        if op == number:
            return body(frame, tstate, next_instr, oparg)
    raise ValueError


def run_shortcut(op, held, code, tstate, pc, oparg):
    for number, group, shortcut in unrolled_shortcuts:
        if op == number and group.described:
            target = shortcut(held, code, tstate, pc, oparg)
            if target != DECLINED:
                return target
    return DECLINED


def expose(held, op, oparg):
    if ord(named_locals[op]) == 2:
        held.expose_local(oparg >> 4)
        held.expose_local(oparg & 15)
    elif ord(named_locals[op]) == 1:
        held.expose_local(oparg)
    reach_host(held, held.depth - ord(popped[op]) - oparg * ord(popped_per_oparg[op]), ord(runs_code[op]) != 0)
    if ord(keeps_frame[op]):
        held.complete()
    elif ord(ends_frame[op]):
        held.abandon()


def interpret(code, tstate, pc, held):
    held = jit.hint(held, access_directly=True)
    while True:
        driver.jit_merge_point(pc=pc, code=code, tstate=tstate, held=held)
        frame = held.frame
        start = pc
        op = code.opcode(pc)
        oparg = code.oparg(pc)
        while op == EXTENDED_ARG:
            pc += 1
            op = code.opcode(pc)
            oparg = oparg << 8 | code.oparg(pc)
        target = DECLINED
        if jit.we_are_jitted() or check.shortcuts:
            if check.shortcuts:
                check.before()
            target = run_shortcut(op, held, code, tstate, pc + 1, oparg)
            if target == DECLINED:
                if check.shortcuts:
                    check.declined(op)
                expose(held, op, oparg)
        else:
            held.leave()
        if target == LEFT:
            return held.peek(1)
        if target < 0:
            if target == RETURNED:
                next_instr = jit.promote(returned(frame, tstate, code.start + 2 * (pc + 4)))
            else:
                next_instr = jit.promote(run_body(op, frame, tstate, code.start + 2 * pc, oparg))
                check.body(op)
            if next_instr & 1:
                held.complete()
                next_instr = jit.promote(unwind(frame, tstate, next_instr - 1))
            if next_instr == 0 or next_instr & 1:
                return None
            target = (next_instr - code.start) >> 1
            if jit.we_are_jitted() or check.shortcuts or target <= start:
                held.sync()
        pc = target
        assert pc >= 0
        if pc <= start:
            driver.can_enter_jit(pc=pc, code=code, tstate=tstate, held=held)
