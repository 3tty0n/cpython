import dis
import gc
import types
import unittest

import _interpreters
import rpycpython


def run(source, *args):
    scope = {}
    exec(source, scope)
    return scope['f'](*args)


class CodesTest(unittest.TestCase):
    def test_many_codes_that_die(self):
        for i in range(20000):
            self.assertEqual(run('def f(x): return x + %d' % i, 1), i + 1)

    def test_more_codes_than_places(self):
        scope = {}
        exec('\n'.join('def f%d(x): return x + %d' % (i, i) for i in range(10000)), scope)
        functions = [scope['f%d' % i] for i in range(10000)]
        for _ in range(3):
            self.assertEqual([f(1) for f in functions], list(range(1, 10001)))

    def test_address_used_again(self):
        addresses, again = set(), 0
        for i in range(3000):
            f = eval('lambda n: sum(%d for _ in range(n)) + sum([%d] * n)' % (i, i))
            again += id(f.__code__) in addresses
            addresses.add(id(f.__code__))
            self.assertEqual(f(3), 6 * i)
        self.assertGreater(again, 100)

    def test_hot_code_dies_and_another_takes_its_place(self):
        for k in range(30):
            source = 'def g(i): return i * %d\ndef f(n):\n    s = 0\n    for i in range(n): s += g(i)\n    return s' % k
            self.assertEqual(run(source, 3000), k * sum(range(3000)))
            gc.collect()

    def test_replaced_code(self):
        def f(x):
            return x
        for i in range(100):
            f.__code__ = f.__code__.replace(co_name='f%d' % i)
            self.assertEqual(f(i), i)

    def test_instruction_that_does_not_exist(self):
        def f(x, wanted):
            total = 0
            for i in range(x):
                total += i
            return total if wanted else None

        def call(g, n):
            errors = 0
            for _ in range(n):
                try:
                    g(3, True)
                except SystemError as e:
                    self.assertIn('unknown opcode 127', str(e))
                    errors += 1
            return errors
        text = f.__code__.co_code
        at = {i.offset for i in dis.get_instructions(f)}
        self.assertNotIn(127, dis.opmap.values())
        for place in sorted(at):
            broken = types.FunctionType(f.__code__.replace(co_code=text[:place] + b'\x7f' + text[place + 1:]), {}, 'broken')
            reached = [call(broken, 1) for _ in range(2)]
            self.assertEqual(call(broken, 2000), 2000 * reached[0], place)
            self.assertEqual(f(3, True), 3)

    def test_callee_with_an_instruction_that_does_not_exist(self):
        def callee(x):
            return x + 1
        good = callee.__code__
        text = good.co_code
        start = next(i.offset for i in dis.get_instructions(callee) if i.opname != 'RESUME')
        extended = bytes([dis.opmap['EXTENDED_ARG'], 1, 127, 0])
        broken = [good.replace(co_code=text[:start] + b'\x7f' + text[start + 1:]),
                  good.replace(co_code=text[:start] + extended + text[start + 4:])]

        def caller(n):
            total = 0
            for i in range(n):
                try:
                    total += callee(i)
                except SystemError:
                    total -= 1
            return total
        for code in broken:
            for n in 3000, 10, 3000:
                callee.__code__ = good
                self.assertEqual(caller(n), sum(range(1, n + 1)))
                callee.__code__ = code
                self.assertEqual(caller(n), -n)

    def test_nothing_of_the_guest_in_a_code(self):
        def f():
            return 7
        size = f.__code__.__sizeof__()
        for _ in range(5000):
            f()
        self.assertEqual(f.__code__.__sizeof__(), size)
        made = types.FunctionType(f.__code__, {})
        interpreter = _interpreters.create()
        try:
            result = _interpreters.call(interpreter, made)
        finally:
            _interpreters.destroy(interpreter)
        self.assertNotIn('Error', str(result))


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
