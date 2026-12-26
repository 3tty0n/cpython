import types
import unittest
import warnings

import rpycpython

ROUNDS = 90


def numbers(n=3):
    for i in range(n):
        yield i


def answers():
    got = yield 1
    got = yield got
    return got


def raises():
    yield 1
    raise KeyError('inside')


def stops():
    yield 1
    raise StopIteration(5)


def returns():
    return 9
    yield


async def coroutine():
    return 4


async def waits():
    return await steps()


@types.coroutine
def steps():
    got = yield 1
    return got


async def asynchronous():
    yield 1


class Items:
    def __init__(self, items):
        self.items = list(items)

    def __iter__(self):
        return self

    def __next__(self):
        if not self.items:
            raise StopIteration('end')
        return self.items.pop(0)


class OnlyIter:
    def __iter__(self):
        return numbers()


class OnlyItem:
    def __getitem__(self, i):
        if i > 2:
            raise IndexError
        return i


class NoIterator:
    __iter__ = None


class WrongIter:
    def __iter__(self):
        return 3


class OnlyNext:
    def __next__(self):
        return 1


def exhausted():
    g = numbers()
    list(g)
    return g


def closed():
    g = numbers()
    next(g)
    g.close()
    return g


def started():
    g = numbers()
    next(g)
    return g


def failed():
    g = raises()
    try:
        list(g)
    except KeyError:
        pass
    return g


def itself(consume):
    def body():
        yield 1
        yield consume(g)
    g = body()
    return g


def delegating():
    yield 0
    return (yield from answers())


def words():
    yield 'a'
    yield 'b'


def pairs():
    yield 'a', 1
    yield 'b', 2


def unhashable():
    yield []


KINDS = {function.__name__: function for function in [
    numbers, answers, raises, stops, returns, coroutine, waits, steps, asynchronous, OnlyIter, OnlyItem, NoIterator, WrongIter, OnlyNext,
    exhausted, closed, started, failed, delegating, words, pairs, unhashable]}
KINDS.update(
    expression=lambda: (i for i in range(3)), items=lambda: Items([1, 2]), list=lambda: [1, 2], tuple=lambda: (1, 2), range=lambda: range(3),
    iterator=lambda: iter([1, 2]), empty=lambda: iter(()), map=lambda: map(str, range(2)), dict=lambda: {'a': 1}, text=lambda: 'ab',
    none=lambda: None, number=lambda: 7, function=lambda: numbers, type=lambda: types.GeneratorType, awaited=lambda: coroutine().__await__(),
    asend=lambda: asynchronous().asend(None))


def loop(x):
    out = []
    for i in x:
        out.append(i)
    return out


def delegate(x):
    def outer():
        return (yield from x)
    g, out = outer(), []
    try:
        while True:
            out.append(next(g))
    except StopIteration as end:
        return out, end.value


def awaits(x):
    async def outer():
        return await x
    c, out = outer(), []
    try:
        while True:
            out.append(c.send(None))
    except StopIteration as end:
        return out, end.value
    finally:
        c.close()


def unpacks(x):
    first, *rest = x
    return first, rest


def comprehends(x):
    return [i for i in x], 1


def nested(x):
    return sum(1 for _ in x)


def extends(x):
    out = [0]
    out.extend(x)
    return out


CONSUMERS = {
    'next': lambda x: next(x), 'next with default': lambda x: next(x, 'default'), 'send None': lambda x: x.send(None),
    'send a value': lambda x: x.send(3), 'send twice': lambda x: (x.send(None), x.send(6)), 'throw': lambda x: x.throw(ValueError('thrown')),
    'close': lambda x: x.close(), '__next__': lambda x: x.__next__(), 'iter': lambda x: type(iter(x)).__name__,
    'sum': lambda x: sum(x), 'sum with start': lambda x: sum(x, 5), 'max': lambda x: max(x), 'max with default': lambda x: max(x, default=8),
    'min': lambda x: min(x), 'min with key': lambda x: min(x, key=str), 'any': lambda x: any(x), 'all': lambda x: all(x),
    'list': lambda x: list(x), 'tuple': lambda x: tuple(x), 'set': lambda x: sorted(set(x)), 'frozenset': lambda x: sorted(frozenset(x)),
    'dict': lambda x: dict(x), 'sorted': lambda x: sorted(x), 'sorted with key': lambda x: sorted(x, key=str), 'join': lambda x: '-'.join(x),
    'zip': lambda x: list(zip(x, 'xy')), 'enumerate': lambda x: list(enumerate(x)), 'map': lambda x: list(map(str, x)),
    'filter': lambda x: list(filter(None, x)), 'bytes': lambda x: bytes(x), 'in': lambda x: 2 in x, 'star': lambda x: (lambda *a: a)(*x),
    'for': loop, 'yield from': delegate, 'await': awaits, 'unpack': unpacks, 'comprehension': comprehends, 'nested': nested, 'extend': extends}


def attempt(consume, make):
    x = make()
    try:
        result = consume(x)
        found = type(result).__name__, repr(result)
    except BaseException as error:
        cause = error.__cause__
        found = type(error).__name__, str(error), type(cause).__name__, str(cause)
    after = []
    if isinstance(x, (types.GeneratorType, types.CoroutineType)):
        frame = getattr(x, 'gi_frame', None) or getattr(x, 'cr_frame', None)
        after = [frame is None, frame.f_lasti if frame else None]
    if hasattr(x, 'close') and not isinstance(x, type):
        x.close()
    return found, after


class IteratorKindsTest(unittest.TestCase):
    def check(self, consume, make):
        rpycpython.enable(False)
        wanted = attempt(consume, make)
        rpycpython.enable(True)

        def rounds(n):
            for i in range(n):
                got = attempt(consume, make)
                if got != wanted:
                    return i, got
        self.assertIsNone(rounds(ROUNDS), wanted)

    def test_each_consumer_with_each_kind(self):
        for name, consume in CONSUMERS.items():
            kinds = dict(KINDS, itself=lambda consume=consume: itself(consume))
            for kind, make in kinds.items():
                with self.subTest(consumer=name, kind=kind):
                    self.check(consume, make)

    def test_a_kind_after_generators(self):
        for name, consume in CONSUMERS.items():
            for kind, make in KINDS.items():
                with self.subTest(consumer=name, kind=kind):
                    rpycpython.enable(False)
                    wanted = [attempt(consume, m) for m in (numbers, make, words, make)]
                    rpycpython.enable(True)

                    def rounds(n):
                        for i in range(n):
                            for m, w in zip((numbers, make, words, make), wanted):
                                got = attempt(consume, m)
                                if got != w:
                                    return i, got, w
                    self.assertIsNone(rounds(ROUNDS))


if __name__ == '__main__':
    warnings.simplefilter('ignore')
    rpycpython.set_param('threshold=20,function_threshold=25,trace_eagerness=3')
    rpycpython.enable(True)
    unittest.main()
