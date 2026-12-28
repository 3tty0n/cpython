from rpython.rlib.hostcounts import host_counts
from rpython.rtyper.lltypesystem import lltype, rffi
from rpython.rtyper.tool import rffi_platform

from rpycpython.held import Fresh, Ref
from rpycpython.host import functions, internals
from rpycpython.raw import load, load_int


class CConfig(object):
    _compilation_info_ = internals('pycore_long.h', 'pycore_stackref.h')
    TYPE = rffi_platform.ConstantInteger('offsetof(PyObject, ob_type) / 8')
    VERSION = rffi_platform.ConstantInteger('offsetof(PyTypeObject, tp_version_tag) / 4')
    TAG = rffi_platform.ConstantInteger('offsetof(PyLongObject, long_value.lv_tag) / 8')
    DIGITS = rffi_platform.ConstantInteger('offsetof(PyLongObject, long_value.ob_digit) / 8')
    SIZE_SHIFT = rffi_platform.ConstantInteger('_PyLong_NON_SIZE_BITS')
    FLOAT = rffi_platform.ConstantInteger('offsetof(PyFloatObject, ob_fval) / 8')
    COUNTS_TOTAL = rffi_platform.Defined('Py_REF_DEBUG')


layout = rffi_platform.configure(CConfig)
DIGIT = 0x3fffffff
count_up, count_down, is_last_count = host_counts(rffi.INT)
DOUBLES = lltype.Ptr(lltype.Array(lltype.Float, hints={'nolength': True, 'cache_raw_reads': True}))


def leaf(name, args, result=lltype.Signed):
    return functions('guest_' + name, args, result, random_effects_on_gcobjs=False, host_collects=False)


deallocate = leaf('deallocate', [lltype.Signed], lltype.Void)
add_total = leaf('add_total', [lltype.Signed], lltype.Void)
retain_counted = leaf('retain_counted', [lltype.Signed], lltype.Void)
constant = leaf('constant', [lltype.Signed, lltype.Signed])
known_word = leaf('known_word', [lltype.Signed])


class Known(object):
    _immutable_fields_ = ['int_type?', 'float_type?', 'true?', 'false?', 'none?', 'function_type?', 'list_type?', 'tuple_type?',
                          'text_type?', 'range_type?', 'type_type?', 'method_type?', 'tracing?', 'dict_type?', 'set_type?', 'bytes_type?',
                          'frozenset_type?', 'builtin_type?', 'len?', 'isinstance?', 'dict_get?', 'list_append?', 'vectorcall?',
                          'generator_type?', 'coroutine_type?', 'next?', 'evaluator?', 'evaluator_place?',
                          'range_object_type?', 'module_type?', 'descriptor_type?']
    int_type = float_type = true = false = none = 0
    function_type = list_type = tuple_type = text_type = range_type = type_type = method_type = tracing = 0
    dict_type = set_type = bytes_type = frozenset_type = builtin_type = len = isinstance = dict_get = list_append = vectorcall = 0
    generator_type = coroutine_type = next = evaluator = evaluator_place = range_object_type = module_type = descriptor_type = 0

    def fill(self):
        if self.true != 0:
            return
        self.int_type, self.float_type = known_word(0), known_word(1)
        self.true, self.false, self.none = known_word(2), known_word(3), known_word(4)
        self.function_type, self.list_type, self.tuple_type = known_word(5), known_word(6), known_word(7)
        self.text_type, self.range_type = known_word(8), known_word(9)
        self.type_type, self.method_type, self.tracing = known_word(10), known_word(11), known_word(12)
        self.dict_type, self.set_type, self.bytes_type = known_word(13), known_word(14), known_word(15)
        self.frozenset_type, self.builtin_type = known_word(16), known_word(17)
        self.len, self.isinstance, self.dict_get, self.list_append = known_word(18), known_word(19), known_word(20), known_word(21)
        self.vectorcall = known_word(22)
        self.generator_type, self.coroutine_type, self.next = known_word(23), known_word(24), known_word(25)
        self.evaluator, self.evaluator_place, self.range_object_type = known_word(26), known_word(27), known_word(28)
        self.module_type, self.descriptor_type = known_word(29), known_word(30)


known = Known()


def allocation(name, args):
    unseen = leaf(name, args)
    seen = functions('guest_' + name, args, lltype.Signed, raises=False)

    def allocate(*args):
        return seen(*args) if load_int(known.tracing, 0) else unseen(*args)
    return allocate


box_int = allocation('box_int', [lltype.Signed, lltype.Signed])
box_float = allocation('box_float', [lltype.Float, lltype.Signed])


class Int(Fresh):
    _immutable_fields_ = ['value']

    def __init__(self, value):
        self.value = value

    def box(self, owners):
        return box_int(self.value, owners)


class Float(Fresh):
    _immutable_fields_ = ['value']

    def __init__(self, value):
        self.value = value

    def box(self, owners):
        return box_float(self.value, owners)


def read_number(word):
    address = word & ~3
    kind = load(address, layout['TYPE'])
    if kind == known.int_type:
        tag = load(address, layout['TAG'])
        size = tag >> layout['SIZE_SHIFT']
        if size <= 2:
            digits = load(address, layout['DIGITS'])
            value = digits & DIGIT
            if size == 2:
                value |= (digits >> 32 & DIGIT) << 30
            return Int(value * (1 - (tag & 3)))
    elif kind == known.float_type:
        return Float(rffi.cast(DOUBLES, address)[layout['FLOAT']])
    return None


def number(held, value):
    if isinstance(value, Ref):
        if value.content is not None:
            return value.content
        content = read_number(value.word)
        if content is not None:
            held.learn(value, content)
        return content
    return value


def count(word):
    return load_int(word & ~3, 0)


def is_shared(word):
    return word & 1 != 0 or not is_last_count(word)


def droppable(word):
    return is_shared(word) or load(word, layout['TYPE']) == known.text_type or read_number(word) is not None


def retain(word):
    if word & 1 == 0:
        count_up(word)
        if layout['COUNTS_TOTAL']:
            add_total(1)


def drop(word):
    if word & 1 == 0:
        if layout['COUNTS_TOTAL']:
            add_total(-1)
        if count_down(word):
            deallocate(word)


def owned(word):
    if word & 1 != 0 and count(word) >= 0:
        word &= ~3
        retain(word)
    return word
