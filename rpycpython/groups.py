from rpycpython.host import opcodes

numbers = dict([(row[0], row[1]) for row in opcodes])
DECLINED, RETURNED, LEFT = -1, -2, -3


class Group(object):
    _immutable_fields_ = ['described?']

    def __init__(self, described):
        self.described = described


names = []
groups = []
shortcuts = []


def switch(name, described):
    one = Group(described)
    names.append(name)
    groups.append(one)
    return one


def group(name):
    one = switch(name, True)

    def describes(*instructions):
        def register(shortcut):
            shortcuts.extend([(numbers[instruction], one, shortcut) for instruction in instructions])
            return shortcut
        return register
    return describes


def describe(text):
    wanted = text.split('+')
    for i in range(len(groups)):
        groups[i].described = names[i] in wanted


opaque_call = switch('opaque_call', False)
