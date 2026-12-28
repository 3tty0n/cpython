import array
import collections
import sys
import unittest

import rpycpython
from test_c_functions import LOG, Dying, Items, Looking, Number, Real, Text, many

COLD, HOT = 3, 6000


class Bytes(bytes):
    pass


class Pair(tuple):
    def __getitem__(self, key):
        LOG.append('getitem')
        return 'mine'


class Reflected(int):
    def __radd__(self, other):
        LOG.append('radd')
        return 'reflected'

    def __rmul__(self, other):
        return 'times'


BIG = 1 << 70
D, I, B = (lambda: array.array('d', [0.5, 1.5, 2.5])), (lambda: array.array('i', [1, 2, 3])), (lambda: array.array('b', [1, 2, 3]))


def store(make, key, value):
    held = make()
    held[key] = value
    return list(held)


def loop(items):
    out = []
    for i in items:
        out.append(i)
    return out


def twice(items):
    it = iter(items)
    out = []
    for i in it:
        out.append(i)
        for i in it:
            out.append((i,))
            break
    return out, list(it)


def growing(items):
    out = []
    for i in iter(items):
        out.append(i)
        if len(out) < 9:
            items.append(i)
    return out


def shrinking(make):
    items, out = make(), []
    for i in reversed(items):
        out.append(i)
        items.pop()
        items[:1] = []
    return out


def changing(items):
    items, out = set(items), []
    for i in items:
        out.append(i)
        items.discard(i)
        items.add(i + 100)
        if len(out) > 5:
            break
    return len(out)


def resized(items):
    items, seen = set(items), 0
    try:
        for i in items:
            seen += 1
            items.add(-1 - i)
    except RuntimeError as error:
        return seen, str(error)
    return seen


def in_place(a, b):
    x = y = a
    x += b
    y = y + b
    a = a + b
    return x, y, a


