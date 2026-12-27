import ctypes
import os
import shutil
import subprocess
import sys
import unittest

import rpycpython


WORD = ctypes.sizeof(ctypes.c_long)


class Limit:
    def __init__(self, *addresses):
        self.words = [ctypes.c_long.from_address(address) for address in addresses]

    @property
    def value(self):
        return self.words[0].value

    @value.setter
    def value(self, room):
        for word in self.words:
            word.value = room


def stack_words():
    with open('/proc/self/maps') as maps:
        base = min(int(line.split('-')[0], 16) for line in maps if line.rstrip().endswith(os.path.realpath(rpycpython.__file__)))
    names = subprocess.run(['nm', '-S', rpycpython.__file__], capture_output=True, text=True).stdout.splitlines()
    place = [line.split() for line in names if line.endswith(' rpy_stacktoobig')]
    if not place:
        return None
    start, size = base + int(place[0][0], 16), int(place[0][1], 16)
    of_compiled_code = [start + 4 * WORD] if size > 4 * WORD else []
    return Limit(start + WORD, *of_compiled_code), ctypes.c_byte.from_address(start + 2 * WORD)


def work(n):
    total = 0
    for i in range(n):
        if i % 3:
            total += i & 7
        else:
            total -= 1
    return total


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


def fresh():
    scope = {}
    exec(SOURCE, scope)
    for i in range(300):
        scope['down'](i % 6, False)
    return scope['down']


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
        words = stack_words()
        if words is None:
            self.skipTest('the library has no symbols')
        limit, may_refuse = words
        self.assertEqual(may_refuse.value, 1)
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
        for room in range(256, 60000, 256):
            del seen[:]
            limit.value = room
            got = deep(200, 600)
            limit.value = before
            self.assertEqual(got, wanted, room)
            self.assertGreater(len(seen), 100, room)
            self.assertEqual(may_refuse.value, 1, room)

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

    def test_generators_can_be_refused(self):
        for function in down_by_next, down_by_consumer, down_by_loop, down_by_delegation, down_by_key:
            with self.subTest(function=function.__name__):
                self.refuse_everywhere(function, 100)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
