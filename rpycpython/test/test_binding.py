import random
import sys
import unittest

import rpycpython

NAMES = 'abcdef'
VALUES = ['1', '2.5', '"text"', 'None', '[i]', '(i, 2)', 'i', 'i * 0.5', 'thing', 'str(i)']
HOT = 250


def signature(choice):
    positional = choice.randrange(4)
    keyword_only = choice.randrange(3)
    names = list(NAMES[:positional + keyword_only])
    defaults = choice.randrange(positional + 1)
    only = choice.randrange(positional + 1) if choice.random() < 0.2 else 0
    parts = []
    for i in range(positional):
        parts.append(names[i] + ('=%r' % (i * 10) if i >= positional - defaults else ''))
        if i == only - 1:
            parts.append('/')
    if choice.random() < 0.3:
        parts.append('*rest')
    elif keyword_only:
        parts.append('*')
    parts += [name + choice.choice(['', '=%r' % name]) for name in names[positional:]]
    if choice.random() < 0.3:
        parts.append('**more')
    shown = names + ['rest'] * ('*rest' in parts) + ['more'] * ('**more' in parts)
    return ', '.join(parts), shown, names[only:]


def arguments(choice, names):
    count = choice.randrange(5)
    parts = [choice.choice(VALUES) for _ in range(count)]
    if choice.random() < 0.3:
        parts = ['*(%s)' % ''.join(part + ', ' for part in parts)] + ['**{}'] * (choice.random() < 0.3)
    if choice.random() < 0.6:
        chosen = choice.sample(names + ['x', 'y'], choice.randrange(min(3, len(names) + 2) + 1))
        parts += ['%s=%s' % (name, choice.choice(VALUES)) for name in chosen]
    return ', '.join(parts)


def program(seed):
    choice = random.Random(seed)
    lines = ['class Thing: pass', 'thing = Thing()']
    calls = []
    for k in range(4):
        parameters, shown, names = signature(choice)
        body = '[%s]' % ', '.join(shown)
        lines.append('def f%d(%s): return %s' % (k, parameters, body))
        own = ', '.join(['self'] + ([parameters] if parameters else []))
        lines.append('class C%d:\n    def __init__(%s): self.v = %s\n    def m(%s): return %s' % (k, own, body, own, body))
        if parameters.startswith('*rest') and '/' not in parameters:
            lines.append('class D%d:\n    def m(%s): return %s' % (k, parameters, body.replace('rest', 'rest[1:]')))
            calls += ['D%d().m(%s)' % (k, arguments(choice, names)) for _ in range(2)]
        lines.append('o%d = C%d.__new__(C%d); b%d = o%d.m' % ((k,) * 5))
        for form in 'f%d(%s)', 'C%d(%s).v', 'o%d.m(%s)', 'b%d(%s)':
            calls += [form % (k, arguments(choice, names)) for _ in range(3)]
    lines.append('def run(call, i):')
    for n, call in enumerate(calls):
        lines.append('    if call == %d:\n        try: return %s\n        except TypeError as e: return str(e)' % (n, call))
    lines.append('def all_calls(n):\n    out = []\n    for call in range(%d):\n        for i in range(n): r = run(call, i)\n'
                 '        out.append(r)\n    return out' % len(calls))
    return '\n'.join(lines)


OPERATORS = '''
import sys
class Box:
    def __init__(self): self.d = {}
    def __getitem__(self, i):
        if i == 'bad': raise KeyError(i)
        return self.d.get(i, i)
    def __setitem__(self, i, v):
        if v is None: raise ValueError(i)
        self.d[i] = v
        return v
    @property
    def size(self): return len(self.d)
    @property
    def broken(self): raise AttributeError('broken')
class Fallback(Box):
    def __getattr__(self, name): return name
class Slow(Box):
    def __getitem__(self, i): return sys.intern('x' * (i % 5))
    @property
    def size(self): return [0 for _ in range(3)]
def attempt(f, *args):
    try: return f(*args)
    except Exception as e: return type(e).__name__, str(e)
def put(box, i, v): box[i] = v
def get(box, i): return box[i]
def size(box): return box.size
def broken(box): return box.broken
def all_calls(n):
    out = []
    for kind in Box, Fallback, Slow:
        box = kind()
        for i in range(n):
            v = i * 1.5
            box[i % 7] = v
            r = [box[i % 7], box[i % 9], box.size]
        out += [r, attempt(put, box, 3, None), attempt(get, box, 'bad'), attempt(broken, box), len(box.d)]
        for i in range(n):
            r = attempt(put, box, 3, None), attempt(get, box, 'bad') if kind is not Slow else 0, attempt(broken, box), attempt(size, box)
        out.append(r)
    return out
'''

CHANGES = '''
def f(a, b=2, *, key='k', other='o'): return a, b, key, other
def attempt(*args, **kw):
    try: return f(*args, **kw)
    except TypeError as e: return str(e)
def call(i): return f(i), f(i, other=i), f(*(i, 3))
def all_calls(n):
    out = [[call(i) for i in range(n)][-1]]
    f.__kwdefaults__['key'] = 'changed'
    out.append([call(i) for i in range(n)][-1])
    f.__defaults__ = (5,)
    out.append([call(i) for i in range(n)][-1])
    f.__kwdefaults__ = {'key': 1, 'other': 2}
    out.append([call(i) for i in range(n)][-1])
    del f.__kwdefaults__['key']
    for i in range(n):
        try: f(i, other=1)
        except TypeError as e: r = str(e)
    out.append(r)
    f.__kwdefaults__ = {'key': 'k', 'other': 'o'}
    f.__defaults__ = (2,)
    return out
'''

