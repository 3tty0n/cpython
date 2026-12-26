import subprocess
import sys
import sysconfig
import unittest
import weakref

import rpycpython

COLD, HOT = 3, 4000


class Thing:
    pass


def released(x, *rest, key=None, **more):
    found = weakref.ref(x)
    x = None
    return found() is None


class Keeper:
    def __init__(self, x):
        found = weakref.ref(x)
        x = None
        self.dead = found() is None


class NoInit:
    def __init__(self, result):
        if result is None:
            raise ValueError
        return result


class Holder:
    def __init__(self, fail=False):
        self.fail = fail

    @property
    def item(self):
        if self.fail:
            raise KeyError('item')
        return 7

    def __getitem__(self, i):
        if i > 2:
            raise IndexError(i)
        return i * 2

    def __getattribute__(self, name):
        return object.__getattribute__(self, name)


def names(depth):
    frame, found = sys._getframe(), []
    while frame is not None and len(found) < depth:
        found.append(frame.f_code.co_name)
        frame = frame.f_back
    return found


def step(n, *, last=0):
    return n if n <= last else step(n - 1, last=last)


def items(*limits):
    yield from range(*limits)


class CallTest(unittest.TestCase):
    def setUp(self):
        rpycpython.enable(True)

    def test_argument_dies_in_the_callee(self):
        for n in COLD, HOT:
            self.assertTrue(all([released(Thing()) for _ in range(n)]))
            self.assertTrue(all([released(Thing(), key=1) for _ in range(n)]))
            self.assertTrue(all([released(Thing(), 1, 2, other=3) for _ in range(n)]))
        self.assertGreaterEqual([Keeper(Thing()).dead for _ in range(HOT)].count(True), HOT - 2)

    def test_errors_pass_through_every_kind_of_call(self):
        bad = Holder(fail=True)
        calls = [lambda: bad.item, lambda: bad[3], lambda: released(), lambda: released(*[], **{}), lambda: step(1, first=2), lambda: NoInit(None),
                 lambda: NoInit(1)]
        kinds = [KeyError, IndexError, TypeError, TypeError, TypeError, ValueError, TypeError]
        for i in range(HOT):
            for call, kind in zip(calls, kinds):
                with self.assertRaises(kind):
                    call()

    def test_results(self):
        good = Holder()
        for i in range(HOT):
            self.assertEqual(good.item + good[2], 11)
            self.assertEqual(list(items(*[1, 4])), [1, 2, 3])
            self.assertEqual(step(5, last=2), 2)

    def test_chain_of_frames(self):
        def outer(*args, **kw):
            return names(*args, **kw)
        for i in range(HOT):
            self.assertEqual(outer(depth=3), ['names', 'outer', 'test_chain_of_frames'])

    def test_deep_recursion_ends_with_an_error(self):
        for i in range(COLD):
            with self.assertRaises(RecursionError):
                step(10 ** 6, last=0)

    @unittest.skipUnless(sysconfig.get_config_var('PY_HAVE_PERF_TRAMPOLINE'), 'needs the trampoline of perf')
    def test_evaluator_of_perf_stays(self):
        program = '''
import os, rpycpython
rpycpython.enable(True)
def watched(): pass
watched()
print(any('watched' in line for line in open('/tmp/perf-%d.map' % os.getpid())), rpycpython.stats()['guest_frames'])
os.unlink('/tmp/perf-%d.map' % os.getpid())
'''
        run = subprocess.run([sys.executable, '-X', 'perf', '-c', program], capture_output=True, text=True)
        self.assertEqual(run.stdout.split(), ['True', '0'], run.stderr)


if __name__ == '__main__':
    unittest.main()
