from rpython.rlib import jit
from rpython.rlib.unroll import unrolling_iterable

from rpycpython.host import bodies, opcodes, EXTENDED_ARG

unrolled_bodies = unrolling_iterable(bodies)
names = dict([(number, name) for name, number, _ in opcodes])


class Code(object):
    _immutable_fields_ = ['start', 'text']

    def __init__(self, start, text):
        self.start = start
        self.text = text


def location(pc, code):
    return '%d %s' % (pc, names[ord(code.text[2 * pc])])


driver = jit.JitDriver(greens=['pc', 'code'], reds=['frame', 'tstate'], is_recursive=True,
                       get_printable_location=location)


def run_body(op, frame, tstate, next_instr, oparg):
    for number, body in unrolled_bodies:
        if op == number:
            return body(frame, tstate, next_instr, oparg)
    raise ValueError


def interpret(code, frame, tstate, pc):
    while True:
        driver.jit_merge_point(pc=pc, code=code, frame=frame, tstate=tstate)
        start = pc
        op = ord(code.text[2 * pc])
        oparg = ord(code.text[2 * pc + 1])
        while op == EXTENDED_ARG:
            pc += 1
            op = ord(code.text[2 * pc])
            oparg = oparg << 8 | ord(code.text[2 * pc + 1])
        next_instr = jit.promote(run_body(op, frame, tstate, code.start + 2 * pc, oparg))
        if next_instr == 0:
            return
        pc = (next_instr - code.start) >> 1
        assert pc >= 0
        if pc <= start:
            driver.can_enter_jit(pc=pc, code=code, frame=frame, tstate=tstate)
