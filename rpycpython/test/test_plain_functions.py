import array
import collections
import gc
import importlib.util
import io
import itertools
import math
import os
import posix
import re
import signal
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import types
import unittest
import _thread

import rpycpython

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, '..', '..')
SYMBOLS = ['guest_' + name for name in ['plain_function', 'plain_slot', 'call_with_none', 'call_with_one', 'call_with_two', 'call_with_many']]


def build(folder):
    path = os.path.join(folder, 'probe.so')
    config = sysconfig.get_config_h_filename()
    subprocess.run(['cc', '-shared', '-fPIC', '-O1', '-I' + os.path.dirname(config), '-I' + os.path.join(SOURCE, 'Include'), '-I' + os.path.join(SOURCE, 'Include', 'internal'),
                    '-I' + os.path.join(SOURCE, 'Include', 'internal', 'mimalloc'), '-o', path, os.path.join(HERE, 'probe.c')], check=True)
    spec = importlib.util.spec_from_file_location('probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def addresses(names):
    path = rpycpython.__file__
    with open('/proc/self/maps') as maps:
        line = next(line.split() for line in maps if os.path.realpath(path) in line)
    base = int(line[0].split('-')[0], 16) - int(line[2], 16)
    found = {}
    for line in subprocess.run(['nm', path], capture_output=True, text=True, check=True).stdout.splitlines():
        *_, address, _, name = [''] + line.split() if len(line.split()) == 3 else ['', '0', '', '']
        found[name] = address
    return [base + int(found[name], 16) for name in names]


class Hostile:
    def react(self, *args):
        return 1
    __eq__ = __hash__ = __len__ = __index__ = __int__ = __bool__ = __getitem__ = __call__ = __lt__ = __add__ = __radd__ = react

    def __str__(self):
        return 'x'
    __repr__ = __str__

    def __float__(self):
        return 1.0

    def __iter__(self):
        return iter('ab')

    def __buffer__(self, flags):
        return memoryview(b'ab')

    def __del__(self):
        self.gone = True


TEXTS = ['', 'a', 'ab ba', ' \t', 'x' * 300, '\xe9\u20ac', '\U0001f600a', 'A\u0130']
NUMBERS = [0, 1, -1, 2, 7, 1 << 40, -(1 << 62), 1 << 70, -(1 << 200), (1 << 400) + 7]
SAMPLES = {
    str: TEXTS, int: NUMBERS, bytes: [b'', b'a', b'ab' * 200], tuple: [(), ('a', 'b'), (1, 'b'), (Hostile(), 'a')], list: [[], ['a'], ['a', 'b'] * 40, [2, Hostile()]],
    float: [0.0, -0.0, 1.5, -2.5, 4.0, 1e308, 5e-324, math.inf, -math.inf, math.nan], type(None): [None], bool: [True, False], range: [range(3)]}
NOTHING, SMALL = [], [value for value in NUMBERS if -(1 << 63) <= value < 1 << 63]
ANYTHING = [None, 3, 'a', Hostile(), [Hostile()], Hostile, len, 2.5]
RECEIVERS = dict(SAMPLES)
RECEIVERS.update({
    dict: [{}, {'a': 1}, {Hostile(): Hostile(), 1: 2}], collections.deque: [collections.deque(), collections.deque([Hostile(), 1], 2)],
    io.BytesIO: [io.BytesIO(), io.BytesIO(b'abcdef')], re.Match: [re.match('(a)(b)?', 'ac'), re.match(b'(a)', bytearray(b'a'))]})
MODULES = [math, time, posix, _thread, sys.modules['builtins'], itertools, sys]


SUBSCRIPT, GROWS = 26, (3, 5)
SET_ITEM, SLICE, INVERT, NEGATIVE, NEW, ITER, NEXT, SLOTS = range(SUBSCRIPT + 1, SUBSCRIPT + 9)
QUIET = {'trapped': 1, 'evaluator': 0, 'signals or collection': 0, 'lock given up': 0}


def fresh(receiver):
    if type(receiver) in (list, dict, collections.deque):
        return receiver.copy()
    return io.BytesIO(receiver.getvalue()) if type(receiver) is io.BytesIO else receiver


def every_type():
    todo, seen = [object], {object}
    while todo:
        for kind in type.__subclasses__(todo.pop()):
            if kind not in seen:
                seen.add(kind)
                todo.append(kind)
    return seen


def admitted(probe):
    for kind in every_type():
        for name, method in list(vars(kind).items()):
            if type(method) is types.MethodDescriptorType:
                for n in range(4):
                    takes = probe.admits(method, kind, n)
                    if takes is not None:
                        yield kind, name, method, n, takes
    for module in MODULES:
        for name, function in vars(module).items():
            if type(function) is types.BuiltinFunctionType and function.__self__ is module:
                for n in range(4):
                    takes = probe.admits(function, module, n)
                    if takes is not None:
                        yield module, name, function, n, takes


def values_for(takes, n):
    given = [value for kind in takes for value in ([NOTHING, ANYTHING, SMALL][kind] if type(kind) is int else SAMPLES[kind])]
    return given[::2] + given[-1:] if n > 1 else given


def receivers_of(kind):
    makers = {type(iter([])): lambda: [iter([]), iter([Hostile()]), iter(['a', Hostile()])], type(reversed([])): lambda: [reversed([]), reversed([Hostile(), 1])],
              type(iter(set())): lambda: [iter(set()), iter({Hostile()}), iter({1, 'a', Hostile()})], set: lambda: [set(), {Hostile(), 1}],
              frozenset: lambda: [frozenset(), frozenset({Hostile()})], type({}.keys()): lambda: [{Hostile(): 1}.keys()], type({}.values()): lambda: [{1: Hostile()}.values()],
              type({}.items()): lambda: [{Hostile(): Hostile()}.items()], enumerate: lambda: [enumerate([1])], itertools.chain: lambda: [itertools.chain('a')],
              itertools.batched: lambda: [itertools.batched('ab', 1)], type(iter(len, 0)): lambda: [iter(Hostile(), 0)],
              array.array: lambda: [array.array(code, [1, 2, 3]) for code in 'bBhHiIlLqQfd']}
    return makers[kind]() if kind in makers else [fresh(receiver) for receiver in RECEIVERS[kind]]


class PlainFunctionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.probe = build(cls.folder.name)
        cls.probe.connect(*addresses(SYMBOLS))
        signal.signal(signal.SIGUSR1, lambda *_: None)
        cls.interval = sys.getswitchinterval()
        sys.setswitchinterval(1000)
        cls.running = True

        def turns():
            while cls.running:
                cls.probe.turn()
                time.sleep(0)
        cls.other = threading.Thread(target=turns, daemon=True)
        cls.other.start()

    @classmethod
    def tearDownClass(cls):
        cls.running = False
        cls.other.join()
        sys.setswitchinterval(cls.interval)
        cls.folder.cleanup()

    def test_every_admitted_function(self):
        calls, functions, failed = 0, set(), collections.Counter()
        for owner, name, function, n, takes in admitted(self.probe):
            given = values_for(takes, n)
            for receiver in RECEIVERS[owner] if isinstance(owner, type) else [owner]:
                for arguments in itertools.product(given, repeat=n):
                    found = self.probe.plain_call(function, fresh(receiver), arguments, False, True)
                    self.assertIsNotNone(found, (owner, name, arguments))
                    error = found.pop('error')
                    self.assertEqual(found, QUIET, (owner, name, receiver, arguments))
                    calls += 1
                    failed[name] += error is not None
            functions.add((owner, name))
        print(len(functions), 'functions,', calls, 'calls,', sum(failed.values()), 'of them with an error in', len(+failed), 'functions')
        self.assertGreaterEqual(len(functions), 80)
        self.assertGreater(len(+failed), 15)

    def test_every_admitted_slot(self):
        calls, slots, failed = 0, set(), 0
        for kind in every_type():
            for which in range(SLOTS):
                takes = self.probe.admits_slot(kind, which)
                if takes is None:
                    continue
                for n in range(4) if which == NEW else [2 if which in (SET_ITEM, SLICE) else 1 if which <= SUBSCRIPT else 0]:
                    values = [value for value in values_for(takes, n) if which % 13 not in GROWS or which > SUBSCRIPT or not 7 < value < 1 << 60] if takes == (int,) else values_for(takes, n)
                    for arguments in itertools.product(values, repeat=n):
                        for receiver in [kind] if which == NEW else receivers_of(kind):
                            for turn in range(4 if which == NEXT else 1):
                                found = self.probe.slot_call(kind, which, receiver, arguments)
                                failed += found.pop('error') is not None
                                self.assertEqual(found, QUIET, (kind, which, receiver, arguments))
                                calls += 1
                slots.add((kind, which))
        print(len(slots), 'functions,', calls, 'calls,', failed, 'of them with an error')
        self.assertGreaterEqual(len(slots), 60)

    def test_the_traps_catch(self):
        cases = {'evaluator': [(list.index, [1, Hostile()], (3,)), (str.join, '-', (Hostile(),)), (dict.get, {Hostile(): 1}, (1,))],
                 'signals or collection': [(math.factorial, None, (3000,)), (repr, None, (1 << 20000,))], 'lock given up': [(time.sleep, None, (0.01,))],
                 'trapped': [(str.strip, ' a ', ()), (abs, None, (-3,))]}
        for wanted, calls in cases.items():
            for function, receiver, arguments in calls:
                with self.subTest(function.__name__):
                    found = self.probe.plain_call(function, receiver, arguments, True, False)
                    self.assertTrue(found[wanted], found)
                    self.assertEqual(found['evaluator'], wanted in ('evaluator', 'signals or collection'), found)

    def test_a_look_at_the_frame_is_caught(self):
        child = subprocess.run([sys.executable, os.path.abspath(__file__), 'look'], capture_output=True, text=True)
        self.assertIn(child.returncode, (-signal.SIGSEGV, -signal.SIGABRT), child.stdout + child.stderr)
        self.assertEqual(child.stdout, 'before\n')


if __name__ == '__main__':
    if sys.argv[1:] == ['look']:
        PlainFunctionsTest.setUpClass()
        print('before', flush=True)
        PlainFunctionsTest.probe.plain_call(sys._getframe, None, (0,), True, True)
        print('after', flush=True)
        os._exit(0)
    unittest.main()
