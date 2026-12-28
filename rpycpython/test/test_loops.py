import sys
import unittest

import rpycpython

ROUNDS = 6000


class Sevens(list):
    def __iter__(self):
        return iter([7, 7])


def emptied():
    items = [1, 2]
    items.clear()
    return items


def count(rounds, make):
    seen = 0
    for _ in range(rounds):
        for item in make():
            seen += 1
        else:
            seen += 1000
    return seen


def in_turn(rounds, kinds):
    out = 0
    for i in range(rounds):
        for item in kinds[i % len(kinds)]:
            out += 1
        else:
            out ^= i
    return out


def growing(rounds):
    out = 0
    for _ in range(rounds):
        items = []
        for item in items:
            out += 100
        items.append(3)
        for item in items:
            out += item
            if len(items) < 4:
                items.append(item + 1)
    return out


def shrinking(rounds):
    out = 0
    for _ in range(rounds):
        items = [1, 2, 3]
        for item in items:
            out += item
            items.clear()
    return out


def nested(rounds, rows):
    out = []
    for i in range(rounds):
        got = [cell for row in rows for cell in row]
    return got


def ranges(rounds, limits):
    out = 0
    for _ in range(rounds):
        for i in range(*limits):
            out ^= i + _
    return out


def kept_range(rounds, numbers):
    out = 0
    for _ in range(rounds):
        for i in numbers:
            out ^= i + _
    return out


def pairs_of(rounds, numbers):
    for _ in range(rounds):
        out = [(a, b) for a in numbers for b in numbers]
    return out


class LoopsTest(unittest.TestCase):
    def check(self, function, *args):
        rpycpython.enable(False)
        wanted = function(3, *args)
        many = function(ROUNDS, *args)
        rpycpython.enable(True)
        self.assertEqual(function(3, *args), wanted)
        self.assertEqual(function(ROUNDS, *args), many)

    def test_empty(self):
        for make in list, tuple, emptied, str, bytes, dict, set, bytearray, lambda: [], lambda: iter([]), Sevens:
            self.check(count, make)

    def test_a_place_with_many_kinds(self):
        kinds = [[], (), [1], '', 'ab', {}, {1: 2}, (3, 4), b'x', [], range(2), Sevens(), Sevens([1])]
        self.check(in_turn, kinds)

    def test_changes_in_the_loop(self):
        self.check(growing)
        self.check(shrinking)

    def test_rows(self):
        self.check(nested, [[], [1, 2], [], (), (3,), []])

    def test_ranges(self):
        for limits in [(0,), (1,), (3,), (5, 2), (5, 2, -1), (0, 9, 4), (True,), (1 << 62, (1 << 62) + 2), (1 << 70, (1 << 70) + 2),
                       (-(1 << 63), -(1 << 63) + 2), (0, 1 << 70, 1 << 69)]:
            self.check(ranges, limits)
            self.check(kept_range, range(*limits))

    def test_iterators_of_one_range(self):
        self.check(pairs_of, range(3))

    def test_references_of_a_range(self):
        limit = 1 << 40
        kept = range(limit, limit + 2)
        before = sys.getrefcount(kept), sys.getrefcount(limit)
        self.check(kept_range, kept)
        self.check(ranges, (limit, limit + 2))
        self.assertEqual((sys.getrefcount(kept), sys.getrefcount(limit)), before)

    def test_references(self):
        items = []
        before = sys.getrefcount(items)
        self.check(count, lambda: items)
        self.assertEqual(sys.getrefcount(items), before)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
