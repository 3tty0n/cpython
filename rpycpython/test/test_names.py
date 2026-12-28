import builtins
import sys
import unittest

import rpycpython

PRELUDE = '''
import sys, types
def made(name):
    text = ''.join([name[:2], name[2:]])
    assert not sys._is_interned(text)
    return text
class Sub(str): pass
class Like:
    def __init__(self, name): self.name = name
    def __hash__(self): return hash(self.name)
    def __eq__(self, other): return other == self.name
def attempt(read):
    try: return read()
    except Exception as e: return type(e).__name__
def hot(read):
    for i in range(1500): out = attempt(read)
    return out
'''

GLOBALS = PRELUDE + '''
value = 1
def read(): return value
def size(): return len('ab')
def result():
    G = globals()
    out = [hot(read), hot(size)]
    def step(change, *reads):
        change()
        out.extend(hot(r) for r in reads or (read,))
    step(lambda: G.__setitem__(made('value'), 2))
    step(lambda: exec(compile('value = 3', 'x', 'exec'), G))
    step(lambda: G.update({made('value'): 4}))
    step(lambda: G.__ior__({made('value'): 6}))
    step(lambda: G.pop(made('value')))
    step(lambda: G.setdefault(made('value'), 7))
    step(lambda: G.__delitem__(made('value')))
    step(lambda: G.__setitem__(made('len'), lambda x: 70), size)
    step(lambda: G.__setitem__(made('len'), lambda x: 80), size)
    step(lambda: G.__delitem__(made('len')), size)
    return out
'''

MODULE = PRELUDE + '''
module = types.ModuleType('names_probe')
exec(compile('value = 1\\ndef read(): return value', 'm', 'exec'), module.__dict__)
def result():
    out = [hot(module.read)]
    setattr(module, made('value'), 2); out.append(hot(module.read))
    module.__dict__.update({made('value'): 3}); out.append(hot(module.read))
    names = module.__dict__
    names |= {made('value'): 4}; out.append(hot(module.read))
    delattr(module, made('value')); out.append(hot(module.read))
    return out
'''

SUBCLASS_KEY = PRELUDE + '''
value = 1
def read(): return value
def size(): return len('ab')
def result():
    G = globals()
    out = [hot(read), hot(size)]
    G[Sub('value')] = 2; out.append(hot(read))
    G[Sub('len')] = lambda x: 70; out.append(hot(size))
    del G[Sub('value')]; out.append(hot(read))
    return out
'''

EQUAL_KEY = PRELUDE + '''
value = 1
def read(): return value
def size(): return len('ab')
def result():
    G = globals()
    out = [hot(read), hot(size)]
    G[Like('value')] = 2; out.append(hot(read))
    G[Like('len')] = lambda x: 70; out.append(hot(size))
    del G[Like('value')]; out.append(hot(read))
    return out
'''

BUILTINS = PRELUDE + '''
own = {'__builtins__': None}
names = dict(vars(__builtins__) if isinstance(__builtins__, types.ModuleType) else __builtins__)
scope = {'__builtins__': names}
exec(compile('def read(): return word\\n', 'b', 'exec'), scope)
def result():
    names['word'] = 1
    out = [hot(scope['read'])]
    names[made('word')] = 2; out.append(hot(scope['read']))
    names[Sub('word')] = 3; out.append(hot(scope['read']))
    del names[made('word')]; out.append(hot(scope['read']))
    return out
'''

CLONED = PRELUDE + '''
scope = {'__builtins__': __builtins__}
exec(compile('def read(): return len\\n', 'c', 'exec'), scope)
def result():
    read = scope['read']
    out = []
    for fill in lambda d: scope.update(d), lambda d: scope.__ior__(d), lambda d: dict.__init__(scope, d):
        scope.clear()
        out.append(hot(read)('ab'))
        fill({'len': lambda x: 70})
        out.append(hot(read)('ab'))
    return out
'''

