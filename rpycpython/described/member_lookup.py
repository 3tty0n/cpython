from rpython.rlib import jit
from rpython.rlib.hostanswers import AnswerDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import discard
from rpycpython.described.variable_access import constant
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import functions, internals
from rpycpython.numbers import count, layout as objects, leaf, owned
from rpycpython.raw import load, load_int, store

describes = group('member_lookup')
OTHER, FIELD, SLOT, METHOD, ATTRIBUTE = range(5)
retain_name = functions('guest_retain_counted', [lltype.Signed], lltype.Void, random_effects_on_gcobjs=False, host_collects=False)
host_member = functions('guest_member', [lltype.Signed] * 2, lltype.Signed, raises=False)
keys_version = leaf('keys_version', [lltype.Signed])
order = leaf('order', [lltype.Signed] * 2, lltype.Void)


class CConfig(object):
    _compilation_info_ = internals('pycore_object.h', 'pycore_dict.h')
    TAG = rffi_platform.ConstantInteger('offsetof(PyTypeObject, tp_version_tag) / 4')
    DICT = rffi_platform.ConstantInteger('MANAGED_DICT_OFFSET / 8')
    VALID = rffi_platform.ConstantInteger('0xffL << 8 * offsetof(PyDictValues, valid)')
    VALUES = rffi_platform.ConstantInteger('offsetof(PyDictValues, values) / 8')


layout = rffi_platform.configure(CConfig)


class Member(object):
    _immutable_fields_ = ['kind', 'offset', 'values', 'word', 'keys', 'settable']

    def __init__(self, answer):
        self.kind = load(answer, 0)
        self.offset = load(answer, 1)
        self.values = load(answer, 2)
        self.word = load(answer, 3)
        self.keys = load(answer, 4)
        self.settable = load(answer, 5) != 0


def ask_member(kind, tag, name, version):
    return Member(host_member(kind, name))


members = AnswerDomain(retain_name).table('member', ask_member, lambda kind, tag, name, version: (), [2])


@jit.elidable
def name_of(code, i):
    return constant(code.names, i) & ~3


def member_of(address, name):
    kind = jit.promote(load(address, objects['TYPE']))
    tag = jit.promote(load_int(kind, layout['TAG']))
    if tag == 0:
        return None
    member = members.find(kind, tag, name, 0)
    if member.keys != 0:
        version = load_int(member.keys, 0)
        version = jit.promote(version if version != 0 else keys_version(member.keys))
        if version == 0:
            return None
        member = members.find(kind, tag, name, version)
    if member.kind == OTHER or member.values != 0 and load(address, member.values) & layout['VALID'] == 0:
        return None
    return member


@describes('LOAD_ATTR')
def load_attr(held, code, tstate, pc, oparg):
    owner = held.peek(1)
    if not isinstance(owner, Ref):
        return DECLINED
    address = owner.word & ~3
    member = member_of(address, name_of(code, oparg >> 1))
    if member is None:
        return DECLINED
    if member.kind == METHOD:
        if oparg & 1 == 0:
            return DECLINED
        held.put(1, Ref(owned(member.word | 1)))
        held.push(Ref(owner.word))
        return pc + 9
    found = member.word if member.kind == ATTRIBUTE else load(address, member.offset)
    if found == 0:
        return DECLINED
    held.put(1, Ref(owned(found | 1)))
    if oparg & 1:
        held.push(Ref(1))
    discard(held, code.at(pc), owner.word)
    return pc + 9


@describes('STORE_ATTR')
def store_attr(held, code, tstate, pc, oparg):
    owner = held.peek(1)
    if not isinstance(owner, Ref):
        return DECLINED
    address = owner.word & ~3
    member = member_of(address, name_of(code, oparg))
    if member is None or not member.settable or member.kind != SLOT and (
            member.kind != FIELD or load(address, layout['DICT']) != 0):
        return DECLINED
    old = load(address, member.offset)
    held.write(held.depth - 2)
    value = held.peek(2)
    assert isinstance(value, Ref)
    store(address, member.offset, owned(value.word) & ~3)
    held.pop()
    held.pop()
    if old != 0:
        discard(held, code.at(pc), old if count(old) >= 0 else old | 1)
    elif member.kind == FIELD:
        order(address + 8 * member.values, member.offset - member.values - layout['VALUES'])
    discard(held, code.at(pc), owner.word)
    return pc + 4
