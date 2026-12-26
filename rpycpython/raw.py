from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype, rffi


def memory(ITEM, **hints):
    POINTER = lltype.Ptr(lltype.Array(ITEM, hints=dict(hints, nolength=True)))

    def load(address, index):
        return rffi.cast(lltype.Signed, rffi.cast(POINTER, address)[index])

    def store(address, index, word):
        rffi.cast(POINTER, address)[index] = rffi.cast(ITEM, word)

    return load, store


load, store = memory(lltype.Signed, cache_raw_reads=True)
load_int, store_int = memory(rffi.INT, cache_raw_reads=True)
load_constant, _ = memory(lltype.Signed, immutable=True)
load_frame, store_frame = memory(lltype.Signed, delayed_writes='frame')
load_thread, store_thread = memory(lltype.Signed, delayed_writes='thread')
load_state, store_state = memory(rffi.SIGNEDCHAR, delayed_writes='state')
load_thread_int, store_thread_int = memory(rffi.INT, delayed_writes='thread')


def fixed(value):
    value = jit.promote(value)
    return value if jit.isconstant(value) or not jit.we_are_jitted() else 0


def load_fixed(address, index):
    return load_constant(address, index) if jit.isconstant(address) else load(address, index)
