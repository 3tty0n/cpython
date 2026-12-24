from rpython.rlib import jit


class Running(object):
    held = jit.vref_None

    def enter(self, held):
        held.outer = self.held
        self.held = jit.virtual_ref(held)

    def leave(self, held):
        entered = self.held
        self.held = held.outer
        jit.virtual_ref_finish(entered, held)

    def complete(self):
        held = self.held()
        while held is not None:
            held.complete()
            held = held.outer()


running = Running()
