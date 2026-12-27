"""One recursive program for each way in which a refused stack can reach the guest.

Each runs to the end of the C stack, below which only the host goes on.  Its
value, the number of its calls and its effects must be those of the host, or
it raises RecursionError after every finally block has started.  A block marks
its start by an assignment: near the end of the stack CPython itself may refuse
the first call that a handler makes.
"""
import resource
import subprocess
import sys
import threading
import unittest

import rpycpython

PROGRAMS = {
    'a function at its start': """
def run(n):
    calls.append(n)
    if n:
        return run(n - 1) + n % 7
    return 1
""",
    'a hot loop of a function that the interpreter runs': """
def run(n):
    calls.append(n)
    if n:
        return run(n - 1) + 1
    total = 0
    for i in range(20000):
        total += i & 3
    return total
""",
    'the rest of a function after a failed guard': """
def run(n):
    calls.append(n)
    s = 0
    for j in range(3):
        if (n + j) % 7 == 3:
            s += 5
        elif n & 1:
            s -= j
        else:
            s += 1
    if n:
        s += run(n - 1)
    for j in range(4):
        if n % 5 == j:
            s += n
        elif n % 3 == j:
            s -= 1
    return s
""",
    'a loop with code in an inlined function': """
def run(n):
    calls.append(n)
    s = n + 3
    i = 0
    while i < 11:
        i += 1
        s += i
    if n:
        s += run(n - 1)
    for i in (1, 2, 3, 4, 5, 6, 7):
        s += i
    return s
""",
    'a loop in an inlined helper with effects before it': """
def helper(n, s):
    calls.append(-n)
    s += 5
    for i in range(9):
        s += i & 3
    calls.append(s)
    return s
def run(n):
    calls.append(n)
    s = run(n - 1) if n else 0
    return helper(n, s & 1023)
""",
    'a loop that a bridge reaches': """
def helper(n, s):
    calls.append(-n)
    s += 7
    for i in range(6):
        s ^= i
    return s
def run(n):
    calls.append(n)
    s = n
    if n % 5 == 2:
        s = helper(n, s)
    if n:
        s += run(n - 1)
    if n % 3 == 1:
        s = helper(n, s)
    return s
""",
    'a loop without code in an inlined function': """
def run(n):
    calls.append(n)
    s = n & 15
    if n % 61 == 60:
        s += 9
        for i in range(3):
            s += i
        calls.append(s)
    if n:
        s += run(n - 1)
    return s
""",
    'a call in a loop': """
def run(n):
    calls.append(n)
    s = 1
    for i in range(8):
        s += i
        if i == 5 and n:
            s += run(n - 1)
        elif i == 6:
            calls.append(s & 255)
    return s
""",
    'two functions that call each other in loops': """
def other(n, s):
    calls.append(-n)
    s += 1
    for i in range(4):
        s += i
        if i == 2 and n:
            s += run(n - 1)
    return s
def run(n):
    calls.append(n)
    s = 2
    while s < 9:
        s += 2
    if n:
        s += other(n - 1, s & 3)
    return s
""",
    'a call that C makes': """
class Index:
    def __init__(self, n):
        calls.append(n)
        self.s = 0
        for i in range(5):
            self.s += i
        if n:
            self.s += Index(n - 1)[n - 1] if n % 60 else list(map(run, (n - 1, )))[0]
    def __getitem__(self, n):
        calls.append(-n)
        s = self.s
        for i in range(4):
            s += i
        return s + self.last
    @property
    def last(self):
        calls.append(self.s & 255)
        for i in range(3):
            self.s += i
        return self.s & 3
def run(n):
    return Index(n)[n]
""",
    'a call in a finally and in a with': """
class Guard:
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        opened[self.n] = 1
    def __exit__(self, *what):
        for i in range(3):
            if i == 1:
                closed[self.n] = 1
def run(n):
    calls.append(n)
    s = 0
    opened[-n] = 1
    try:
        for i in range(5):
            s += i
        with Guard(n):
            if n & 1:
                s += run(n - 1)
    finally:
        closed[-n] = 1
        for i in range(4):
            s += i
        if n and not n & 1:
            s += run(n - 1)
    return s
""",
    'a call while an exception is handled': """
class Leave(Exception):
    pass
def run(n):
    calls.append(n)
    s = 0
    opened[n] = 1
    try:
        for i in range(6):
            s += i
        if n % 3 == 0:
            raise Leave(s)
        s += run(n - 1)
        if n % 7 == 5:
            raise Leave(s)
    except Leave as e:
        s += e.args[0] & 7
        if n % 21 == 20:
            raise
        if n and n % 3 == 0:
            s += run(n - 1)
    finally:
        closed[n] = 1
    return s
""",
}


class Program(object):
    def __init__(self, name, warm):
        self.scope = dict(calls=[], opened={}, closed={})
        exec(PROGRAMS[name], self.scope)
        for i in range(warm):
            self.outcome(i % 6)

    def outcome(self, depth):
        lists = [self.scope[name] for name in ('calls', 'opened', 'closed')]
        for each in lists:
            each.clear()
        try:
            value = self.scope['run'](depth)
        except Exception as e:
            value = type(e).__name__
        return [value] + [each.copy() for each in lists]


def is_allowed(got, want):
    if got[0] != 'RecursionError':
        return got == want
    return got[1] == want[1][:len(got[1])] and got[2] == got[3]


def check(name, low):
    sys.setrecursionlimit(10 ** 6)
    if low:
        rpycpython.set_param('threshold=30,function_threshold=40,trace_eagerness=5')
    rpycpython.enable(False)
    host = Program(name, 0)
    right = refused = 0
    for warm in (300, 0):
        for start in range(0, 12000, 4000):
            rpycpython.enable(True)
            guest = Program(name, warm)
            rpycpython.enable(False)
            for depth in range(start + 1100, start + 4000, 577):
                want = host.outcome(depth)
                if want[0] == 'RecursionError':
                    raise AssertionError('the host has no stack for %d levels' % depth)
                rpycpython.enable(True)
                got = guest.outcome(depth)
                rpycpython.enable(False)
                if not is_allowed(got, want):
                    raise AssertionError('%s: %d levels, warm %d: %r and %d calls, not %r and %d' % (
                        name, depth, warm, got[0], len(got[1]), want[0], len(want[1])))
                refused += got[0] == 'RecursionError'
                right += got == want
    print('right %d refused %d' % (right, refused))


def check_in_a_worker(name, low):
    threading.stack_size(1 << 20)
    thread = threading.Thread(target=check, args=(name, low))
    thread.start()
    thread.join()


class StackRefusalsTest(unittest.TestCase):
    def test_programs_in_a_worker(self):
        for name in PROGRAMS:
            with self.subTest(name=name):
                done = subprocess.run([sys.executable, __file__, name, '', 'worker'], capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr[-300:])
                self.assertIn('right', done.stdout)

    def test_programs(self):
        for name in PROGRAMS:
            for megabytes in (1, 8):
                for low in ('', 'low'):
                    with self.subTest(name=name, megabytes=megabytes, low=low):
                        size = megabytes << 20
                        done = subprocess.run(
                            [sys.executable, __file__, name, low], capture_output=True, text=True,
                            preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_STACK, (size, resource.RLIM_INFINITY)))
                        self.assertEqual(done.returncode, 0, done.stderr[-300:])


if __name__ == '__main__':
    if len(sys.argv) == 3:
        check(*sys.argv[1:])
    elif len(sys.argv) == 4:
        check_in_a_worker(*sys.argv[1:3])
    else:
        rpycpython.enable(True)
        unittest.main()
