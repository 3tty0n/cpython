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


@unittest.skipUnless(shutil.which('nm') and sys.platform == 'linux', 'finds the limit of the stack with nm')
class StackEndTest(unittest.TestCase):
    def test_every_place_can_be_refused(self):
        limit = stack_limit()
        if limit is None:
            self.skipTest('the library has no symbols')
        for _ in range(300):
            down(3, 5)
        work(2000)
        wanted = sum(i & 7 if i % 3 else -1 for i in range(5000)) + 3 * 201
        before = limit.value
        self.addCleanup(setattr, limit, 'value', before)
        for room in range(4096, 100000, 512):
            limit.value = room
            got = down(200, 5000)
            limit.value = before
            self.assertEqual(got, wanted, room)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
