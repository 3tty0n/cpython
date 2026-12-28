import unittest

import rpycpython


class Holder:
    def __init__(self, value=1):
        self.value = value

    def __getitem__(self, i):
        return i

    def __setitem__(self, i, value):
        self.value = value

    def method(self, value=2):
        return value


def numbers(n):
    yield from range(n)


HOLDER, WORDS, BYTES = Holder(), 'some words', bytearray(4)
CASES = {
    'BINARY_OP': [lambda: 3 + 4, lambda: 1.5 * len(WORDS), lambda: [1, 2][-1], lambda: (1, 2)[len(WORDS) - 9], lambda: WORDS[2],
                  lambda: {'a': 1, 2: 3}['a'], lambda: HOLDER[4], lambda: BYTES[1], lambda: {1} | {2}],
    'STORE_SUBSCR': [lambda: store([1, 2]), lambda: store({1: 2}), lambda: store(BYTES), lambda: store(HOLDER)],
    'COMPARE_OP': [lambda: len(WORDS) == 10, lambda: 1.5 < len(WORDS), lambda: WORDS == 'other', lambda: HOLDER == HOLDER, lambda: (1,) == (2,)],
    'CONTAINS_OP': [lambda: 'a' in {'a': 1}, lambda: 3 in {3, len(WORDS)}, lambda: 3 in frozenset([3]), lambda: 's' in WORDS],
    'GET_ITER': [lambda: walk([1, 2]), lambda: walk((1, 2)), lambda: walk(range(3)), lambda: walk(numbers(3)), lambda: walk({1, 2}),
                 lambda: walk('ab'), lambda: walk(BYTES)],
    'CALL': [lambda: Holder(3).value, lambda: HOLDER.method(1), lambda: Holder.method(HOLDER, 1), lambda: len(WORDS), lambda: isinstance(3, int),
             lambda: {'a': 1}.get('a'), lambda: WORDS.upper(), lambda: next(numbers(2)), lambda: sum(numbers(3)), lambda: list(numbers(3)),
             lambda: type(HOLDER), lambda: getattr(HOLDER, 'value'), lambda: float(3), (lambda method: lambda: method(5))(HOLDER.method)],
}


def store(container):
    container[1] = 3
    return container if container is not HOLDER else container.value


def walk(items):
    for item in items:
        pass
    return item


class ChoiceTest(unittest.TestCase):
    def test_every_description_states_the_types_that_it_serves(self):
        for name, cases in CASES.items():
            for i, case in enumerate(cases):
                with self.subTest(name, case=i):
                    before = rpycpython.stats()['violations']
                    rpycpython.enable(False)
                    expected = case()
                    rpycpython.enable(True)
                    for _ in range(3000):
                        self.assertEqual(case(), expected)
                    self.assertEqual(rpycpython.stats()['violations'], before)


if __name__ == '__main__':
    unittest.main()
