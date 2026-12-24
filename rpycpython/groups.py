from rpycpython.host import opcodes

numbers = dict([(row[0], row[1]) for row in opcodes])
DECLINED, RETURNED, LEFT = -1, -2, -3


class Group(object):
    _immutable_fields_ = ['described?']
    described = True


names = []
groups = []
shortcuts = []


def group(name):
    one = Group()
    names.append(name)
    groups.append(one)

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
