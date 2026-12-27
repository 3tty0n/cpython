import ctypes
import gc
import os
import subprocess
import sys
import threading
import time
import unittest

import rpycpython


class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y

    def moved(self, by):
        return Point(self.x + by, self.y - by)


class Stop(Exception):
    pass


def numbers(n):
    for i in range(n):
        yield i * 3 % 7


def objects(n):
    point, seen = Point(0, 0), {}
    for i in range(n):
        point = point.moved(i % 5)
        seen[i % 13] = point.x + seen.get(i % 13, 0)
        if i % 97 == 0:
            time.sleep(0)
    return point.x, point.y, sorted(seen.items())


def mixed(n):
    total = 0
    for value in numbers(n):
        try:
            if value == 5:
                raise ValueError(value)
            total += len([value] * value) + value ** 2
        except ValueError as e:
            total ^= e.args[0]
    return total


def consumed(n):
    total = sum(numbers(n))
    for value in numbers(n):
        total += value & 3
        if total % 1009 == 0:
            time.sleep(0)
    shared = numbers(n)
    return total, sum(value for value in shared if value & 1), max(numbers(9), key=lambda value: -value), next(shared, None)


def depth(n):
    return 0 if n == 0 else 1 + depth(n - 1)


def changing(n):
    global offset
    total = 0
    for i in range(n):
        if i % 50 == 0:
            offset = 1
        total += i + offset
        Point.kind = 'point'
    return total


offset = 1
PROGRAMS = [(objects, 3000), (mixed, 4000), (consumed, 3000), (depth, 300), (changing, 2000)]


def in_threads(count, body):
    failures = []

    def run(which):
        try:
            body(which)
        except BaseException as e:
            failures.append(e)
    threads = [threading.Thread(target=run, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]


def alone(source):
    return subprocess.run([sys.executable, '-P', '-c', 'import rpycpython; rpycpython.enable(True)\n' + source],
                          capture_output=True, text=True, timeout=60)


class ThreadTest(unittest.TestCase):
    def setUp(self):
        rpycpython.enable(False)
        self.expected = [program(n) for program, n in PROGRAMS]
        rpycpython.enable(True)
        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, interval)

    def check(self, which):
        for i in range(12):
            program, n = PROGRAMS[(which + i) % len(PROGRAMS)]
            self.assertEqual(program(n), self.expected[(which + i) % len(PROGRAMS)])

    def test_same_results(self):
        for count in 1, 2, 8:
            in_threads(count, self.check)

    def test_compiled_in_a_worker(self):
        def body(which):
            time.sleep(0.05)
            before = rpycpython.stats()['guest_frames']
            self.check(which)
            self.assertGreater(rpycpython.stats()['guest_frames'], before)
        in_threads(1, body)

    def test_collections(self):
        def body(which):
            for i in range(20):
                self.check(which)
                gc.collect(0)
        in_threads(4, body)

    def test_function_changed_by_another_thread(self):
        def one(x, by=1):
            return x + by

        def other(x, by=1):
            return by + x

        def used(x, by=1):
            time.sleep(0)
            return one(x, by)
        codes, done = [one.__code__, other.__code__], []

        def body(which):
            if which == 0:
                try:
                    for i in range(3000):
                        one.__code__ = codes[i & 1]
                        one.__defaults__ = (1,)
                        used.__defaults__ = (1,)
                        time.sleep(0)
                finally:
                    done.append(1)
            while not done:
                self.assertEqual(sum(used(i) + one(i) for i in range(300)), 300 * 301)
        in_threads(4, body)

    def test_many_short_threads(self):
        for i in range(60):
            in_threads(3, lambda which: self.assertEqual(mixed(200), mixed(200)))

    def test_deep_recursion_on_a_small_stack(self):
        self.addCleanup(sys.setrecursionlimit, sys.getrecursionlimit())
        sys.setrecursionlimit(5000)
        size = threading.stack_size(256 * 1024)
        self.addCleanup(threading.stack_size, size)

        def body(which):
            for i in range(30):
                self.assertEqual(depth(200), 200)
                self.assertEqual(depth(900), 900)
                with self.assertRaises(RecursionError):
                    depth(10 ** 6)
        in_threads(3, body)

    def test_exception_from_another_thread(self):
        for i in range(20):
            ready, caught = threading.Event(), []

            def body():
                try:
                    ready.set()
                    while True:
                        mixed(50)
                except Stop:
                    caught.append(mixed(4000))
            thread = threading.Thread(target=body)
            thread.start()
            ready.wait()
            objects(500)
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread.ident), ctypes.py_object(Stop))
            thread.join()
            self.assertEqual(caught, [self.expected[1]])

    def test_fork_in_a_thread(self):
        def body(which):
            self.check(which)
            if which == 1:
                child = os.fork()
                if child == 0:
                    try:
                        gc.collect()
                        self.check(which)
                    except BaseException:
                        os._exit(1)
                    os._exit(0)
                self.assertEqual(os.waitpid(child, 0)[1], 0)
            self.check(which)
        in_threads(3, body)

    def test_daemon_threads_at_exit(self):
        for i in range(10):
            result = alone('''if True:
                import threading, time, sys
                sys.setswitchinterval(1e-6)
                def f(n):
                    total = 0
                    for i in range(n): total += len(str(i))
                    return total
                def forever():
                    while True: f(1000)
                for i in range(4): threading.Thread(target=forever, daemon=True).start()
                time.sleep(0.2)
                f(20000)
            ''')
            self.assertEqual((result.returncode, result.stderr), (0, ''))

    def test_frames_of_other_threads(self):
        done = []

        def look(which):
            if which == 0:
                try:
                    self.check(0)
                    self.check(0)
                finally:
                    done.append(1)
            while not done:
                for frame in sys._current_frames().values():
                    while frame is not None:
                        dict(frame.f_locals)
                        frame = frame.f_back
        in_threads(3, look)


if __name__ == '__main__':
    unittest.main()
