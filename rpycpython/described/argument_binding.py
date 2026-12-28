from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard, reference_to, show_line
from rpycpython.described.builtin_functions import find_in_dict
from rpycpython.described.builtin_functions import layout as containers
from rpycpython.described.data_structures import MOST, items_of, new_tuple, size_of
from rpycpython.described.data_structures import layout as sizes
from rpycpython.described.function_calls import allocate, code_of, constructor_of, fits, push_constructed, push_result, run
from rpycpython.described.function_calls import layout as functions
from rpycpython.groups import DECLINED, group
from rpycpython.held import EMPTY, Fresh, Ref
from rpycpython.host import internals
from rpycpython.numbers import allocation, constant, drop, known, layout as objects, leaf, owned, retain
from rpycpython.raw import fixed, load, load_constant, load_fixed

describes = group('argument_binding')
MISSING = UNKNOWN = -1
MANY = 8
parameter = leaf('parameter', [lltype.Signed] * 2)
new_keywords = allocation('new_keywords', [lltype.Signed] * (2 * MOST + 1))


class CConfig(object):
    _compilation_info_ = internals('pycore_function.h')
    KEYWORD_DEFAULTS = rffi_platform.ConstantInteger('offsetof(PyFunctionObject, func_kwdefaults) / 8')


layout = rffi_platform.configure(CConfig)


class Binding(object):
    _immutable_fields_ = ['sources[*]', 'rest[*]']

    def __init__(self, sources, rest):
        self.sources = sources[:]
        self.rest = rest[:]


def name_at(names, i):
    return load_constant(names + sizes['TUPLE'], i)


def count_of(names):
    return load_constant(names, sizes['SIZE']) if names != 0 else 0


@jit.elidable
def bind(called, given, names):
    sources = [MISSING] * (called.positional + called.keyword_only)
    rest = []
    if given > called.positional and not called.varargs:
        return None
    for i in range(min(given, called.positional)):
        sources[i] = i
    for i in range(count_of(names)):
        place = parameter(called.address, name_at(names, i))
        if place >= 0 and sources[place] == MISSING:
            sources[place] = given + i
        elif place == UNKNOWN and called.varkeywords:
            rest.append(i)
        else:
            return None
    return Binding(sources, rest)


@jit.elidable
def variable(called, i):
    return constant(called.variables, i) & ~3


def default_of(function, called, i):
    if i < called.positional:
        defaults = load(function, functions['DEFAULTS'])
        place = size_of(defaults) - called.positional + i if defaults != 0 else MISSING
        return load(items_of(defaults), place) if place >= 0 else 0
    defaults = load(function, layout['KEYWORD_DEFAULTS'])
    return max(find_in_dict(defaults, variable(called, i), 0), 0) if defaults != 0 else 0


@jit.unroll_safe
def has_defaults(function, called, binding):
    for i in range(len(binding.sources)):
        if binding.sources[i] == MISSING and default_of(function, called, i) == 0:
            return False
    return True


