import unittest

import rpycpython

COLD, HOT = 3, 6000


class Plain:
    pass


class Slotted:
    __slots__ = ()


class Always:
    def __eq__(self, other):
        LOG.append(type(other).__name__)
        return True


class Never:
    def __eq__(self, other):
        return NotImplemented

    def __ne__(self, other):
        return 'different'


class Fails:
    def __eq__(self, other):
        raise KeyError('compared')


class Late:
    pass


LOG = []
MARK = object()


def sides(rounds, x, y):
    out = []
    for i in range(rounds):
        try:
            found = x == y, x != y, y == x, y != x
        except KeyError as error:
            found = repr(error)
        if i < 2 or i > rounds - 3:
            out.append(found)
    return out


def with_none(rounds, x):
    out = []
    for i in range(rounds):
        try:
            found = x == None, x != None, None == x, None != x
        except KeyError as error:
            found = repr(error)
        if i < 2 or i > rounds - 3:
            out.append(found)
    return out


def in_turn(rounds, values):
    n = 0
    for i in range(rounds):
        x = values[i % len(values)]
        if x == None:
            n += 1
        if None != x:
            n += 1000
    return n


def branches(rounds, a, b):
    n = 0
    for i in range(rounds):
        x = a if i % 3 else b
        while x == None:
            n += 1
            x = a if a != None else b
            if n > i:
                break
    return n


def changed(rounds, change):
    late = Late()
    out = []
    for i in range(rounds):
        if i == rounds - 5:
            change()
        out.append(late == None)
    if '__eq__' in vars(Late):
        del Late.__eq__
    return out[:3], out[-8:], out.count(True)


class ComparisonsTest(unittest.TestCase):
    def check(self, function, *args):
        rpycpython.enable(False)
        del LOG[:]
        cold, hot, log = function(COLD * 4, *args), function(HOT, *args), len(LOG)
        rpycpython.enable(True)
        del LOG[:]
        self.assertEqual(function(COLD * 4, *args), cold)
        self.assertEqual(function(HOT, *args), hot)
        self.assertEqual(len(LOG), log)

    VALUES = [None, Plain(), Slotted(), MARK, Always(), Never(), 3, 2.5, 'text', (), [], NotImplemented, ..., True, Plain, len]

    def test_none(self):
        for value in self.VALUES + [Fails()]:
            with self.subTest(type(value).__name__):
                self.check(with_none, value)

    def test_both_sides(self):
        for x in self.VALUES[:8] + [Fails()]:
            for y in self.VALUES[:8]:
                with self.subTest(x=type(x).__name__, y=type(y).__name__):
                    self.check(sides, x, y)

    def test_many_types_at_one_place(self):
        self.check(in_turn, self.VALUES)
        self.check(in_turn, [None, Plain()])

    def test_branches(self):
        self.check(branches, None, Plain())
        self.check(branches, Plain(), None)

    def test_a_comparison_that_comes_later(self):
        self.check(changed, lambda: setattr(Late, '__eq__', lambda self, other: other is None))


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
