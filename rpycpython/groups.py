from rpycpython.host import opcodes
from rpycpython.options import described

numbers = dict(opcodes)
DECLINED, RETURNED, LEFT = -1, -2, -3
shortcuts = []


def group(name):
    def describes(*instructions):
        def register(shortcut):
            if name in described:
                shortcuts.extend([(numbers[instruction], shortcut) for instruction in instructions])
            return shortcut
        return register
    return describes
