import builtins
import subprocess
import sys
import traceback
import unittest

import rpycpython

COUNT = 12000

IMPORT_WHILE_CODE_DIES = '''
import sys
seen = []

def let_code_die(frame, event, argument):
    if frame.f_code.co_filename == 'consumers.py':
        seen.append(event)
        exec('def f(): pass', {})

sys.settrace(let_code_die)
import rpycpython
sys.settrace(None)
rpycpython.enable(True)
print(len(seen) > 0, sum(x for x in range(5)))
'''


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

    def test_a_consumer_that_the_host_runs_while_events_are_monitored(self):
        monitoring = sys.monitoring
        monitoring.use_tool_id(3, 'test')
        self.addCleanup(monitoring.free_tool_id, 3)
        lines = []
        monitoring.register_callback(3, monitoring.events.LINE, lambda code, line: lines.append(code.co_name))
        self.addCleanup(monitoring.register_callback, 3, monitoring.events.LINE, None)

        def watched():
            monitoring.set_events(3, monitoring.events.LINE)
            found = sum(range(3))
            monitoring.set_events(3, 0)
            return found

        def consume(n, watch):
            if watch:
                watched()
            return sum(x for x in range(n)), max((x for x in range(n)), default=0), sorted((x for x in range(n)), key=lambda x: -x)[-1]

        for k in range(COUNT // 20):
            self.assertEqual(consume(5, k % 7 == 3), (10, 4, 0))
        self.assertTrue(lines)
        self.assertNotIn('sum', lines)

    def test_code_that_dies_while_the_library_is_loaded(self):
        run = subprocess.run([sys.executable, '-c', IMPORT_WHILE_CODE_DIES], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (0, 'True 10\n'), run.stderr)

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

    def test_a_generator_outlives_the_caller_that_gave_its_arguments(self):
        def one(a):
            yield a.value

        def several(a, b=None, *rest, c):
            yield a.value, b.value, rest[0].value, c.value

        async def coroutine(a):
            return a.value

        class Item:
            def __init__(self, value):
                self.value = value

            def values(self):
                yield self.value

        def give_one(n):
            x = Item(n)
            return one(x)

        def give_several(n):
            x, y, z, w = Item(n), Item(n + 1), Item(n + 2), Item(n + 3)
            return several(x, y, z, c=w)

        def give_self(n):
            x = Item(n)
            return x.values()

        def give_coroutine(n):
            x = Item(n)
            return coroutine(x)

        def give_function(n):
            def inner(a):
                yield a.value + n
            x = Item(n)
            return inner(x)

        def finish(item):
            try:
                return item.send(None)
            except StopIteration as end:
                return end.value

        def check(give, wanted):
            for n in range(COUNT):
                item = give(n)
                others = [Item(None) for _ in range(5)]
                if finish(item) != wanted(n):
                    return n
                item.close()
            return len(others) - 5

        for give, wanted in [(give_one, lambda n: n), (give_several, lambda n: (n, n + 1, n + 2, n + 3)), (give_self, lambda n: n),
                             (give_coroutine, lambda n: n), (give_function, lambda n: 2 * n)]:
            with self.subTest(give=give.__name__):
                self.assertEqual(check(give, wanted), 0)

    def test_an_expression_is_suspended_with_a_counter_on_its_stack(self):
        class Field:
            def __init__(self, wanted, hidden):
                self.wanted, self.hidden = wanted, hidden

        def pick(fields):
            return tuple(f for f in fields if f.wanted and not f.hidden)

        shapes = [[Field(*pair) for pair in pairs] for pairs in
                  ([(1, 0), (1, 0)], [], [(1, 1), (0, 1), (1, 0)], [(0, 0)] * 3, [(1, 0)] * 5, [(0, 1)])]
        for k in range(COUNT):
            fields = shapes[k * k % 6 if k > COUNT // 2 else 0]
            self.assertEqual(pick(fields), tuple([f for f in fields if f.wanted and not f.hidden]))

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
