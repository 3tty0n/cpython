import concurrent.futures
import dis
import glob
import json
import os
import re
import subprocess
import sys

import rpycpython

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = 'threshold=1039,function_threshold=1619,trace_eagerness=200,trace_limit=6000'
SETUP = '''
import sys
class Stop(Exception): pass
class Box:
    tag = 0
    __slots__ = ('v', 'w', '__dict__')
    def __init__(self, v=1, w=2): self.v = v; self.w = w; self.own = v
    @property
    def item(self): return self.v + self.tag
    @property
    def picky(self):
        if self.v is None: raise Stop
        return self.v
    def __getitem__(self, i): return (i, self.v)
    def __setitem__(self, i, v): self.v = v
    def m(self, i): return i, self.tag
    def fail(self, i):
        if i is None: raise Stop
        return i
class Plain: pass
class Never:
    def __bool__(self): return False
G, H = 1, 2
def exact(a): return a, G
def defaults(a, b=3): return a, b
def named(a, *, b=1): return a, b
def rest(*a, **k): return a, sorted(k)
def nested(a):
    def inner(): return a
    return inner()
def look(): return len(sys._getframe(1).f_locals)
def change(i):
    globals()['G'] = i
    Box.tag = i
    defaults.__defaults__ = (i,)
    named.__kwdefaults__ = {'b': i}
def count(n):
    i = 0
    while i < n: yield i; i += 1
def outer(n): r = yield from count(n); yield r
def fresh(l):
    for y in l:
        y = [y]
        if y: yield y
def stopping(n):
    yield n
    if n > 2: raise Stop
    return n
def keeps(n):
    try: yield n; yield n + 1
    finally: keeps.log = n
def under(n):
    try: 1 / 0
    except ZeroDivisionError: yield repr(sys.exception()); yield n
def takes(n):
    while True: n = (yield n) or 0
def tail(f):
    try: return f()
    except Exception as e:
        t = e.__traceback__; r = [type(e).__name__]
        while t: r.append((t.tb_frame.f_code.co_name, t.tb_lineno - t.tb_frame.f_code.co_firstlineno)); t = t.tb_next
        return r
def loop(g):
    s = 0
    for a in g: s = (a, s) if s == 0 else a
    return s
box, plain, never, pair, items = Box(), Plain(), Never(), (1, 2), [1, 2, 3]
table, group, text = {1: 'one', 'x': 2, 2.5: 3}, {1, 'x'}, 'text'
values = [1] * 7 + [2.5, 'x', None, (3, 4), box, 2 ** 70, True, never, [5]]
'''
STATEMENTS = {
    'arithmetic': 's = (x + i, x * 3, x - 1, x / 2, x // 1, x % 3, x & 1, x | 1, x ^ 2, x << 1, x >> 1)',
    'negative': 's = (-x, not x)', 'compare': 's = (x < 2, x == 1, x != 1, x is None, x is not box, x == plain, plain == plain)',
    'truth': 's = 1 if x else 2\n            s = (s, 1 if text else 2, 1 if items else 2, 1 if plain else 2, 1 if never else 2)',
    'none': 's = 1 if x is None else 2\n            if x is not None: s = 3', 'while': 'k = 3\n            while k: k -= 1\n            s = k',
    'names': 's = (G, H, len, Box.tag)', 'attribute': 's = (box.v, box.own, box.tag, box.m)', 'missing': 's = x.own',
    'store': 'box.v = x; box.own = i; plain.q = x; s = box.w', 'method': 's = box.m(x)', 'property': 's = box.item',
    'picky': 'box.v = x; s = box.picky', 'subscript': 's = (items[1], pair[-1], table[1], text[2])', 'lookup': 's = table[x]',
    'store_item': 'items[1] = x; table[1] = x; table[i % 5] = i; s = len(table)', 'get_item': 's = box[i]', 'set_item': 'box[i] = x; s = box.v',
    'contains': 's = (x in table, x in group, x not in group)', 'unpack': 'a, b = pair\n            c, d = x\n            s = (a, d)',
    'displays': 's = ([x, i], (x, i), {}, [], (x,))', 'loops': 's = 0\n            for a in items: s = a\n            for a in range(3): s = a\n'
    '            for a in pair: s = (s, a)', 'comprehension': 's = [a for a in items if a]', 'builtins': 's = (len(items), isinstance(x, int),'
    ' isinstance(x, (str, float)), type(x), table.get(1), table.get(x, 5))', 'append': 'l = []; l.append(x); s = l', 'constructor': 's = Box(x).w',
    'constructor_named': 's = Box(w=x).w', 'exact': 's = exact(x)', 'defaults': 's = (defaults(x), defaults(x, 1), defaults(b=x, a=1))',
    'named': 's = (named(x), named(x, b=i))', 'wrong': 's = named(x, x)', 'rest': 's = (rest(), rest(x, i), rest(x, c=i))',
    'star': 's = (exact(*(x,)), rest(*pair, **{}), rest(*pair, **{"z": 1}))', 'closure': 's = nested(x)', 'fail': 's = box.fail(x)',
    'unbound': 'if i % 3 == 0: del k\n            s = k', 'swap': 'a, b = i, x\n            a, b = b, a\n            a = b = x\n            s = (a, b)',
    'gen_for': 's = 0\n            for a in count(4): s += a', 'gen_nested': 's = 0\n            for a in outer(3): s = (a, 1)',
    'gen_fresh': 's = 0\n            for a in fresh(items): s = a', 'gen_skip': 'g = fresh(items); s = []\n            for a in g: next(g, 0); s.append(a)',
    'gen_next': 'g = count(2); s = (next(g), next(g, 7), next(g, 7), next(g, 7))', 'gen_stop': 'g = count(0); s = next(g)',
    'gen_raise': 's = tail(lambda: loop(stopping(i % 5)))', 'gen_sum': 's = (sum(a for a in items), sum(count(5)), tail(lambda: sum(stopping(i % 5))))',
    'gen_mixed_sum': 's = tail(lambda: sum(a for a in (1, x, 2)))', 'gen_max': 's = (max(a for a in items), min(count(3)), tail(lambda: max(a for a in (1, x))))',
    'gen_any': 's = (any(a for a in values), all(a for a in items), any(count(1)))', 'gen_list': 's = (list(count(3)), tuple(fresh(pair)), set(count(3)))',
    'gen_join': 's = ("-".join(str(a) for a in items), tail(lambda: "".join(a for a in ("a", x))))', 'gen_extend': 's = []; s.extend(fresh(items)); s = s[-1]',
    'gen_sorted': 's = (sorted(-a for a in items), sorted(items, key=lambda a: -a), sorted((a for a in items), key=lambda a: a % 2))',
    'gen_keyword': 's = (max(count(i % 3), default=9), max(count(3), key=lambda a: -a), sum(count(3), start=x) if type(x) is int else 0)',
    'gen_close': 'g = keeps(i)\n            next(g); g.close(); s = (keeps.log, g.gi_frame)', 'gen_drop': 'g = keeps(i)\n            next(g); g = None; s = keeps.log',
    'gen_break': 's = 0\n            for a in keeps(i): break\n            s = a', 'gen_handled': 's = (list(under(i)), repr(sys.exception()))',
    'gen_send': 'g = takes(i); next(g); s = (g.send(x), next(g), g.gi_running, g.gi_suspended)', 'gen_throw': 'g = takes(i); next(g); s = tail(lambda: g.throw(Stop))',
    'gen_both': 'g = count(6); s = 0\n            for a in g: s = (a, sum(b for b in (next(g, 0), a)))',
    'gen_expression': 's = 0\n            for a in (b + i for b in items if b > 1): s = a', 'gen_kept': 'g = count(3); s = (sum(g), sum(g), g.gi_frame)',
    'loops_over_nothing': 's = l = []\n            for a in l: s = a\n            l.append(x)\n            for a in l: s = (s, a)',
    'plain_functions': 'l = [i]; l.extend(items); k = abs(i - 0.5); s = (text.replace("t", "u"), text.find("x"), "-".join([text, text]), l.pop(), l.pop(0), abs(x), k)',
    'slots': 'n = i + 2 ** 65; s = (~n, -n, n + n, n >> 3, text[1:], items[:2], b"ab"[1], text + text, items * 2, [*range(2)], float(i), list(pair))',
    'iterators': 's = 0\n            for a in iter(items): s = (s, a)\n            for a in reversed(items): s = a\n            for a in text: s = a\n            for a in {i, 7}: s = a',
    'chain': 's = 0 < i < 5', 'look': 's = look()', 'raises': 'raise Stop'}
