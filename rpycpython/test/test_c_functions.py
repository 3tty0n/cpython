import collections
import io
import math
import os
import re
import sys
import threading
import time
import traceback
import unittest

import rpycpython

COLD, HOT = 3, 6000
LOG = []


class Text(str):
    def __len__(self):
        LOG.append('len')
        return 1


class Number(int):
    def __index__(self):
        LOG.append('index')
        return 0

    def __abs__(self):
        LOG.append('abs')
        return 7


class Real(float):
    def __float__(self):
        LOG.append('float')
        return 1.0


class Items(list):
    def append(self, item):
        LOG.append('append')

    def __iter__(self):
        LOG.append('iter')
        return iter('xy')


class Dying:
    def __del__(self):
        LOG.append(('del', depth()))


class Borrower:
    strip = str.strip
    pop = list.pop
    root = math.sqrt


class Path:
    def __fspath__(self):
        LOG.append('fspath')
        return 'p'


def look():
    values = sys._getframe(2).f_locals
    LOG.append((values['i'], values['a'], values['b']))


class Looking:
    def __index__(self):
        look()
        return 0

    def __float__(self):
        look()
        return 4.0

    def __iter__(self):
        look()
        return iter('xy')

    def __fspath__(self):
        look()
        return 'p'


def depth():
    frame, n = sys._getframe(1), 0
    while frame:
        frame, n = frame.f_back, n + 1
    return n


