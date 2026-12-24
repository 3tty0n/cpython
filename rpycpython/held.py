from rpython.rlib import jit

from rpycpython.raw import load, store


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


class Hole(object):
    _immutable_fields_ = ['word?']
    word = 0


hole = Hole()


class Held(object):
    _virtualizable_ = ['values[*]', 'depth', 'touched']
    outer = jit.vref_None
    _immutable_fields_ = ['values', 'frame', 'slots', 'stack', 'stack_pointer', 'globals', 'builtins']

    def __init__(self, frame, slots, size, stack, stack_pointer, globals, builtins):
        self = jit.hint(self, access_directly=True, fresh_virtualizable=True)
        self.values = [None] * size
        self.depth = stack
        self.touched = False
        self.frame = frame
        self.slots = slots
        self.stack = stack
        self.stack_pointer = stack_pointer
        self.globals = globals
        self.builtins = builtins

    def sync(self):
        self.depth = jit.promote((load(self.stack_pointer, 0) - self.slots) >> 3)

    def first(self):
        first = jit.promote(self.stack)
        assert first >= 0
        return first

    def peek(self, n):
        i = self.depth - n
        assert i >= 0
        value = self.values[i]
        return Ref(load(self.slots, i)) if value is None else value

    def put(self, n, value):
        i = self.depth - n
        assert i >= 0
        self.values[i] = value
        self.touched = True

    def pop(self):
        value = self.peek(1)
        self.put(1, None)
        self.depth -= 1
        return value

    def push(self, value):
        self.depth += 1
        self.put(1, value)

    def local(self, i):
        assert i >= 0
        value = self.values[i]
        return Ref(load(self.slots, i), None, i) if value is None else value

    def local_word(self, i):
        assert i >= 0
        return hole.word if isinstance(self.values[i], Fresh) else load(self.slots, i)

    def set_local(self, i, value):
        assert i >= 0
        if isinstance(value, Ref):
            store(self.slots, i, value.word)
            value = Ref(value.word, value.content, i) if value.content is not None else None
        elif not isinstance(self.values[i], Fresh):
            store(self.slots, i, hole.word)
        self.values[i] = value
        self.touched = True

    def learn(self, ref, content):
        i = ref.local
        if i >= 0:
            self.values[i] = Ref(ref.word, content, i)
            self.touched = True

    @jit.unroll_safe
    def write(self, i):
        assert i >= 0
        value = self.values[i]
        if isinstance(value, Fresh):
            owners = 0
            for j in range(self.depth):
                if self.values[j] is value:
                    owners += 1
            word = value.box(owners)
            for j in range(self.depth):
                if self.values[j] is value:
                    store(self.slots, j, word)
                    self.values[j] = Ref(word, value, j) if j < self.first() else None
        elif isinstance(value, Ref) and i >= self.first():
            store(self.slots, i, value.word)
            self.values[i] = None

    @jit.unroll_safe
    def settle(self, i):
        assert i >= 0
        value = self.values[i]
        if isinstance(value, Fresh):
            for j in range(self.depth):
                if j != i and self.values[j] is value:
                    self.write(i)
                    return

    @jit.unroll_safe
    def expose(self, visible):
        for i in range(self.first(), self.depth):
            if i >= visible or isinstance(self.values[i], Ref):
                self.write(i)
            elif self.values[i] is not None:
                store(self.slots, i, hole.word)
        store(self.stack_pointer, 0, self.slots + 8 * self.depth)

    def expose_local(self, i):
        assert i >= 0
        self.write(i)
        self.values[i] = None

    @jit.unroll_safe
    def knows_locals(self):
        for i in range(self.first()):
            if self.values[i] is not None:
                return True
        return False

    @jit.unroll_safe
    def complete(self):
        if self.touched:
            for i in range(self.depth):
                self.write(i)
                self.values[i] = None
            self.touched = False

    def abandon(self):
        self.touched = False

    def leave(self):
        if self.touched:
            store(self.stack_pointer, 0, self.slots + 8 * self.depth)
            self.complete()
