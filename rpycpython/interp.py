from rpython.rlib import jit
from rpython.rlib.directentry import inlined_or, starts_from_words
from rpython.rlib.unroll import unrolling_iterable
from rpython.tool.ansi_print import AnsiLogger

from rpycpython.check import check, report
from rpycpython.described import (argument_binding, builtin_functions, c_functions, control_flow, data_structures, function_calls, implicit_calls,
                                  iteration_protocol, member_lookup, name_resolution, primitive_operations, variable_access, generators, c_slots)
from rpycpython.described.builtin_functions import kind_of
from rpycpython.groups import DECLINED, LEFT, RETURNED, numbers, shortcuts
from rpycpython.held import Fresh, HOLDS_VALUES, Ref
from rpycpython.host import EXTENDED_ARG, bodies, opcodes, returned, unwind
from rpycpython.numbers import layout as objects
from rpycpython.options import options
from rpycpython.raw import fixed, load_fixed

unrolled_bodies = unrolling_iterable(bodies)
unrolled_shortcuts = unrolling_iterable(shortcuts)
unrolled_subjects = unrolling_iterable([(numbers[name], place) for name, place in [
    ('BINARY_OP', 2), ('STORE_SUBSCR', 2), ('COMPARE_OP', 2), ('FOR_ITER', 2), ('CONTAINS_OP', 1), ('GET_ITER', 1)]])
CHECK = options.check
missing = [name for name, number in opcodes if number != EXTENDED_ARG and number not in [served for served, _, _ in shortcuts]]
AnsiLogger('guest')('without a description: ' + ' '.join(missing))
names = dict([(number, name) for name, number in opcodes])
LEAVES_BETWEEN_TURNS = numbers['JUMP_BACKWARD_NO_INTERRUPT']


def location(pc, code):
    return '%d %s' % (pc, names[code.opcode(pc)])


def should_unroll_one_iteration(pc, code):
    return code.resumable


driver = jit.JitDriver(greens=['pc', 'code'], reds=['tstate', 'held'], virtualizables=['held'] if HOLDS_VALUES else [], is_recursive=True,
                       get_printable_location=location, should_unroll_one_iteration=should_unroll_one_iteration)


def run_body(op, frame, tstate, next_instr, oparg):
    for number, body in unrolled_bodies:
        if op == number:
            return body(frame, tstate, next_instr, oparg)
    raise ValueError


def kind_at(held, n):
    value = held.peek(n)
    if isinstance(value, Ref) and value.content is None:
        return fixed(load_fixed(value.word & ~3, objects['TYPE']))
    return kind_of(value)


def kind_of_subject(op, held, oparg):
    if op == numbers['CALL']:
        return kind_at(held, oparg + 2)
    for number, place in unrolled_subjects:
        if op == number:
            return kind_at(held, place)
    return 0


def run_shortcut(op, held, code, tstate, pc, oparg):
    kind = kind_of_subject(op, held, oparg)
    for number, shortcut, serves in unrolled_shortcuts:
        if op == number:
            skipped = kind != 0 and not serves(kind)
            if skipped and not CHECK:
                continue
            target = shortcut(held, code, tstate, pc, oparg)
            if target != DECLINED:
                if skipped:
                    report(op, 1)
                return target
    return DECLINED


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
        if jit.we_are_jitted() or CHECK:
            if CHECK:
                check.before(held)
            target = run_shortcut(op, held, code, tstate, pc + 1, oparg)
            if target == DECLINED:
                if CHECK:
                    check.declined(held, op)
                held.complete()
        else:
            held.complete()
            generators.prepare(op, frame, oparg)
        if target == LEFT:
            return held.peek(1)
        if target < 0:
            if target <= RETURNED:
                held.forget_words(0)
                next_instr = jit.promote(returned(frame, tstate, code.start + 2 * (RETURNED - target)))
            else:
                next_instr = jit.promote(run_body(op, frame, tstate, code.start + 2 * pc, oparg))
            if next_instr & 1:
                next_instr = jit.promote(unwind(frame, tstate, next_instr))
            if next_instr == 0 or next_instr & 1:
                return None
            target = (next_instr - code.start) >> 1
            if jit.we_are_jitted() or CHECK or target <= start:
                held.sync()
        pc = target
        assert pc >= 0
        if pc <= start and op != LEAVES_BETWEEN_TURNS:
            if jit.we_are_jitted():
                held.forget_words(code.locals)
            driver.can_enter_jit(pc=pc, code=code, tstate=tstate, held=held)


def run(pc, code, frame, tstate):
    held = function_calls.activation_of(frame, code)
    held.sync()
    result = interpret(code, tstate, pc, held)
    if result is None:
        return 0
    if isinstance(result, Ref):
        return result.word
    assert isinstance(result, Fresh)
    return result.box(1)


def call_with_words(code, tstate, pc, held):
    held.complete()
    result = run(pc, code, held.frame, tstate)
    return Ref(result) if result != 0 else None


run = starts_from_words(run, greens=2, starts=driver if options.one_trace else None)
enter_callee = inlined_or(interpret, driver, call_with_words) if options.one_trace else interpret
