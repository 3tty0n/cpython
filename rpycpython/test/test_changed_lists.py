import unittest

import rpycpython

COLD, HOT = 3, 6000


def appended(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        for j in range(9):
            before, last = len(items), items[-1]
            items.append(i + j)
            out += len(items) * 7 + items[-1] * 3 + items[before] - last + items[0]
        out += sum([x for x in items])
    return out


def grows_for_ever(rounds, start):
    items = list(start)
    out = 0
    for i in range(rounds):
        size, first = len(items), items[0]
        items.append(i)
        out += len(items) - size + items[size] + items[-1] + items[0] - first
    return out, len(items), items[:3], items[-3:]


def popped(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        items.append(i)
        while len(items) > 1:
            size, last, first = len(items), items[-1], items[0]
            taken = items.pop()
            out += (taken == last) + size - len(items) + items[-1] + items[0] - first
        out += len(items)
    return out


def popped_first(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        while len(items) > 1:
            first, second = items[0], items[1]
            taken = items.pop(0)
            out += (taken == first) + (items[0] == second) * 2 + len(items)
    return out


def extended(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        for more in (i, i + 1), [], [i] * 20, (i,):
            size, last = len(items), items[-1]
            items.extend(more)
            out += len(items) - size + items[-1] * 2 - last + items[size - 1] + items[0]
        items.extend(items)
        out += len(items) + items[-1] + items[len(items) // 2]
    return out


def changed_in_its_own_loop(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        for x in items:
            out += x * 3 + len(items)
            if len(items) < 30:
                items.append(x + 1)
                items.extend((x, x + 2))
            elif x % 3 == 0:
                items.pop()
        out += items[-1]
    return out


def under_two_names(rounds, start):
    out = 0
    for i in range(rounds):
        items = list(start)
        same, holder = items, [items]
        size = len(items)
        same.append(i)
        out += len(items) - size + items[-1]
        holder[0].pop()
        out += len(items) * 5 + items[-1] + len(same)
        items.extend(same)
        out += len(holder[0]) + holder[0][-1]
    return out


def emptied_and_filled(rounds, start):
    out = 0
    items = []
    for i in range(rounds):
        out += len(items)
        items.append(i)
        out += items[0] + len(items)
        items.pop()
        out += len(items)
        try:
            out += items[-1]
        except IndexError:
            out += 1
        for x in items:
            out += 1000
        items.extend([i, i + 1])
        out += items[1]
        items.pop(0)
        items.pop()
    return out


class ChangedListsTest(unittest.TestCase):
    def test_each_loop(self):
        for function in (appended, grows_for_ever, popped, popped_first, extended, changed_in_its_own_loop, under_two_names, emptied_and_filled):
            for start in [1], [1, 2, 3], list(range(16)), list(range(17)):
                with self.subTest(function.__name__, start=start):
                    rpycpython.enable(False)
                    cold, hot = function(COLD, start), function(HOT // 4, start)
                    rpycpython.enable(True)
                    self.assertEqual(function(COLD, start), cold)
                    self.assertEqual(function(HOT // 4, start), hot)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
