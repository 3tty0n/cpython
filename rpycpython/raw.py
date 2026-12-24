from rpython.rlib import jit
from rpython.rtyper.lltypesystem import lltype, rffi

WORDS = lltype.Ptr(lltype.Array(lltype.Signed, hints={'nolength': True, 'cache_raw_reads': True}))
FIXED = lltype.Ptr(lltype.Array(lltype.Signed, hints={'nolength': True, 'immutable': True}))
INTS = lltype.Ptr(lltype.Array(rffi.INT, hints={'nolength': True, 'cache_raw_reads': True}))


def load(address, index):
    return rffi.cast(WORDS, address)[index]


def load_fixed(address, index):
    if jit.isconstant(address):
        return rffi.cast(FIXED, address)[index]
    return load(address, index)


def store(address, index, word):
    rffi.cast(WORDS, address)[index] = word


def load_int(address, index):
    return rffi.cast(lltype.Signed, rffi.cast(INTS, address)[index])


def store_int(address, index, number):
    rffi.cast(INTS, address)[index] = rffi.cast(rffi.INT, number)
