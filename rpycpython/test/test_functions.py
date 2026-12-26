import types
import unittest

import _testcapi
import rpycpython

COUNT = 12000


def make(source):
    scope = {}
    exec(source, scope)
    return scope


def caller():
    return make('def call(f, n):\n    s = 0\n    for i in range(n):\n        s += f(i)\n    return s\n')['call']


class FunctionsTest(unittest.TestCase):
    def entered(self, call, f, expected):
        self.assertEqual(call(f, COUNT), expected)
        before = rpycpython.stats()['guest_frames']
        self.assertEqual(call(f, COUNT), expected)
        return rpycpython.stats()['guest_frames'] - before

    def assert_inlined(self, call, f, expected):
        self.assertLess(self.entered(call, f, expected), COUNT / 10)

    def test_untouched(self):
        self.assert_inlined(caller(), make('def f(i): return i')['f'], sum(range(COUNT)))

    def test_new_defaults(self):
        f = make('def f(i, k=1): return i + k')['f']
        call = caller()
        self.assert_inlined(call, f, sum(range(COUNT)) + COUNT)
        for k in 2, 3:
            f.__defaults__ = (k,)
            self.assert_inlined(call, f, sum(range(COUNT)) + k * COUNT)
        f.__defaults__ = None
        with self.assertRaises(TypeError):
            call(f, 1)
        f.__defaults__ = (5, 7)
        self.assertEqual(call(f, COUNT), sum(range(COUNT)) + 7 * COUNT)

    def test_new_code(self):
        scope = make('def f(i): return i\ndef g(i): return -i\ndef h(i, *, k=4): return i + k')
        f, call = scope['f'], caller()
        self.assert_inlined(call, f, sum(range(COUNT)))
        f.__code__ = scope['g'].__code__
        self.assert_inlined(call, f, -sum(range(COUNT)))
        f.__code__ = scope['h'].__code__
        f.__kwdefaults__ = {'k': 6}
        self.assertEqual(call(f, COUNT), sum(range(COUNT)) + 6 * COUNT)
        f.__kwdefaults__ = {'k': 8}
        self.assertEqual(call(f, COUNT), sum(range(COUNT)) + 8 * COUNT)

    def test_named_defaults(self):
        f, call = make('def f(i, *, j=2, k=1): return i * j + k')['f'], caller()
        self.assert_inlined(call, f, 2 * sum(range(COUNT)) + COUNT)
        f.__kwdefaults__['k'] = 5
        self.assert_inlined(call, f, 2 * sum(range(COUNT)) + 5 * COUNT)
        del f.__kwdefaults__['j']
        with self.assertRaisesRegex(TypeError, "keyword-only argument: 'j'"):
            call(f, 1)

    def test_code_changes_inside_a_loop(self):
        scope = make('def f(i): return 1\ndef g(i): return 100\n'
                     'def run(n):\n    s = 0\n    for i in range(n):\n        if i == n - 10: f.__code__ = g.__code__\n        s += f(i)\n    return s')
        self.assertEqual(scope['run'](COUNT), COUNT - 10 + 1000)

    def test_defaults_change_inside_a_loop(self):
        scope = make('def f(i, k=1): return k\n'
                     'def run(n):\n    s = 0\n    for i in range(n):\n        if i == n - 10: f.__defaults__ = (100,)\n        s += f(i)\n    return s')
        self.assertEqual(scope['run'](COUNT), COUNT - 10 + 1000)

    def test_closures_of_one_code(self):
        outer = make('def outer(k):\n    def f(i): return i + k\n    return f')['outer']
        call = caller()
        for k in 1, 2, 3:
            self.assert_inlined(call, outer(k), sum(range(COUNT)) + k * COUNT)

    def test_made_from_code_with_other_globals(self):
        f = make('k = 1\ndef f(i): return i + k')['f']
        call = caller()
        self.assert_inlined(call, f, sum(range(COUNT)) + COUNT)
        for k in 5, 9:
            made = types.FunctionType(f.__code__, {'k': k})
            self.assert_inlined(call, made, sum(range(COUNT)) + k * COUNT)

    def test_other_closure(self):
        outer = make('def outer(k):\n    def f(i): return i + k\n    return f')['outer']
        f, call = outer(1), caller()
        made = types.FunctionType(f.__code__, f.__globals__, closure=outer(50).__closure__)
        self.assert_inlined(call, f, sum(range(COUNT)) + COUNT)
        self.assert_inlined(call, made, sum(range(COUNT)) + 50 * COUNT)
        _testcapi.function_set_closure(f, outer(9).__closure__)
        self.assert_inlined(call, f, sum(range(COUNT)) + 9 * COUNT)

    def test_constructor_with_new_defaults(self):
        scope = make('class A:\n    def __init__(self, i, k=1): self.v = i + k\ndef f(i): return A(i).v')
        call = caller()
        self.assert_inlined(call, scope['f'], sum(range(COUNT)) + COUNT)
        scope['A'].__init__.__defaults__ = (4,)
        self.assert_inlined(call, scope['f'], sum(range(COUNT)) + 4 * COUNT)

    def test_vectorcall_of_somebody_else(self):
        scope = make('def f(i): return i\ndef run(n):\n    r = None\n    for i in range(n): r = f(i)\n    return r')
        self.assertEqual(scope['run'](COUNT), COUNT - 1)
        _testcapi.function_setvectorcall(scope['f'])
        self.assertEqual(scope['run'](COUNT), 'overridden')


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