CALLS = {
    'text and texts': (lambda a, b, c: [a.replace(b, c), a.find(b), a.rfind(b), a.startswith(b), a.endswith(b), a.split(b), a.strip(b), a.count(b)],
                       [('hello world', 'o', 'xy'), ('', 'a', ''), ('\u20ac uro', '\u20ac', 'e'), ('abc', Text('b'), 'c'), (Text('abc'), 'b', 'c'),
                        ('abc', ('a', 'b'), 'c'), ('abc', None, 'c'), ('abc', 3, 'c'), ('abc', '', 'c')]),
    'text alone': (lambda a, b, c: [a.strip(), a.split(), a.lower(), a.upper(), a.isspace(), a.isprintable(), a.isdigit()], [(' aB ', 0, 0), ('', 0, 0), ('\u0130', 0, 0), (Text(' x '), 0, 0)]),
    'text and more': (lambda a, b, c: [a.find(b, c), a.replace('l', 'm', c), a.split(None, c)], [('hello world', 'o', 5), ('hello', 'l', Number(3)), ('hello', 'l', 1.5)]),
    'text and numbers': (lambda a, b, c: [a.startswith(b, c), a.find(b, c), a.find(b, c, c + 2), a.count(b, c), a.replace(b, 'z', c), a.split(b, c)],
                         [('hello world', 'o', 5), ('hello', 'l', -2), ('\u20ac\u20ac', '\u20ac', 1), ('hello', 'l', 1 << 70), ('hello', 'l', True), ('hello', Text('l'), 1), ('hello', 'l', Number(1))]),
    'length of a range': (lambda a, b, c: [len(a), len(b)], [(range(5), range(3, 1), 0), (range(1 << 70), range(1), 0), (range(1), [1], 0), (range(2), Text('abc'), 0)]),
    'too many texts': (lambda a, b, c: a.replace(b, c, b), [('abc', 'b', 'c')]),
    'too many for one': (lambda a, b, c: list(a).append(b, c), [('abc', 'b', 'c')]),
    'too many for none': (lambda a, b, c: a.isspace(b), [('abc', 'b', 'c')]),
    'method of another type': (lambda a, b, c: getattr(a, b)(), [(Borrower(), 'strip', 0), (Borrower(), 'pop', 0)]),
    'method of another type, by name': (lambda a, b, c: a.strip(), [(Borrower(), 0, 0), (' x ', 0, 0)]),
    'function in a class': (lambda a, b, c: a.root(b), [(Borrower(), 4.0, 0)]),
    'too few': (lambda a, b, c: a.replace(b), [('abc', 'b', 'c')]),
    'join': (lambda a, b, c: a.join(b), [('-', ['a', 'b'], 0), ('-', ('a', 'b'), 0), ('-', [], 0), ('-', ['a', 3], 0), ('-', [Text('a'), 'b'], 0), ('-', Items(['a']), 0),
                                         ('-', {'a': 1}, 0), ('-', 'ab', 0), ('', ['only'], 0)]),
    'list': (lambda a, b, c: [(l := list(a)).append(b), l.pop(), l.pop(0), l.extend(c), l.extend((b, b)), l], [([1, 2], 'x', [3]), ([1, 2.5], None, (3,)), ([1], [], 'ab'), ([1], 3, Items([3]))]),
    'list pop': (lambda a, b, c: list(a).pop(b), [([1, 2], 1, 0), ([1, 2], -1, 0), ([1, 2], 5, 0), ([], 0, 0), ([1, 2], Number(1), 0), ([1, 2], True, 0), ([1, 2], 'x', 0), ([1, 2], 1 << 80, 0)]),
    'list pop nothing': (lambda a, b, c: list(a).pop(), [([1, 2], 0, 0), ([], 0, 0)]),
    'list subclass': (lambda a, b, c: [a.append(b), len(a)], [(Items([1]), 2, 0)]),
    'dict': (lambda a, b, c: [list(a.keys()), list(a.values()), list(a.items())], [({1: 2}, 0, 0), ({}, 0, 0), (collections.OrderedDict(a=1), 0, 0)]),
    'deque': (lambda a, b, c: [(d := collections.deque(a, 2)).append(b), d.popleft(), d.pop()], [([1, 2, 3], 'x', 0), ([], 'x', 0)]),
    'bytes in memory': (lambda a, b, c: [(f := io.BytesIO(a)).read(b), f.tell(), f.write(c), f.read(), f.tell()],
                        [(b'abcdef', 3, b'xy'), (b'abcdef', -1, b''), (b'abc', None, b'x'), (b'abc', 2, bytearray(b'x')), (b'abc', 2, 'x'), (b'abc', Number(2), b'x')]),
    'closed': (lambda a, b, c: [(f := io.BytesIO(a)).close(), f.read(b)], [(b'abc', 1, 0)]),
    'match': (lambda a, b, c: [(m := re.match('(a)(b)?', a)).end(), m.start(b), m.span(b), m.end(c), m.group(b)], [('ab', 1, 2), ('a', 1, 2), ('ab', 0, 5), ('ab', 'x', 1), ('ab', Number(1), 1)]),
    'math': (lambda a, b, c: [math.sqrt(a), math.sin(a), math.floor(a), math.atan2(a, b), math.pow(a, b), math.hypot(a, b, c), math.log(a, c)],
             [(2.0, 3.0, 1.5), (-1.0, 0.0, 2.0), (1e308, 3.0, 2.0), (math.inf, 1.0, 2.0), (3, 2.0, 2.0), (Real(4.0), 1.0, 2.0), ('x', 1.0, 2.0), (4.0, Real(2.0), 3.0), (1 << 2000, 1.0, 2.0)]),
    'numbers': (lambda a, b, c: [abs(a), abs(b), callable(a), callable(c), ord(c)],
                [(-3, -2.5, 'a'), (3 << 70, -0.0, b'a'), (Number(-3), Real(-1.0), 'a'), (-3, 1j, 'ab'), (-3, 'x', 'a'), (True, 1.0, 3), (-3, 1.0, '')]),
    'paths': (lambda a, b, c: [os.fspath(a), os.getpid(), threading.get_ident()], [('a', 0, 0), (Text('a'), 0, 0), (b'a', 0, 0), (Path(), 0, 0), (3, 0, 0)]),
    'time': (lambda a, b, c: time.time_ns() > 0, [(0, 0, 0)]),
}


def outcome(call, arguments):
    del LOG[:]
    try:
        result = call(*arguments)
        found = [(type(i).__name__, repr(i)) for i in result] if isinstance(result, list) else (type(result).__name__, repr(result))
    except Exception as error:
        found = type(error).__name__, str(error), [(line.name, line.lineno, line.colno, line.end_colno) for line in traceback.extract_tb(error.__traceback__)]
    return found, list(LOG)


def many(rounds, call, cases):
    first = [outcome(call, case) for case in cases]
    for i in range(rounds):
        for case, wanted in zip(cases, first):
            found = outcome(call, case)
            if found != wanted:
                return i, case, wanted, found
    return first


