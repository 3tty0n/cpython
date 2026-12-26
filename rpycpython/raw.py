from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype, rffi


def words(ITEM, **hints):
    return lltype.Array(ITEM, hints=dict(hints, nolength=True))


FRAME = words(lltype.Signed, delayed_writes='frame')
STATE = words(rffi.SIGNEDCHAR, delayed_writes='state')
THREAD = (words(lltype.Signed, delayed_writes='thread'), words(rffi.INT, delayed_writes='thread'))


def memory(ARRAY):
    ITEM, POINTER = ARRAY.OF, lltype.Ptr(ARRAY)

    def load(address, index):
        return rffi.cast(lltype.Signed, rffi.cast(POINTER, address)[index])

    def store(address, index, word):
        rffi.cast(POINTER, address)[index] = rffi.cast(ITEM, word)

    return load, store


load, store = memory(words(lltype.Signed, cache_raw_reads=True))
load_int, store_int = memory(words(rffi.INT, cache_raw_reads=True))
load_constant, _ = memory(words(lltype.Signed, immutable=True))
load_frame, store_frame = memory(FRAME)
load_thread, store_thread = memory(THREAD[0])
load_state, store_state = memory(STATE)
load_thread_int, store_thread_int = memory(THREAD[1])


def fixed(value):
    value = jit.promote(value)
    return value if jit.isconstant(value) or jit.current_trace_length() < 0 else 0


def load_fixed(address, index):
    return load_constant(address, index) if jit.isconstant(address) else load(address, index)
