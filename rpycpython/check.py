from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype

from rpycpython.held import Ref
from rpycpython.numbers import count, leaf

report = leaf('report', [lltype.Signed] * 2, lltype.Void)
start_notes = leaf('start_notes', [], lltype.Void)
noted = leaf('noted', [lltype.Signed])


def counted(word):
    return count(word) if word & 3 != 3 and word & ~3 else 0


class Check(object):
    @jit.dont_look_inside
    def before(self, held):
        start_notes()
        self.words = [held.local_word(i) for i in range(held.depth)]
        self.counts = [counted(word) for word in self.words]
        self.values = [held.values[i] for i in range(held.depth)]

    @jit.dont_look_inside
    def declined(self, held, op):
        same = held.depth == len(self.words)
        for i in range(held.depth):
            value = held.values[i]
            if value is not self.values[i] and not isinstance(value, Ref):
                same = False
            word = held.local_word(i)
            by = counted(word) - self.counts[i] if same else 0
            if same and word != self.words[i] or by != 0 and by != noted(word):
                same = False
        if not same:
            report(op, 0)


check = Check()
