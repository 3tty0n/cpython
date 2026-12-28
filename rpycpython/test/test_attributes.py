import sys
import unittest

import rpycpython

HOT = 3000

PRELUDE = '''
import sys, weakref
def attempt(read):
    try: return read()
    except Exception as e: return type(e).__name__, str(e)
def hot(read, change=None, n=%d):
    out = []
    last = object()
    for i in range(2 * n):
        if i == n and change: change()
        v = attempt(read)
        if v != last: out.append((i, v if isinstance(v, (int, str, tuple)) else type(v).__name__))
        last = v
    return out
''' % HOT

VALUE = PRELUDE + '''
class Base: x = 1
class C(Base): pass
def read(): return C.x
def replace(): Base.x = 2
def add(): C.x = 3
def delete(): del C.x
def rebase():
    class Other: x = 4
    C.__bases__ = (Other,)
def vanish(): del C.__bases__[0].x
def result():
    return [hot(read), hot(read, replace), hot(read, add), hot(read, delete), hot(read, rebase), hot(read, vanish)]
'''

METACLASS = PRELUDE + '''
class Meta(type): only = 'meta'
class C(metaclass=Meta): x = 'class'
def read(): return C.x
def only(): return C.only
def plain(): Meta.x = 'meta plain'
def data(): Meta.x = property(lambda cls: 'meta property')
def undo(): del Meta.x
def shadow(): C.only = 'own'
def getattribute(): Meta.__getattribute__ = lambda cls, name: 'hooked ' + name
def fallback():
    del Meta.__getattribute__
    Meta.__getattr__ = lambda cls, name: 'missing ' + name
def drop(): del C.x
def result():
    return [hot(read), hot(read, plain), hot(read, data), hot(read, undo), hot(only), hot(only, shadow), hot(read, getattribute),
            hot(read, fallback), hot(read, drop)]
'''

MUTABLE = PRELUDE + '''
class Color: pass
Color.RED = Color()
Color.RED.name = 'red'
class Holder:
    class Value: pass
    x = Value()
class Late: pass
class Meta(type): late = Late()
class Under(metaclass=Meta): late = 'class'
def under(): return Under.late
def setter():
    Late.__set__ = lambda self, obj, value: None
    Late.__get__ = lambda self, obj, kind: 'meta got'
def red(): return Color.RED
def held(): return Holder.x
def descriptor(): Color.__get__ = lambda self, obj, kind: 'got'
def valued(): Holder.Value.__get__ = lambda self, obj, kind: 'held got'
def result():
    return [hot(red), hot(red, descriptor), hot(held), hot(held, valued), hot(under), hot(under, setter)]
'''

KINDS = PRELUDE + '''
class C:
    def f(self, a=0): return a + 1
    @staticmethod
    def s(a): return a + 2
    @classmethod
    def c(cls, a): return a + 3
    @property
    def p(self): return 4
    none = None
    text = 'text'
def calls(): return C.f(None, 1), C.s(1), C.c(1), str.upper('a'), int.__add__(1, 2), dict.fromkeys('a')['a'], C.none, C.text
def values(): return C.f is C.__dict__['f'], str.upper is str.__dict__['upper'], type(C.p).__name__, C.c.__self__ is C
def names(): return C.__name__, C.__doc__, C.__module__, C.__class__.__name__, C.mro().__len__(), float.real.__name__
def missing(): return C.absent
def code(): C.f.__code__ = (lambda self, a=0: a + 10).__code__
def result():
    return [hot(calls), hot(calls, code), hot(values), hot(names), hot(missing)]
'''

MANY = PRELUDE + '''
def make(k):
    class C: x = k
    return C
classes = [make(k) for k in range(12)]
def result():
    out = []
    def read():
        total = 0
        for C in classes: total += C.x
        return total
    def change(): classes[5].x = 100
    out.append(hot(read, n=600))
    out.append(hot(read, change, n=600))
    for k in range(1500):
        out.append(make(k).x)
    return out
'''

COUNTS = PRELUDE + '''
marker = 'a value that only this program holds' * 2
other = 10 ** 30
class C:
    x = marker
    y = other
def result():
    before = [sys.getrefcount(v) for v in (marker, other, C)]
    for i in range(HOT):
        C.x, C.y
    pair = None
    for i in range(HOT):
        pair = C.x, C.y
    del pair
    after = [sys.getrefcount(v) for v in (marker, other, C)]
    return [b - a for a, b in zip(before, after)]
HOT = %d
''' % HOT

DEATH = PRELUDE + '''
import gc
log = []
class Note:
    def __init__(self, name): self.name = name
    def __del__(self): log.append(self.name)
class Meta(type):
    def __del__(cls): log.append('class')
def result():
    gc.disable()
    class C: pass
    C.x = Note('first')
    def read():
        return C.x.name
    def change():
        C.x = Note('second')
        log.append('changed')
    out = [hot(read, change), list(log)]
    del log[:]
    for i in range(HOT):
        class D: x = i
        ref = weakref.ref(D, lambda r: log.append('gone'))
        seen = D.x
        del D
        if i %% 500 == 0:
            gc.collect()
            out.append((seen, ref() is None, len(log)))
    gc.enable()
    return out
HOT = %d
''' % HOT


class AttributeTest(unittest.TestCase):
    def compare(self, text):
        found = []
        for on in False, True:
            rpycpython.enable(on)
            scope = {}
            exec(compile(text, 'program', 'exec'), scope)
            found.append(repr(scope['result']()))
        self.assertEqual(found[0], found[1])

    def test_value_changed(self):
        self.compare(VALUE)

    def test_metaclass(self):
        self.compare(METACLASS)

    def test_value_of_a_mutable_type(self):
        self.compare(MUTABLE)

    def test_kinds_of_value(self):
        self.compare(KINDS)

    def test_many_classes(self):
        self.compare(MANY)

    def test_reference_counts(self):
        self.compare(COUNTS)

    def test_order_of_death(self):
        self.compare(DEATH)


if __name__ == '__main__':
    rpycpython.enable(True)
    if 'eager' in sys.argv:
        rpycpython.set_param('threshold=30,function_threshold=40,trace_eagerness=5')
    unittest.main(argv=sys.argv[:1])