def growing(rounds):
    out = []
    add = out.append
    for i in range(rounds):
        add(i + 0.5)
        out.append(i)
    return len(out), sum(out)


def live_numbers(rounds):
    a, b, c = 0.5, 1, 'x'
    for i in range(rounds):
        a += 1.5
        b += i
        c = 'ab'.replace('a', 'c')
        d = math.sqrt(a)
        if i == rounds - 7:
            kept = dict(locals())
            kept.pop('kept', None)
    return a, b, c, d, sorted(kept.items())


def looked_at(rounds):
    del LOG[:]
    looking = Looking()
    a, b = 0.5, 1
    for i in range(rounds):
        a += 1.5
        b += i
        x = looking if i % 5 == 0 else 1
        [1, 2].pop(x)
        x = looking if i % 7 == 0 else 1.5
        math.sqrt(x)
        x = looking if i % 9 == 0 else 'a'
        os.fspath(x)
        x = looking if i % 11 == 0 else ['a']
        [].extend(x)
        '-'.join(x)
    return a, b, len(LOG), LOG[-20:]


def dying(rounds):
    del LOG[:]
    for i in range(rounds):
        [Dying()].pop()
        [].append(Dying())
        [Dying(), 1].pop()
    return len(LOG), set(LOG)


def replaced(rounds):
    kept = math.sqrt
    out = []
    try:
        for i in range(rounds):
            if i == rounds - 5:
                math.sqrt = lambda x: 'replaced'
            if i == rounds - 3:
                math.sqrt = abs
            out.append(math.sqrt(4.0))
    finally:
        math.sqrt = kept
    return out[-8:]


def by_turns(rounds):
    functions = [abs, math.sqrt, callable, repr, float, lambda x: x, 'a-b'.split, [].append, math.floor]
    out = None
    for i in range(rounds):
        try:
            out = functions[i % len(functions)](2.25)
        except TypeError as error:
            out = str(error)
    return out


def references(rounds, objects):
    text, items, number, more = objects
    for i in range(rounds):
        text.replace(text, text)
        items.append(number)
        items.pop()
        text.join(more)
        abs(number)
        try:
            text.replace(number, text)
        except TypeError:
            pass


class PlainFunctionsTest(unittest.TestCase):
    def check(self, function, *args):
        rpycpython.enable(False)
        cold, hot = function(COLD * 8, *args), function(HOT, *args)
        rpycpython.enable(True)
        self.assertEqual(function(COLD * 8, *args), cold)
        self.assertEqual(function(HOT, *args), hot)

    def test_each_call(self):
        for name, (call, cases) in CALLS.items():
            for case in cases:
                with self.subTest(name, case=case):
                    rpycpython.enable(False)
                    wanted = many(1, call, [case])
                    rpycpython.enable(True)
                    self.assertEqual(many(HOT // 4, call, [case]), wanted)
            with self.subTest(name):
                self.check_all(call, cases)

    def check_all(self, call, cases):
        rpycpython.enable(False)
        wanted = many(1, call, cases)
        rpycpython.enable(True)
        self.assertEqual(many(HOT // 8, call, cases), wanted)

    def test_growing_list(self):
        self.check(growing)

    def test_numbers_that_are_alive(self):
        self.check(live_numbers)

    def test_python_code_below_sees_the_frame(self):
        self.check(looked_at)

    def test_order_of_death(self):
        self.check(dying)

    def test_function_replaced(self):
        self.check(replaced)

    def test_functions_by_turns(self):
        self.check(by_turns)

    def test_references(self):
        objects = ''.join(['ab', 'cd']), [], 1 << 70, ['x' * 50, 'y' * 50]
        before = [sys.getrefcount(o) for o in objects]
        self.check(references, objects)
        self.assertEqual([sys.getrefcount(o) for o in objects], before)

    def test_memory_traced(self):
        import tracemalloc

        def lines(n):
            tracemalloc.start()
            kept = []
            for i in range(n):
                kept.append(' ab '.strip())
                kept[-1] = ('abc' + str(i)).replace('a', 'zz')
            found = {s.traceback[0].lineno for s in tracemalloc.take_snapshot().statistics('lineno') if s.traceback[0].filename == __file__ and s.count > n // 2}
            tracemalloc.stop()
            return found
        self.check(lines)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