class Call(object):
    def __init__(self, function, receiver, given, names, top):
        self.function = function.word
        self.given = given
        self.names = names
        self.top = top
        self.made_by = 0
        self.closing = EMPTY
        self.apart = 0
        if not isinstance(receiver, Ref) or receiver.word != EMPTY:
            self.given = [receiver] + given
            return
        callee = function.word & ~3
        kind = load_fixed(callee, objects['TYPE']) if callee != 0 else 0
        if kind == known.method_type:
            self.function = load(callee, functions['METHOD_FUNCTION']) | 1
            self.given = [Ref(load(callee, functions['METHOD_SELF']) | 1)] + given
            self.closing = function.word
            self.apart = 1
        elif kind == known.type_type:
            self.function = constructor_of(callee) | 1
            self.given = [Ref(EMPTY)] + given
            self.closing = function.word
            self.made_by = callee

    def at(self, held, i):
        return held.peek(len(self.given) + self.top - i)

    def settled(self, held, i):
        value = self.given[i]
        if i < self.apart:
            assert isinstance(value, Ref)
            return Ref(owned(value.word))
        if isinstance(value, Fresh):
            held.settle(len(self.given) + self.top - i)
            return self.at(held, i)
        return value

    def word(self, held, i):
        value = self.given[i]
        if isinstance(value, Fresh):
            value = self.at(held, i)
            if isinstance(value, Fresh):
                held.box(value)
                value = self.at(held, i)
            self.given[i] = value
        assert isinstance(value, Ref)
        return value.word

    @jit.unroll_safe
    def pack(self, held, start, n):
        words = [self.word(held, start + i) | 1 if i < n else 0 for i in range(MOST)]
        return new_tuple(n, words[0], words[1], words[2], words[3])

    @jit.unroll_safe
    def pack_keywords(self, held, positional, rest):
        words = [0] * (2 * MOST)
        for i in range(len(rest)):
            words[2 * i] = name_at(self.names, rest[i])
            words[2 * i + 1] = self.word(held, positional + rest[i])
        return new_keywords(len(rest), words[0], words[1], words[2], words[3], words[4], words[5], words[6], words[7])

    @jit.unroll_safe
    def perform(self, held, code, tstate, pc, after, taken, others):
        function = self.function & ~3
        called = code_of(function)
        if called is None or not called.inlinable or not fits(called, tstate):
            return DECLINED
        if self.made_by != 0 and called.positional == 0:
            return DECLINED
        positional = len(self.given) - count_of(self.names)
        binding = bind(called, positional, self.names)
        extra = max(positional - called.positional, 0)
        if binding is None or len(binding.rest) > MOST or extra > MOST or not has_defaults(function, called, binding):
            return DECLINED
        show_line(held, code.at(pc))
        keywords = packed = 0
        if called.varkeywords:
            keywords = self.pack_keywords(held, positional, binding.rest)
            if keywords == 0:
                return DECLINED
        if called.varargs:
            packed = self.pack(held, called.positional, extra)
            if packed == 0:
                if keywords != 0:
                    drop(keywords)
                return DECLINED
        made = 0
        if self.made_by != 0:
            made = allocate(self.made_by)
            if made == 0:
                for word in [packed, keywords]:
                    if word != 0:
                        drop(word)
                return DECLINED
            retain(made)
            self.given[0] = Ref(made)
        bound = []
        for i in range(len(binding.sources)):
            source = binding.sources[i]
            bound.append(Ref(owned(default_of(function, called, i) | 1)) if source == MISSING else self.settled(held, source))
        if called.varargs:
            bound.append(Ref(reference_to(packed)))
        if called.varkeywords:
            bound.append(Ref(keywords))
        word = owned(self.function)
        for _ in range(taken):
            held.pop()
        for i in range(called.positional, positional):
            drop(self.word(held, i))
        for i in binding.rest:
            drop(self.word(held, positional + i))
        discard(held, code, pc, self.closing)
        for other in others:
            discard(held, code, pc, other)
        result = run(held, code, tstate, pc, word, called, bound[:])
        if made != 0:
            return push_constructed(held, code, after, result, made)
        return push_result(held, code, after, result)


@jit.unroll_safe
def peek_all(held, n, top):
    return [held.peek(top + n - i) for i in range(n)]


@describes('CALL', of=['function_type', 'method_type', 'type_type'])
def call(held, code, tstate, pc, oparg):
    function = held.peek(oparg + 2)
    if not isinstance(function, Ref):
        return DECLINED
    return Call(function, held.peek(oparg + 1), peek_all(held, oparg, 0), 0, 0).perform(held, code, tstate, pc, pc + 3, oparg + 2, [])


@describes('CALL_KW')
def call_with_keywords(held, code, tstate, pc, oparg):
    names, function = held.peek(1), held.peek(oparg + 3)
    if not isinstance(names, Ref) or not isinstance(function, Ref):
        return DECLINED
    known_names = fixed(names.word & ~3)
    if known_names == 0:
        return DECLINED
    call = Call(function, held.peek(oparg + 2), peek_all(held, oparg, 1), known_names, 1)
    return call.perform(held, code, tstate, pc, pc + 3, oparg + 3, [names.word])


def is_empty(keywords):
    address = keywords & ~3
    return address == 0 or load(address, objects['TYPE']) == known.dict_type and load(address, containers['DICT']) == 0


@describes('CALL_FUNCTION_EX')
@jit.unroll_safe
def call_with_unpacked(held, code, tstate, pc, oparg):
    keywords, arguments, receiver, function = held.peek(1), held.peek(2), held.peek(3), held.peek(4)
    if not (isinstance(keywords, Ref) and isinstance(arguments, Ref) and isinstance(function, Ref)) or not is_empty(keywords.word):
        return DECLINED
    address = arguments.word & ~3
    if load(address, objects['TYPE']) != known.tuple_type:
        return DECLINED
    n = jit.promote(size_of(address))
    if n > MANY:
        return DECLINED
    call = Call(function, receiver, [Ref(load(items_of(address), i) | 1) for i in range(n)], 0, 0)
    call.apart = len(call.given)
    return call.perform(held, code, tstate, pc, pc + 1, 4, [arguments.word, keywords.word])
