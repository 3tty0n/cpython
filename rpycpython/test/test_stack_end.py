import ctypes
import os
import shutil
import subprocess
import sys
import unittest

import rpycpython


def stack_limit():
    with open('/proc/self/maps') as maps:
        base = min(int(line.split('-')[0], 16) for line in maps if line.rstrip().endswith(os.path.realpath(rpycpython.__file__)))
    names = subprocess.run(['nm', rpycpython.__file__], capture_output=True, text=True).stdout.splitlines()
    place = [int(line.split()[0], 16) for line in names if line.endswith(' rpy_stacktoobig')]
    return ctypes.c_long.from_address(base + place[0] + ctypes.sizeof(ctypes.c_void_p)) if place else None


def work(n):
    total = 0
    for i in range(n):
        if i % 3:
            total += i & 7
        else:
            total -= 1
    return total


def down(depth, n):
    s = 0
    for j in range(3):
        s += j
    return (down(depth - 1, n) if depth else work(n)) + s


def down_by_next(depth, n):
    return next(down_by_next(depth - 1, n) if depth else work(n) for _ in range(1)) + 1


def down_by_consumer(depth, n):
    return max(down_by_consumer(depth - 1, n) if depth else work(n) for _ in range(1)) + 1


def down_by_loop(depth, n):
    for x in (down_by_loop(depth - 1, n) if depth else work(n) for _ in range(1)):
        return x + 1


def delegate(depth, n):
    if depth:
        yield (yield from delegate(depth - 1, n)) or 1
    else:
        yield work(n)


def down_by_delegation(depth, n):
    return sum(delegate(depth, n)) + 1


def down_by_key(depth, n):
    seen = []
    sorted([0], key=lambda x: seen.append(down_by_key(depth - 1, n) if depth else work(n)))
    return seen[0] + 1


@unittest.skipUnless(shutil.which('nm') and sys.platform == 'linux', 'finds the limit of the stack with nm')
class StackEndTest(unittest.TestCase):
    def refuse_everywhere(self, function, depth):
        limit = stack_limit()
        if limit is None:
            self.skipTest('the library has no symbols')
        for _ in range(300):
            function(3, 5)
        work(2000)
        rpycpython.enable(False)
        wanted = function(depth, 5000)
        rpycpython.enable(True)
        before = limit.value
        self.addCleanup(setattr, limit, 'value', before)
        for room in range(4096, 100000, 512):
            limit.value = room
            got = function(depth, 5000)
            limit.value = before
            self.assertEqual(got, wanted, room)

    def test_every_place_can_be_refused(self):
        self.refuse_everywhere(down, 200)

    def test_generators_can_be_refused(self):
        for function in down_by_next, down_by_consumer, down_by_loop, down_by_delegation, down_by_key:
            with self.subTest(function=function.__name__):
                self.refuse_everywhere(function, 100)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
