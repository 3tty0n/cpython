from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype

from rpycpython.held import Ref
from rpycpython.numbers import count, leaf

report = leaf('report', [lltype.Signed], lltype.Void)


def words(held):
    words = []
    for i in range(held.depth):
        word = held.local_word(i)
        words.append(word)
        words.append(count(word) if word & 3 != 3 and word & ~3 else 0)
    return words


class Check(object):
    _immutable_fields_ = ['shortcuts?']
    shortcuts = False

    def set(self, level):
        self.shortcuts = level >= 1

    @jit.dont_look_inside
    def before(self, held):
        self.words = words(held)
        self.values = [held.values[i] for i in range(held.depth)]

    @jit.dont_look_inside
    def declined(self, held, op):
        now = words(held)
        same = len(now) == len(self.words)
        if same:
            for i in range(len(now)):
                same = same and now[i] == self.words[i]
        for i in range(held.depth):
            value = held.values[i]
            if value is not self.values[i] and not isinstance(value, Ref):
                same = False
        if not same:
            report(op)


check = Check()