CALLS = {
    'subscript': (lambda a, b, c: a[b], [(D(), 1, 0), (D(), -1, 0), (D(), 3, 0), (D(), -4, 0), (I(), 2, 0), (D(), True, 0), (D(), BIG, 0), (D(), Number(1), 0), (D(), 1.0, 0),
                                         (D(), slice(0, 2), 0), (b'abc', 1, 0), (b'abc', -1, 0), (b'abc', 3, 0), (b'abc', 'x', 0), (Bytes(b'abc'), 1, 0),
                                         ('abc', -1, 0), ('\u20ac', 0, 0), ([1, 2, 3], slice(1, 2), 0), (range(5), 2, 0), (Pair((1, 2)), 1, 0)]),
    'slice': (lambda a, b, c: a[b:c], [(x, i, j) for x in ('hello', '\u20ac\u20ac', b'hello', [1, 2.5, 'x'], (1, 2.5, 'x'), D(), Pair((1, 2)), Text('hello'))
                                       for i, j in ((1, 2), (None, 2), (1, None), (None, None), (-2, 9), (3, 1), (BIG, -BIG), (Number(1), 2), (True, 2), ('x', 1))]),
    'store': (store, [(D, 1, 9.5), (D, -1, 7), (D, 5, 1.0), (D, 'x', 1.0), (D, 0, 'x'), (D, 0, BIG), (D, 0, Real(2.0)), (D, 0, Number(3)), (I, 0, 1.5), (I, 0, 1 << 40), (I, 1, 7),
                      (B, 1, 300), (B, 1, -3), (D, BIG, 1.0), (D, 0, None)]),
    'sums': (lambda a, b, c: [a + b, a - b, b - a, a & b, a | b, a ^ b, ~a, -a, -b, a >> c, a << c],
             [(BIG, 3, 5), (3, BIG, 70), (BIG, -BIG, 65), (BIG, BIG, 0), (1 << 62, 1 << 62, 1), (-(1 << 62), -(1 << 63), 1), (BIG, 1, -1), (BIG, 1, BIG), (True, BIG, 1),
              (Number(BIG), 3, 2), (BIG, 2.5, 1), (BIG, Reflected(3), 1), (BIG, 'x', 1)]),
    'joined': (lambda a, b, c: [a + b, b + a], [('ab', 'cd', 0), ('', '\u20ac', 0), (b'ab', b'c', 0), ([1], [2.5, 'x'], 0), ((1,), (2, 3), 0), ('ab', 3, 0), ([1], (2,), 0),
                                                (Text('ab'), 'c', 0), ('ab', Text('c'), 0), (Items([1]), [2], 0), ((), (), 0), (b'a', bytearray(b'b'), 0)]),
    'repeated': (lambda a, b, c: [a * b, b * a], [('ab', 3, 0), (b'ab', 0, 0), ([1, None], 40, 0), ((1, 2), -1, 0), ([None], BIG, 0), ('ab', True, 0), ('ab', Number(2), 0),
                                                  ('ab', Reflected(2), 0), ([1], 2.0, 0), ([], 1 << 40, 0), ('ab', 1 << 62, 0)]),
    'in place': (lambda a, b, c: in_place(a[:] if type(a) is list else a, b), [('ab', 'c', 0), ([1], [2], 0), ((1,), (2,), 0), (BIG, 1, 0), (b'a', b'b', 0)]),
    'floats': (lambda a, b, c: [a // b, a % b], [(7.5, 2.0, 0), (-7.5, 2.0, 0), (7.5, 0.0, 0), (1e308, 1e-308, 0), (7.5, 2, 0), (Real(7.5), 2.0, 0), (float('inf'), 2.0, 0)]),
    'truths': (lambda a, b, c: [a ^ b, a & b, a | b], [(True, False, 0), (True, True, 0), (True, 3, 0), (BIG, True, 0)]),
    'ranges': (lambda a, b, c: [range(a), range(a, b), range(a, b, c), list(range(a, b, c))[:3]],
               [(1, 9, 2), (0, 0, 1), (5, 1, -2), (1, 9, 0), (BIG, BIG + 3, 1), (1 << 62, (1 << 62) + 3, 1), (Number(1), 5, 1), (True, 5, 1), (1, 9.0, 1), ('x', 1, 1)]),
    'no arguments': (lambda a, b, c: [set(), dict(), list(), tuple(), str(), int(), float()], [(0, 0, 0)]),
    'constructors': (lambda a, b, c: [int(a), float(a), str(b), list(c), tuple(c), list(enumerate(c)), list(reversed(c))],
                     [(2.5, 'x', [1, 'a']), (7, 'x', (1, 2)), (BIG, 'x', []), (1e300, 'x', ()), (Number(5), Text('x'), [1]), (Real(2.5), 'x', Items([1])), ('12', 'x', [1]),
                      (float('nan'), 'x', [1]), (2.5, 7, 'text'), (2.5, 'x', {1: 2}), (True, 'x', 3)]),
    'constructors with more': (lambda a, b, c: [str(a, a), int(a, a)], [('1', 0, 0), (3, 0, 0)]),
    'loops': (lambda a, b, c: [loop(a), loop(iter(a)), twice(a), len(loop(b)), loop(a[::-1]), loop(reversed(a))],
              [([1, 'x', 2.5], {1, 2, 3}, 0), ([], set(), 0), ([None], frozenset('abc'), 0), ([1] * 30, {1: 2, 3: 4}, 0), ([1], {1: 2}.items(), 0), ([1], {1: 2}.values(), 0),
               ([1, 2], range(3), 0)]),
    'texts': (lambda a, b, c: [loop(a), twice(a)], [('abc', 0, 0), ('', 0, 0), ('a\u20acb', 0, 0), ('\xe9\xff\u0100', 0, 0), (Text('abc'), 0, 0), (b'abc', 0, 0)]),
    'changed while iterated': (lambda a, b, c: [growing(list(a)), shrinking(lambda: list(a) * 3), changing(a)], [([1, 2, 3], 0, 0), ([5], 0, 0)]),
    'resized while iterated': (lambda a, b, c: resized(a), [([1, 2, 3], 0, 0), ([], 0, 0)]),
}


LOOKED_AT = """
def looked_at(rounds):
    del LOG[:]
    looking = Looking()
    a, b = 0.5, 1
    doubles, text = array('d', [0.0, 0.0]), 'abc'
    for i in range(rounds):
        x = looking if i %% 5 == 0 else %s
        a += 1.5
        b += i
        %s
    return a, b, len(LOG), LOG[-20:], list(doubles)
"""


def looks():
    for usual, statement in [(1, 'doubles[x]'), (1, 'text[x:]'), (1, 'text[:x]'), (1, '[0] * x'), (1, 'range(x)'), (1, 'range(0, x)'), (2.5, 'doubles[0] = x'), (1, 'doubles[x] = 1.0'),
                             (2.5, 'float(x)'), ((1,), 'list(x)'), ((1,), 'tuple(x)'), ((1,), 'enumerate(x)')]:
        scope = {'LOG': LOG, 'Looking': Looking, 'array': array.array}
        exec(LOOKED_AT % (usual, statement), scope)
        yield statement, scope['looked_at']


def dying(rounds):
    del LOG[:]
    for i in range(rounds):
        [Dying(), 1][:1]
        [Dying()] + [Dying()]
        [Dying()] * 2
        for x in iter([Dying(), i]):
            pass
        for x in reversed([i, Dying()]):
            pass
        for x in {i % 7}:
            pass
        list([Dying()])
        tuple([Dying()])
        for i, x in enumerate([Dying()]):
            x = None
        for x in {Dying()}:
            LOG.append('in')
        x = None
        LOG.append('out')
    return len(LOG), LOG[-60:]


def text_grows(rounds):
    text = other = ''
    for i in range(rounds):
        text += 'ab'
        other = other + 'c'
    return len(text), text[-5:], other[-3:]


def longest_step(rounds):
    text, seen = 'x' * 3000000, set()
    for i in range(rounds):
        text += 'y'
    return len(text)


def references(rounds, objects):
    numbers, text, items, big = objects
    for i in range(rounds):
        numbers[0] = numbers[1]
        text[0:300]
        items + items
        items * 2
        big + big
        for x in iter(items):
            pass
        for x in reversed(items):
            pass
        list(items)
        range(big)
        for x in text:
            pass
        x = None


class SlotsTest(unittest.TestCase):
    def check(self, function, *args):
        rpycpython.enable(False)
        cold, hot = function(COLD * 8, *args), function(HOT, *args)
        rpycpython.enable(True)
        self.assertEqual(function(COLD * 8, *args), cold)
        self.assertEqual(function(HOT, *args), hot)

    def test_each_call(self):
        for name, (call, cases) in CALLS.items():
            for chosen, rounds in [([case], HOT // 4) for case in cases] + [(cases, HOT // 8)]:
                with self.subTest(name, case=chosen[0]):
                    rpycpython.enable(False)
                    wanted = many(1, call, chosen)
                    rpycpython.enable(True)
                    self.assertEqual(many(rounds, call, chosen), wanted)

    def test_python_code_below_sees_the_frame(self):
        for statement, function in looks():
            with self.subTest(statement):
                self.check(function)

    def test_order_of_death(self):
        self.check(dying)

    def test_growing_text(self):
        self.check(text_grows)

    @unittest.skipIf(hasattr(sys, 'gettotalrefcount'), 'a debug host checks the whole text each time')
    def test_growing_text_is_not_copied(self):
        import time
        start = time.process_time()
        self.check(longest_step)
        self.assertLess(time.process_time() - start, 1.5)

    def test_references(self):
        objects = array.array('d', [1.5, 2.5]), ''.join(['ab'] * 9), [object(), object()], 1 << 70
        before = [sys.getrefcount(o) for o in (*objects, *objects[2])]
        self.check(references, objects)
        self.assertEqual([sys.getrefcount(o) for o in (*objects, *objects[2])], before)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