LOOPS = '''
def step(i):
    x = values[i %% len(values)]
    %(statement)s
    return s
def plainly(n):
    s = k = 0
    for i in range(n):
        %(body)s
    return repr(s)
def guarded(n):
    out = []
    for i in range(n):
        s = k = 0
        x = values[i %% len(values)]
        try:
            %(statement)s
        except Exception as e: s = type(e).__name__
        out.append(s)
    return repr(out)
def changed(n):
    out = []
    for i in range(n):
        s = k = 0
        x = values[i %% len(values)]
        if i %% 19 == 18: change(i)
        try:
            %(statement)s
        except Exception as e: s = type(e).__name__
        if i %% 23 == 22: look()
        out.append((s, G))
    return repr(out)
'''


def program(name):
    statement = STATEMENTS[name]
    body = 'x = 1\n        ' + ('try: %s\n        except Exception: s = 0' % statement if '\n' not in statement and 'raise' in statement else
                                statement.replace('\n    ', '\n')) if name not in ('missing', 'unpack', 'wrong', 'unbound', 'gen_stop') else 's = i'
    text = LOOPS.replace('def step(i):\n    x = values[i %% len(values)]\n    %(statement)s\n    return s\n', '') % dict(statement=statement, body=body)
    return compile(SETUP + text, name, 'exec')


