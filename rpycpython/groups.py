from rpython.rlib import jit
from rpython.rlib.unroll import unrolling_iterable

from rpycpython.host import opcodes
from rpycpython.numbers import known
from rpycpython.options import described

numbers = dict(opcodes)
DECLINED, LEFT, RETURNED = -1, -2, -3
shortcuts = []


def returned_to(pc):
    return RETURNED - pc


def one_of(types):
    each_type = unrolling_iterable(types)

    @jit.elidable
    def serves(kind):
        for name in each_type:
            if kind == getattr(known, name):
                return True
        return False
    return serves


def any_type(kind):
    return True


def group(name):
    def describes(*instructions, **limits):
        serves = one_of(limits['of']) if limits else any_type

        def register(shortcut):
            if name in described:
                shortcuts.extend([(numbers[instruction], shortcut, serves) for instruction in instructions])
            return shortcut
        return register
    return describes
