from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype

from rpycpython.held import Fresh, Ref, hole
from rpycpython.numbers import count, known, known_word, leaf
from rpycpython.raw import load
from rpycpython.running import running

report = leaf('report', [lltype.Signed, lltype.Signed], lltype.Void)
hole_seen = leaf('hole_seen', [])
SHORTCUT, BODY = 0, 1


def words(held):
    words = []
    for i in range(held.depth):
        word = load(held.slots, i)
        if i >= held.stack:
            value = held.values[i]
            word = value.word if isinstance(value, Ref) else 1 if isinstance(value, Fresh) else word
        words.append(word)
        words.append(count(word) if word & 3 != 3 and word & ~3 else 0)
    return words


class Check(object):
    _immutable_fields_ = ['holes?', 'shortcuts?']
    holes = shortcuts = False

    def set(self, level):
        known.fill()
        self.holes = level >= 1
        self.shortcuts = level >= 2
        hole.word = known_word(6 if self.holes else 5)

    @jit.dont_look_inside
    def before(self):
        held = running.held()
        self.words = words(held)
        self.values = [held.values[i] for i in range(held.depth)]

    @jit.dont_look_inside
    def declined(self, op):
        held = running.held()
        now = words(held)
        same = len(now) == len(self.words)
        if same:
            for i in range(len(now)):
                same = same and now[i] == self.words[i]
        for i in range(held.depth):
            value = held.values[i]
            if value is not self.values[i] and not (i < held.stack and isinstance(value, Ref)):
                same = False
        if not same:
            report(SHORTCUT, op)

    def body(self, op):
        if self.holes and hole_seen() != 0:
            report(BODY, op)


check = Check()
