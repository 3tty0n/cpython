from rpython.rlib.rarithmetic import ovfcheck

from rpycpython.described.control_flow import truth
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.numbers import Float, Int, drop, number

describes = group('primitive_operations')
ADD, AND, FLOOR_DIVIDE, LSHIFT, _, MULTIPLY, REMAINDER, OR, _, RSHIFT, SUBTRACT, TRUE_DIVIDE, XOR, INPLACE = range(14)
SUBSCRIPT = 26
LESS, LESS_EQUAL, EQUAL, NOT_EQUAL, GREATER = range(5)
EXACT = 1 << 53


def on_ints(kind, a, b):
    try:
        if kind == ADD:
            return Int(ovfcheck(a + b))
        elif kind == SUBTRACT:
            return Int(ovfcheck(a - b))
        elif kind == MULTIPLY:
            return Int(ovfcheck(a * b))
        elif kind == AND:
            return Int(a & b)
        elif kind == OR:
            return Int(a | b)
        elif kind == XOR:
            return Int(a ^ b)
        elif kind == RSHIFT and 0 <= b < 63:
            return Int(a >> b)
        elif kind == LSHIFT and 0 <= b < 63:
            return Int(ovfcheck(a << b))
        elif kind == FLOOR_DIVIDE and b > 0:
            return Int(a // b)
        elif kind == REMAINDER and b > 0:
            return Int(a % b)
        elif kind == TRUE_DIVIDE and b != 0 and -EXACT <= a <= EXACT and -EXACT <= b <= EXACT:
            return Float(float(a) / float(b))
    except OverflowError:
        pass
    return None


def on_floats(kind, a, b):
    if kind == ADD:
        return Float(a + b)
    elif kind == SUBTRACT:
        return Float(a - b)
    elif kind == MULTIPLY:
        return Float(a * b)
    elif kind == TRUE_DIVIDE and b != 0.0:
        return Float(a / b)
    return None


def compared(kind, a, b):
    if kind == LESS:
        return a < b
    elif kind == LESS_EQUAL:
        return a <= b
    elif kind == EQUAL:
        return a == b
    elif kind == NOT_EQUAL:
        return a != b
    elif kind == GREATER:
        return a > b
    return a >= b
compared._annspecialcase_ = 'specialize:argtype(1)'


def as_float(value):
    if isinstance(value, Float):
        return value.value
    assert isinstance(value, Int)
    return float(value.value)


def fits_float(value):
    return isinstance(value, Float) or isinstance(value, Int) and -EXACT <= value.value <= EXACT


def finish(held, result):
    right, left = held.pop(), held.pop()
    held.push(result)
    if isinstance(left, Ref):
        drop(left.word)
    if isinstance(right, Ref):
        drop(right.word)


@describes('BINARY_OP', of=['int_type', 'float_type'])
def binary_op(held, code, tstate, pc, oparg):
    if oparg == SUBSCRIPT:
        return DECLINED
    a, b = number(held, held.peek(2)), number(held, held.peek(1))
    kind = oparg % INPLACE
    if isinstance(a, Int) and isinstance(b, Int):
        result = on_ints(kind, a.value, b.value)
    elif fits_float(a) and fits_float(b):
        result = on_floats(kind, as_float(a), as_float(b))
    else:
        return DECLINED
    if result is None:
        return DECLINED
    finish(held, result)
    return pc + 5


@describes('UNARY_NEGATIVE')
def unary_negative(held, code, tstate, pc, oparg):
    value = held.peek(1)
    content = number(held, value)
    if isinstance(content, Int):
        result = on_ints(SUBTRACT, 0, content.value)
    elif isinstance(content, Float):
        result = Float(-content.value)
    else:
        return DECLINED
    if result is None:
        return DECLINED
    held.pop()
    held.push(result)
    if isinstance(value, Ref):
        drop(value.word)
    return pc


@describes('COMPARE_OP', of=['int_type', 'float_type'])
def compare_op(held, code, tstate, pc, oparg):
    a, b = number(held, held.peek(2)), number(held, held.peek(1))
    if isinstance(a, Int) and isinstance(b, Int):
        result = compared(oparg >> 5, a.value, b.value)
    elif fits_float(a) and fits_float(b):
        result = compared(oparg >> 5, as_float(a), as_float(b))
    else:
        return DECLINED
    finish(held, truth(result))
    return pc + 1
