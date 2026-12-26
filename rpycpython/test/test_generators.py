import builtins
import sys
import traceback
import unittest

import rpycpython

COUNT = 12000


def make(source):
    scope = {}
    exec(source, scope)
    return scope


def count(n):
    i = 0
    while i < n:
        yield i
        i += 1


def failing(n):
    yield from count(n)
    raise KeyError(n)


def frames_of(error):
    return [(f.name, f.lineno) for f in traceback.extract_tb(error.__traceback__)]


class GeneratorsTest(unittest.TestCase):
    def assert_inlined(self, f, expected):
        self.assertEqual(f(COUNT), expected)
        self.assertEqual(f(COUNT), expected)
        before = rpycpython.stats()['guest_frames']
        self.assertEqual(f(COUNT), expected)
        self.assertLess(rpycpython.stats()['guest_frames'] - before, COUNT / 10)

    def test_loops(self):
        scope = make('def count(n):\n    i = 0\n    while i < n: yield i; i += 1\n'
                     'def outer(n): yield from count(n)\n'
                     'def loop(n):\n    s = 0\n    for x in count(n): s += x\n    return s\n'
                     'def nested(n):\n    s = 0\n    for x in outer(n): s += x\n    return s\n'
                     'def steps(n):\n    g = count(n); s = 0\n    for _ in range(n): s += next(g)\n    return s\n')
        for name in 'loop', 'nested', 'steps':
            with self.subTest(name):
                self.assert_inlined(scope[name], sum(range(COUNT)))

    def test_consumers(self):
        numbers = range(COUNT)
        for text, expected in [('sum(x for x in range(n))', sum(numbers)), ('max(x for x in range(n))', COUNT - 1),
                               ('min(x for x in range(n))', 0), ('list(x for x in range(n))', list(numbers)),
                               ('tuple(x for x in range(n))', tuple(numbers)), ('set(x for x in range(n))', set(numbers)),
                               ('any(x < 0 for x in range(n))', False), ('all(x >= 0 for x in range(n))', True),
                               ('"".join("a" for x in range(n))', 'a' * COUNT)]:
            with self.subTest(text):
                self.assert_inlined(make('def f(n): return %s' % text)['f'], expected)

    def test_a_consumer_is_in_no_traceback(self):
        def consume(n):
            return sum(failing(n))
        seen = set()
        for i in range(COUNT // 10):
            try:
                consume(10)
            except KeyError as error:
                seen.add(tuple(frames_of(error)))
        self.assertEqual([[name for name, _ in frames][-2:] for frames in seen], [['consume', 'failing']])

    def test_a_generator_sees_its_caller(self):
        def callers():
            while True:
                frame = sys._getframe(1)
                yield frame.f_code.co_name

        def consume(n):
            g = callers()
            return {next(g) for _ in range(n)}, set(x for _, x in zip(range(n), g))
        for _ in range(3):
            self.assertEqual(consume(COUNT), ({'consume'}, {'<genexpr>'}))

    def test_a_tracer_sees_no_consumer(self):
        def consume(n):
            return sum(x for x in range(n)), max(x for x in range(n)), list(x for x in range(n)), ','.join(str(x) for x in range(n))

        def trace(frame, event, argument):
            names.add(frame.f_code.co_name)
            return trace
        expected = consume(COUNT)
        for n in COUNT, 5:
            names = set()
            sys.settrace(trace)
            try:
                found = consume(n)
            finally:
                sys.settrace(None)
            self.assertEqual(names, {'consume', '<genexpr>'})
            self.assertEqual(found, consume(n))
        self.assertEqual(consume(COUNT), expected)

    def test_a_replaced_builtin(self):
        def consume(n):
            return sum(x for x in range(n))
        self.assertEqual(consume(COUNT), sum(range(COUNT)))
        original = builtins.sum
        builtins.sum = lambda items: 7
        try:
            self.assertEqual(consume(COUNT), 7)
        finally:
            builtins.sum = original
        self.assertEqual(consume(COUNT), sum(range(COUNT)))

    def test_next_takes_no_coroutine(self):
        async def answer():
            return 1

        def attempt(make):
            item = make()
            try:
                return next(item, None)
            except TypeError as error:
                return str(error)
            finally:
                item.close()

        def steps(n):
            return {attempt(answer) for _ in range(n)}

        self.assertEqual(steps(COUNT), {"'coroutine' object is not an iterator"})

    def test_running_generator(self):
        def running():
            for _ in range(COUNT):
                yield 1
            next(g)
        g = running()
        with self.assertRaisesRegex(ValueError, 'already executing'):
            sum(x for x in g)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
