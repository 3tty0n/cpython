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
        self.check(count, lambda turn=iter(kinds * 100000): next(turn))

    def test_changes_in_the_loop(self):
        self.check(growing)
        self.check(shrinking)

    def test_rows(self):
        self.check(nested, [[], [1, 2], [], (), (3,), []])

    def test_references(self):
        items = []
        before = sys.getrefcount(items)
        self.check(count, lambda: items)
        self.assertEqual(sys.getrefcount(items), before)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