DEPTHS = '''
class Node:
    def __init__(self, depth): self.depth = depth
    @property
    def next(self): return self.depth - 1
    def __getitem__(self, i): return i + self.depth
    def __setitem__(self, i, v): self.depth = v
def named(a, *, b=1, **more): return a + b + len(more)
def down(node, limit):
    if node.depth >= limit: return 0
    node[0] = node.depth
    below = Node(node.depth + 1)
    return node.next + node[1] + named(1, b=2, c=3) + down(below, limit)
def shifted(k, limit): return shifted(k - 1, limit) if k else down(Node(0), limit)
def all_calls(n):
    out = []
    for k in range(120): out.append([shifted(k, limit) for limit in (3, 40, 90)])
    return out
'''

PACKED = '''
deaths = []
class Dying:
    def __del__(self): deaths.append(1)
class Rest(Dying):
    def __init__(self, *args): self.v = args
class Keywords(Dying):
    def __init__(self, **kw): self.v = kw
class Both(Dying):
    def __init__(self, *args, **kw): self.v = args, kw
class Bare(Dying):
    def __init__(*args): pass
def rest(a, b): return Rest(a, b)
def keywords(a, b): return Keywords(first=a, second=b)
def both(a, b): return Both(a, b, third=a)
def bare(a, b): return Bare(a, b)
'''

TWICE = '''
def take(*a): return 0
class Taking:
    def __init__(self, *a): pass
def rest(n):
    s = 0.0
    for i in range(n):
        x = i * 1.5
        take(x, x)
        s += x
    return s
def constructed(n):
    s = 0.0
    for i in range(n):
        x = i * 1.5
        Taking(x, x)
        s += x
    return s
'''

KINDS = ['s += Box(i).v', 's += box.item', 's += box[i]', 'box[i] = i', 's += named(i)', 's += named(i, b=2)', 's += named(*(i,))',
         's += len(rest(i, 2, c=3))', 's += box.m(i)', 's += len(str(i))']
STOPPED = '''
class Box:
    def __init__(self, v=1): self.v = v
    @property
    def item(self): return self.v
    def __getitem__(self, i): return i + self.v
    def __setitem__(self, i, v): self.v = v
    def m(self, i): return i + self.v
def named(a, *, b=1): return a + b
def rest(*a, **k): return a + tuple(k)
box = Box()
def loop(n):
    s = 0
    for i in range(n):
        %s
    return s, box.v
'''


class BindingTest(unittest.TestCase):
    def compare(self, text):
        found = []
        for on in False, True:
            rpycpython.enable(on)
            scope = {}
            exec(compile(text, 'program', 'exec'), scope)
            counted = [None, 10 ** 6, 'x', scope.get('thing')]
            before = [sys.getrefcount(value) for value in counted]
            shown = [scope['all_calls'](HOT) for _ in range(2)]
            text_of = [repr(part) for part in shown[1]]
            del shown
            after = [sys.getrefcount(value) for value in counted]
            found.append((text_of, [b - a for a, b in zip(before, after)][1:]))
        self.assertEqual([part.split(' at 0x')[0] for part in found[0][0]], [part.split(' at 0x')[0] for part in found[1][0]])
        self.assertEqual(found[0][1], found[1][1])

    def test_random_signatures(self):
        for seed in range(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 40):
            with self.subTest(seed=seed):
                self.compare(program(seed))

    def test_changed_defaults(self):
        self.compare(CHANGES)

    def test_calls_at_every_depth(self):
        self.compare(DEPTHS)

    def test_tracing_stops_at_every_place(self):
        rpycpython.enable(True)
        rpycpython.set_param('threshold=20,function_threshold=30,trace_eagerness=3')
        for kind in KINDS:
            found = set()
            for limit in range(10, 400):
                rpycpython.set_param('trace_limit=%d' % limit)
                scope = {}
                exec(STOPPED % kind, scope)
                found.add(scope['loop'](120))
            self.assertEqual(len(found), 1, kind)
        rpycpython.set_param('trace_limit=6000')

    def test_no_memory_while_arguments_are_packed(self):
        try:
            import _testcapi
        except ImportError:
            self.skipTest('_testcapi is missing')
        rpycpython.enable(True)
        scope = {}
        exec(PACKED, scope)
        deaths = scope['deaths']
        a, b = 'first', 'second'
        held = [((a, b), (a, b, a), {'first': a}) for _ in range(3000)]
        for name in 'rest', 'keywords', 'both', 'bare':
            make = scope[name]
            all(map(make, [a] * 20000, [b] * 20000))
            for n in range(12):
                for i in range(20):
                    held.append(((a, b), (a, b, a), {'first': a}))
                before, made, call = len(deaths), None, map(make, (a,), (b,))
                _testcapi.set_nomemory(n, n + 1)
                try:
                    made = next(call)
                except MemoryError:
                    pass
                finally:
                    _testcapi.remove_mem_hooks()
                returned = made is not None
                del made
                died = len(deaths) - before
                self.assertEqual(died, 1 if returned else min(died, 1), (name, n, returned))

    def test_a_number_given_twice_is_not_leaked(self):
        rpycpython.enable(True)
        scope = {}
        exec(TWICE, scope)
        for name in 'rest', 'constructed':
            scope[name](20000)
            before = sys.getallocatedblocks()
            scope[name](20000)
            self.assertLess(sys.getallocatedblocks() - before, 5000, name)

    def test_operators(self):
        self.compare(OPERATORS)


if __name__ == '__main__':
    rpycpython.enable(True)
    rpycpython.set_param('threshold=30,function_threshold=40,trace_eagerness=5')
    unittest.main(argv=sys.argv[:1])
