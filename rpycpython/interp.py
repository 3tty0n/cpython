from rpython.rlib import jit
from rpython.rlib.unroll import unrolling_iterable

from rpycpython.check import check
from rpycpython.described import control_flow, primitive_operations, variable_access
from rpycpython.groups import DECLINED, numbers, shortcuts
from rpycpython.held import load
from rpycpython.host import EXTENDED_ARG, bodies, layout, opcodes, unwind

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
leaves_frame = table(lambda row: row[0] in ('YIELD_VALUE', 'RETURN_GENERATOR'))
FRAME_OBJECT = layout['FRAME_OBJECT']


class Code(object):
    _immutable_fields_ = ['start', 'text', 'size', 'stack', 'consts', 'constants']

    def __init__(self, start, text, size, stack, consts, constants):
        self.start = start
        self.text = text
        self.size = size
        self.stack = stack
        self.consts = consts
        self.constants = [None] * constants

    def opcode(self, pc):
        return ord(self.text[2 * pc])

    def oparg(self, pc):
        return ord(self.text[2 * pc + 1])


def location(pc, code):
    return '%d %s' % (pc, names[code.opcode(pc)])


driver = jit.JitDriver(greens=['pc', 'code'], reds=['frame', 'tstate', 'held'], virtualizables=['held'], is_recursive=True,
                       get_printable_location=location)


def run_body(op, frame, tstate, next_instr, oparg):
    for number, body in unrolled_bodies:
        if op == number:
            return body(frame, tstate, next_instr, oparg)
    raise ValueError


def run_shortcut(op, held, code, tstate, pc, oparg):
    for number, group, shortcut in unrolled_shortcuts:
        if op == number:
            if group.described:
                return shortcut(held, code, tstate, pc, oparg)
    return DECLINED


def expose(held, frame, op, oparg):
    if ord(named_locals[op]) == 2:
        held.expose_local(oparg >> 4)
        held.expose_local(oparg & 15)
    elif ord(named_locals[op]) == 1:
        held.expose_local(oparg)
    held.expose(held.depth - ord(popped[op]) - oparg * ord(popped_per_oparg[op]))
    if ord(leaves_frame[op]) or ord(runs_code[op]) and held.knows_locals() and load(frame, FRAME_OBJECT) != 0:
        held.complete()


def interpret(code, frame, tstate, pc, held):
    held = jit.hint(held, access_directly=True)
    while True:
        driver.jit_merge_point(pc=pc, code=code, frame=frame, tstate=tstate, held=held)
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
                expose(held, frame, op, oparg)
        else:
            held.leave()
        if target == DECLINED:
            next_instr = jit.promote(run_body(op, frame, tstate, code.start + 2 * pc, oparg))
            check.body(op)
            if next_instr & 1:
                held.complete()
                next_instr = jit.promote(unwind(frame, tstate, next_instr - 1))
            if next_instr == 0:
                return
            target = (next_instr - code.start) >> 1
            if jit.we_are_jitted() or check.shortcuts or target <= start:
                held.sync()
        pc = target
        assert pc >= 0
        if pc <= start:
            driver.can_enter_jit(pc=pc, code=code, frame=frame, tstate=tstate, held=held)
