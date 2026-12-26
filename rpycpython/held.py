from rpython.rlib import jit

from rpycpython.host import layout
from rpycpython.options import described
from rpycpython.raw import load_frame, store_frame

EMPTY = 1
HOLDS_VALUES = bool(described)


class Value(object):
    pass


class Fresh(Value):
    def box(self, owners):
        raise NotImplementedError


class Ref(Value):
    _immutable_fields_ = ['word', 'content', 'local']

    def __init__(self, word, content=None, local=-1):
        self.word = word
        self.content = content
        self.local = local


class Held(object):
    if HOLDS_VALUES:
        _virtualizable_ = ['values[*]', 'depth', 'touched']
    _immutable_fields_ = ['values', 'locals', 'frame', 'globals', 'builtins', 'unseen']

    def __init__(self, frame, size, locals, globals, builtins, unseen):
        self = jit.hint(self, access_directly=True, fresh_virtualizable=True)
        self.values = [None] * size
        self.depth = self.locals = locals
        self.touched = False
        self.frame = frame
        self.globals = globals
        self.builtins = builtins
        self.unseen = unseen

    def sync(self):
        if HOLDS_VALUES:
            self.depth = jit.promote((load_frame(self.frame, layout['STACK_POINTER']) - self.frame >> 3) - layout['SLOTS'])

    def load(self, i):
        return load_frame(self.frame, layout['SLOTS'] + i)

    def store(self, i, word):
        store_frame(self.frame, layout['SLOTS'] + i, word)

    def set(self, i, value):
        assert i >= 0
        self.values[i] = value
        self.touched = True

    def peek(self, n):
        i = self.depth - n
        assert i >= 0
        value = self.values[i]
        return Ref(self.load(i)) if value is None else value

    def put(self, n, value):
        if isinstance(value, Ref):
            self.store(self.depth - n, value.word)
        self.set(self.depth - n, value)

    def pop(self):
        value = self.peek(1)
        self.set(self.depth - 1, None)
        self.depth -= 1
        return value

    def push(self, value):
        self.depth += 1
        self.put(1, value)

    def local(self, i):
        assert i >= 0
        value = self.values[i]
        return Ref(self.load(i), None, i) if value is None else value

    def local_word(self, i):
        assert i >= 0
        return EMPTY if isinstance(self.values[i], Fresh) else self.load(i)

    def set_local(self, i, value):
        if isinstance(value, Ref):
            self.store(i, value.word)
            value = Ref(value.word, value.content, i) if value.content is not None else None
        self.set(i, value)

    def learn(self, ref, content):
        if ref.local >= 0:
            self.set(ref.local, Ref(ref.word, content, ref.local))

    @jit.unroll_safe
    def box(self, value):
        owners = 0
        for i in range(self.depth):
            if self.values[i] is value:
                owners += 1
        word = value.box(owners)
        for i in range(self.depth):
            if self.values[i] is value:
                self.store(i, word)
                self.values[i] = Ref(word, value, i)

    def boxed(self, n):
        value = self.peek(n)
        if isinstance(value, Fresh):
            self.box(value)
            value = self.peek(n)
        assert isinstance(value, Ref)
        return value.word

    @jit.unroll_safe
    def settle(self, n):
        value = self.peek(n)
        if isinstance(value, Fresh):
            for i in range(self.depth):
                if i != self.depth - n and self.values[i] is value:
                    self.box(value)
                    return

    def complete(self):
        self.write_out(self.depth, True)

    def expose(self):
        self.write_out(self.locals, not self.unseen)

    @jit.unroll_safe
    def forget_words(self, first):
        assert first >= 0
        for i in range(first, self.depth):
            if isinstance(self.values[i], Ref):
                self.values[i] = None

    @jit.unroll_safe
    def write_out(self, known, boxes):
        if self.touched:
            for i in range(self.depth):
                value = self.values[i]
                if isinstance(value, Fresh):
                    if not boxes:
                        self.store(i, EMPTY)
                        continue
                    self.box(value)
                    value = self.values[i]
                self.values[i] = Ref(value.word, value.content) if i >= known and isinstance(value, Ref) else None
            stack_pointer = self.frame + 8 * (layout['SLOTS'] + self.depth)
            jit.forget_raw_from(stack_pointer)
            store_frame(self.frame, layout['STACK_POINTER'], stack_pointer)
            self.touched = known < self.depth or not boxes
