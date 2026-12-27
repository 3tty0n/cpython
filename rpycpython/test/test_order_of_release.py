import unittest

import rpycpython

COLD, HOT = 3, 3000
LOG = []


class O:
    def __init__(self, n):
        self.n = n

    def __del__(self):
        LOG.append(self.n)

    def __hash__(self):
        return self.n


class Pair:
    __slots__ = 'a', 'b'

    def __init__(self, a, b, fail=False):
        kept = O(9)
        self.a = a
        self.b = b
        if fail:
            raise ValueError

    def two(self, a, b):
        c = O(8)

    def __getitem__(self, key):
        found = O(7)
        return found

    def __setitem__(self, key, value):
        seen = O(6)
        key = value = None
        LOG.append(0)
        return O(5)

    def __enter__(self):
        return O(4)

    def __exit__(self, *exception):
        last = O(3)

    @property
    def item(self):
        made = O(10)
        return O(11)


def local_variables():
    a, b, c = O(1), O(2), O(3)


def arguments(a, b=None, *rest, key=None, **more):
    c = O(4)


def rebound(a, b):
    a = b = None
    LOG.append(0)


def fails(a):
    b = O(2)
    raise KeyError


def caught():
    c = O(3)
    try:
        fails(O(1))
    except KeyError:
        LOG.append(0)


def failed_constructor():
    try:
        Pair(O(1), O(2), fail=True)
    except ValueError:
        LOG.append(0)


def stored():
    pair = Pair(O(1), O(2))
    pair.a = O(3)
    pair[O(4)] = O(5)
    values = [O(12), O(13)]
    values[0] = O(14)
    named = {'a': O(15), 'b': O(16)}
    named['a'] = O(17)


def stored_in_a_dying_container():
    Pair(O(1), O(2))[O(3)] = O(4)
    Pair(O(1), O(2)).a = O(3)
    [O(1), O(2)][0] = O(3)
    {'a': O(1), 'b': O(2)}['a'] = O(3)


def unpacked():
    a, b = O(1), O(2)
    a, b = b, a
    (c, d), e = (O(3), O(4)), O(5)
    a, b = [O(6), O(7)]


def within():
    with Pair(O(1), O(2)) as x:
        y = O(5)


def values(fail=False):
    a, b = O(20), O(21)
    for n in range(3):
        LOG.append(-n)
        yield O(n)
    if fail:
        raise KeyError
    return O(22)


def through():
    c = O(23)
    found = yield from values()
    yield found


def number(value):
    return value.n % 2


def key(value):
    made = O(30 + value.n % 2)
    made.__class__ = Key
    return made


class Key(O):
    def __lt__(self, other):
        return self.n < other.n

    def __gt__(self, other):
        return self.n > other.n


def attempted(consumer):
    def consume():
        try:
            consumer(values(True))
        except KeyError:
            LOG.append(100)
    return consume


CONSUMERS = [list, tuple, set, any, all, lambda x: max(x, key=number), lambda x: min(x, key=number), lambda x: max(x, key=key),
             lambda x: min(x, key=key), lambda x: sorted(x, key=key), lambda x: next(x), lambda x: next(x, O(40)),
             lambda x: [].extend(x), lambda x: [None for _ in x], lambda x: ''.join(str(y.n) for y in x)]


def loop():
    for x in through():
        LOG.append(200)


def left_early():
    for x in through():
        if x.n == 1:
            break


CASES = [local_variables, caught, failed_constructor, stored, stored_in_a_dying_container, unpacked, within,
         lambda: arguments(O(1), O(2), O(3), key=O(5), more=O(6)), lambda: arguments(*(O(1), O(2), O(3))), lambda: arguments(O(1), key=O(2)),
         lambda: rebound(O(1), O(2)), lambda: Pair(O(1), O(2)).two(O(3), O(4)), lambda: Pair(O(1), O(2))[O(3)], lambda: Pair(O(1), O(2)).item,
         lambda: O(1) is O(2), lambda: O(1) == O(2), lambda: [O(1), O(2)][1], lambda: {'a': O(1), 'b': O(2)}['a'], lambda: isinstance(O(1), O),
         lambda: {'a': O(1)}.get('b', O(2)), lambda: {'a': O(1)}.get('a', O(2)), lambda: len([O(1), O(2)]), lambda: 'a' in {'a': O(1)},
         lambda: not O(1), lambda: O(1) is None, lambda: [O(1), O(2)].append(O(3)), lambda: [x for x in [O(1), O(2)]], lambda: (O(1), O(2)) and None]
CASES += [loop, left_early, lambda: sum(1 for x in [O(1), O(2)])]
CASES += [lambda consumer=consumer: consumer(values()) and None for consumer in CONSUMERS] + [attempted(consumer) for consumer in CONSUMERS]


def orders(case, n):
    found = []
    for _ in range(n):
        del LOG[:]
        case()
        found.append(LOG[:])
    return found


class OrderOfReleaseTest(unittest.TestCase):
    def test_references_die_in_the_order_of_the_host(self):
        for i, case in enumerate(CASES):
            rpycpython.enable(False)
            wanted = orders(case, HOT)[-1]
            rpycpython.enable(True)
            for n in COLD, HOT:
                for found in orders(case, n):
                    self.assertEqual(found, wanted, (i, case.__name__))


if __name__ == '__main__':
    unittest.main()
