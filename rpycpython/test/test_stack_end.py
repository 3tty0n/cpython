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


SOURCE = """
def down(depth, plain):
    s = 0
    for j in range(3):
        if (depth + j) % 7 == 3:
            s += 5
        elif depth & 1:
            s -= j
        else:
            s += 1
    if depth and not plain:
        s += down(depth - 1, plain)
    for j in range(4):
        if depth % 5 == j:
            s += depth
        elif depth % 3 == j:
            s -= 1
    return s
"""


WALK = """
def walk(depth, seen):
    seen[0] += 1
    total = depth
    n = 0
    while n < 11:
        n += 1
        total += n
    if depth:
        total += walk(depth - 1, seen)
    for i in (1, 2, 3, 4, 5, 6, 7):
        total += i
    return total
"""


def fresh_walk():
    scope = {}
    exec(WALK, scope)
    for i in range(300):
        scope['walk'](i % 6, [0])
    return scope['walk']


def fresh():
    scope = {}
    exec(SOURCE, scope)
    for i in range(300):
        scope['down'](i % 6, False)
    return scope['down']


@unittest.skipUnless(shutil.which('nm') and sys.platform == 'linux', 'finds the limit of the stack with nm')
class StackEndTest(unittest.TestCase):
    def test_every_place_can_be_refused(self):
        words = stack_words()
        if words is None:
            self.skipTest('the library has no symbols')
        limit, may_refuse = words
        self.assertEqual(may_refuse.value, 1)
        scope = {}
        exec(SOURCE, scope)
        wanted = sum(scope['down'](depth, True) for depth in range(201))
        before = limit.value
        self.addCleanup(setattr, limit, 'value', before)
        handed_over = rpycpython.stats()['handed_over']
        for i, room in enumerate(range(256, 60000, 128)):
            if i % 8 == 0:
                down = fresh()
            limit.value = room
            got = down(200, False)
            limit.value = before
            self.assertEqual(got, wanted, room)
            self.assertEqual(may_refuse.value, 1, room)
        self.assertGreater(rpycpython.stats()['handed_over'], handed_over + 10)

    def test_a_refused_loop_does_not_start_its_function_again(self):
        words = stack_words()
        if words is None:
            self.skipTest('the library has no symbols')
        limit, may_refuse = words
        before = limit.value
        self.addCleanup(setattr, limit, 'value', before)
        wanted = sum(range(61)) + 61 * (66 + 28)
        for i, room in enumerate(range(256, 40000, 80)):
            if i % 8 == 0:
                walk = fresh_walk()
            seen = [0]
            limit.value = room
            got = walk(60, seen)
            limit.value = before
            self.assertEqual((got, seen[0]), (wanted, 61), room)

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
        for room in range(256, 60000, 256):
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
