import ctypes
import os
import shutil
import subprocess
import sys
import unittest

import rpycpython


def stack_words():
    with open('/proc/self/maps') as maps:
        base = min(int(line.split('-')[0], 16) for line in maps if line.rstrip().endswith(os.path.realpath(rpycpython.__file__)))
    names = subprocess.run(['nm', rpycpython.__file__], capture_output=True, text=True).stdout.splitlines()
    place = [int(line.split()[0], 16) for line in names if line.endswith(' rpy_stacktoobig')]
    if not place:
        return None
    limit = base + place[0] + ctypes.sizeof(ctypes.c_void_p)
    return ctypes.c_long.from_address(limit), ctypes.c_byte.from_address(limit + ctypes.sizeof(ctypes.c_long))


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
        words = stack_words()
        if words is None:
            self.skipTest('the library has no symbols')
        limit, may_refuse = words
        self.assertEqual(may_refuse.value, 1)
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
            self.assertEqual(may_refuse.value, 1, room)

    def test_monitoring_starts_where_the_stack_is_refused(self):
        words = stack_words()
        if words is None:
            self.skipTest('the library has no symbols')
        limit, may_refuse = words
        monitoring = sys.monitoring
        monitoring.use_tool_id(3, 'test')
        self.addCleanup(monitoring.free_tool_id, 3)
        seen = []
        monitoring.register_callback(3, monitoring.events.LINE, lambda code, line: seen.append(line))
        self.addCleanup(monitoring.register_callback, 3, monitoring.events.LINE, None)

        def switching(n):
            total = 0
            for i in range(n):
                if i == n // 3:
                    monitoring.set_events(3, monitoring.events.LINE)
                if i == n // 2:
                    monitoring.set_events(3, 0)
                total += i & 7 if i % 3 else -1
            return total

        def deep(depth, n):
            return (deep(depth - 1, n) if depth else switching(n)) + 1
        for _ in range(300):
            deep(3, 9)
        switching(3000)
        wanted = sum(i & 7 if i % 3 else -1 for i in range(600)) + 201
        before = limit.value
        self.addCleanup(setattr, limit, 'value', before)
        for room in range(4096, 60000, 512):
            del seen[:]
            limit.value = room
            got = deep(200, 600)
            limit.value = before
            self.assertEqual(got, wanted, room)
            self.assertGreater(len(seen), 100, room)
            self.assertEqual(may_refuse.value, 1, room)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
