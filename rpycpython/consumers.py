host_any, host_all, host_max, host_min, host_sum, host_sorted = any, all, max, min, sum, sorted
MISSING = object()


def any(items, /):
    for item in items:
        if item:
            return True
        del item
    return False


def all(items, /):
    for item in items:
        if not item:
            return False
        del item
    return True


def as_list(items, /):
    made = []
    for item in items:
        made.append(item)
        del item
    return made


def as_tuple(items, /):
    made = []
    for item in items:
        made.append(item)
        del item
    return tuple(made)


def as_set(items, /):
    made = set()
    for item in items:
        made.add(item)
        del item
    return made


def join(text, items, /):
    made = []
    for item in items:
        made.append(item)
        del item
    return text.join(made)


def extend(values, items, /):
    for item in items:
        values.append(item)
        del item


def max(items, /, *, key=None, default=MISSING):
    items = iter(items)
    for best in items:
        break
    else:
        return host_max(()) if default is MISSING else default
    if key is None:
        for item in items:
            if item > best:
                best = item
            del item
        return best
    value = key(best)
    for item in items:
        other = key(item)
        if other > value:
            value = other
            best = item
        del item, other
    return best


def min(items, /, *, key=None, default=MISSING):
    items = iter(items)
    for best in items:
        break
    else:
        return host_min(()) if default is MISSING else default
    if key is None:
        for item in items:
            if item < best:
                best = item
            del item
        return best
    value = key(best)
    for item in items:
        other = key(item)
        if other < value:
            value = other
            best = item
        del item, other
    return best


def sum(items, /, start=0):
    total = start
    if type(total) is int:
        for item in items:
            if type(item) is int:
                total = total + item
                if not 1 - 2 ** 60 < total < 2 ** 60 - 1:
                    if -2 ** 63 <= item < 2 ** 63:
                        return host_sum(items, total)
                    break
            elif type(item) is bool:
                if item:
                    total = total + 1
            else:
                total = total + item
                del item
                break
        else:
            return total
    elif type(total) is not float:
        return host_sum(items, total)
    if type(total) is float:
        lost = 0.0
        for item in items:
            if type(item) is int:
                item = float(item)
            elif type(item) is not float:
                total = (total + lost if lost - lost == 0.0 != lost else total) + item
                del item
                break
            next = total + item
            if (total if total > 0.0 else -total) >= (item if item > 0.0 else -item):
                lost += (total - next) + item
            else:
                lost += (item - next) + total
            total = next
        else:
            return total + lost if lost - lost == 0.0 != lost else total
    if type(total) is complex:
        return host_sum(items, total)
    for item in items:
        total = total + item
        del item
    return total


def sorted(items, /, *, key=None, reverse=False):
    made = []
    for item in items:
        made.append(item)
        del item
    reverse = True if reverse else False
    if key is None:
        made.sort(reverse=reverse)
    else:
        made.sort(key=follow([key(item) for item in made]), reverse=reverse)
    return made


consumers = {host_any: any, host_all: all, list: as_list, tuple: as_tuple, set: as_set, str.join: join, list.extend: extend,
             host_max: max, host_min: min, host_sum: sum, host_sorted: sorted}