SCOPES = PRELUDE + '''
class Scope(dict): pass
code = compile('def read(): return value\\n', 's', 'exec')
def result():
    out = []
    for kind in dict, Scope:
        for k in range(40):
            scope = kind(value=k)
            exec(code, scope)
            out.append(hot(scope['read']) if k % 8 == 0 else scope['read']())
            scope[made('value')] = -k
            out.append(scope['read']())
    return out
'''

ATTRIBUTES = PRELUDE + '''
class Base:
    def method(self): return 1
    value = 'class'
class C(Base): pass
a, b = C(), C()
a.field = 1
b.field = 2
def reads(): return a.field, b.field, a.method(), a.value, C.value
def result():
    out = [hot(reads)]
    setattr(a, made('field'), 3); out.append(hot(reads))
    a.__dict__[made('field')] = 4; out.append(hot(reads))
    b.__dict__.update({made('field'): 5}); out.append(hot(reads))
    a.__dict__[made('method')] = lambda: 6; out.append(hot(reads))
    del a.__dict__[made('method')]; out.append(hot(reads))
    a.__dict__[Sub('value')] = 7; out.append(hot(reads))
    setattr(Base, made('value'), 8); out.append(hot(reads))
    setattr(Base, made('method'), lambda self: 9); out.append(hot(reads))
    setattr(C, Sub('value'), 10); out.append(hot(reads))
    b.__dict__[Like('field')] = 11; out.append(hot(reads))
    b.other = 12; out.append(hot(reads))
    return out
'''

KEYWORDS = PRELUDE + '''
def f(first, second=2, *, third=3, **rest): return first, second, third, sorted(rest.items())
def calls(): return f(1, third=4, fourth=5), f(second=1, first=2), f(**{made('first'): 1, made('third'): 2, made('other'): 3}), f(**{Sub('first'): 6, Sub('fifth'): 7})
def cells():
    free = 1
    def inner(): return free
    out = [inner()]
    free = 2
    out.append(inner())
    return out
def consumers(): return sum(i for i in (1, 2)), max((i for i in (1, 2)), **{made('key'): lambda x: -x}), sorted((i for i in (1, 2)), **{made('reverse'): True})
def result(): return [hot(calls), hot(cells), hot(consumers)]
'''


CODES = PRELUDE + '''
value = 1
other = 2
def f(): return value
def read(): return f()
def result():
    out = [hot(read)]
    f.__code__ = f.__code__.replace()
    out.append(hot(read))
    f.__code__ = f.__code__.replace(co_names=(made('other'),))
    out.append(hot(read))
    return out
'''


class NameTest(unittest.TestCase):
    def compare(self, text):
        found = []
        for on in False, True:
            rpycpython.enable(on)
            scope = {'__builtins__': builtins, '__name__': 'names_program'}
            exec(compile(text, 'program', 'exec'), scope)
            found.append(repr(scope['result']()))
        self.assertEqual(found[0], found[1])

    def test_global_written_with_a_string_not_interned(self):
        self.compare(GLOBALS)

    def test_module_dict(self):
        self.compare(MODULE)

    def test_key_of_a_subclass_of_str(self):
        self.compare(SUBCLASS_KEY)

    def test_key_that_only_compares_equal(self):
        self.compare(EQUAL_KEY)

    def test_builtins_dict(self):
        self.compare(BUILTINS)

    def test_cloned_into_an_empty_dict(self):
        self.compare(CLONED)

    def test_scope_dicts_that_die_and_dict_subclass(self):
        self.compare(SCOPES)

    def test_instance_and_class_attributes(self):
        self.compare(ATTRIBUTES)

    def test_keywords_cells_and_consumers(self):
        self.compare(KEYWORDS)

    def test_equal_code_objects(self):
        self.compare(CODES)


if __name__ == '__main__':
    rpycpython.enable(True)
    if 'eager' in sys.argv:
        rpycpython.set_param('threshold=30,function_threshold=40,trace_eagerness=5')
    unittest.main(argv=sys.argv[:1])