def run(code, on):
    rpycpython.enable(False)
    scope = {}
    exec(code, scope)
    rpycpython.enable(on)
    out = [re.sub(' at 0x[0-9a-f]+', '', scope[kind](n)) for kind, n in (('plainly', 60), ('guarded', 80), ('changed', 100))]
    rpycpython.enable(False)
    return out


def check(name, limits):
    code = program(name)
    expected = run(code, False)
    for limit in limits:
        rpycpython.set_param('threshold=9,function_threshold=11,trace_eagerness=2,trace_limit=%d' % limit)
        found = run(code, True)
        if found != expected:
            print(name, 'differs with a limit of', limit)
            print([(a[:300], b[:300]) for a, b in zip(expected, found) if a != b][0])
            return 1
    return 0


def opcodes_of(code):
    names = {i.opname for i in dis.get_instructions(code)}
    for constant in code.co_consts:
        if hasattr(constant, 'co_code'):
            names |= opcodes_of(constant)
    return names


def described():
    names = set()
    for path in glob.glob(os.path.join(HERE, '..', 'described', '*.py')):
        with open(path, encoding='utf-8') as source:
            for line in re.findall(r'@describes\((.*?)(?:, of=.*?)?\)', source.read(), re.S):
                names |= set(re.findall(r"'(\w+)'", line))
    return names


def main(jobs, longest):
    covered = set().union(*[opcodes_of(program(name)) for name in STATEMENTS])
    missing = described() - covered
    print('described and not in any program:', *sorted(missing) or ['none'])
    failed = len(missing)

    def one(name):
        child = subprocess.run([sys.executable, os.path.abspath(__file__), name, longest], capture_output=True, text=True)
        return name, child.returncode, (child.stdout + child.stderr)[-1500:]
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for name, code, text in pool.map(one, STATEMENTS):
            if code:
                failed += 1
                print('FAILED', name, code, text)
    print(len(STATEMENTS), 'programs,', failed, 'failures')
    return failed != 0


if __name__ == '__main__':
    if sys.argv[1] in STATEMENTS:
        sys.exit(check(sys.argv[1], range(8, int(sys.argv[2]))))
    sys.exit(main(int(sys.argv[1]), sys.argv[2]))
